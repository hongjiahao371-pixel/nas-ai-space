"""Independent local media embeddings. Never rewrite the Qwen collection or source DB."""
from __future__ import annotations

import fcntl
from concurrent.futures import Future
from contextlib import closing, contextmanager
from datetime import datetime
import base64
import hashlib
import io
import json
import logging
import math
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
import wave
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

import httpx
from PIL import Image, ImageOps

from app.config import Settings
from app.services.design_search import MEDIA_SQL, PAGE_BATCH, PAGE_LIMIT, document_pdf, page_count, render_page
from app.services.local_ai import LocalAIClient
from app.services.scanner import indexed_source_path
from app.services.vectors import VectorStore, similarity_hit_key

logger = logging.getLogger(__name__)
MODEL_REVISION = "embeddinggemma2-q8-v1"
DIMENSION = 768


def media_point_id(file_id: int, signature: str, index: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"nas-ai:{file_id}:{signature}:{index}"))


def validate_embedding(value: Any) -> list[float]:
    if not isinstance(value, list) or len(value) != DIMENSION:
        raise ValueError("多模态向量必须为 768 维")
    vector = [float(x) for x in value]
    if not all(math.isfinite(x) for x in vector):
        raise ValueError("多模态向量包含非有限值")
    norm = math.sqrt(sum(x * x for x in vector))
    if not math.isfinite(norm) or norm < 1e-9:
        raise ValueError("多模态向量为空")
    return [x / norm for x in vector]


class MultimodalService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.enabled = settings.multimodal_enabled and bool(settings.multimodal_base_url)
        self.vectors = VectorStore(replace(settings, qdrant_collection=settings.multimodal_collection,
            vector_backup_dir=settings.vector_backup_dir / "multimodal"))
        self._http = httpx.Client(timeout=httpx.Timeout(180, connect=5))
        self._validator = LocalAIClient(settings)
        self._gate = threading.Lock()
        self._query_gate = threading.Lock()
        self._cache_lock = threading.Lock()
        self._cache: dict[str | bytes, tuple[float, tuple[float, ...]]] = {}
        self._inflight: dict[str | bytes, Future[tuple[float, ...]]] = {}
        self.state_path = settings.data_dir / "multimodal-index.db"
        self.stopping=lambda:False

    def embed(self, content: Any, timeout: float = 180, *, query_only: bool = False) -> list[float]:
        query_url = self.settings.multimodal_query_url if query_only else ""
        endpoint = self._validator._validate_endpoint(query_url or self.settings.multimodal_base_url)
        with self._query_gate if query_url else self._gate:
            response = self._http.post(
                endpoint + "/v1/embeddings",
                json={"model": "embeddinggemma2", "input": [content], "encoding_format": "float"},
                timeout=timeout,
            )
            response.raise_for_status()
            data = response.json()["data"]
            if len(data) != 1:
                raise ValueError("多模态服务返回数量不匹配")
            return validate_embedding(data[0]["embedding"])

    def _cached_embedding(self, key: str | bytes, ttl: int, infer: Callable[[], list[float]]) -> list[float]:
        # Only the input vector may be shared. Each caller looks up live results
        # independently, with its own filters, permissions and freshness checks.
        with self._cache_lock:
            cached = self._cache.get(key)
            if cached and time.monotonic() - cached[0] < ttl:
                return list(cached[1])
            pending = self._inflight.get(key)
            owner = pending is None
            if owner:
                pending = self._inflight[key] = Future()
        if not owner:
            return list(pending.result())
        try:
            with self.interactive_request():
                vector = tuple(infer())
            with self._cache_lock:
                if key not in self._cache and len(self._cache) >= 128:
                    self._cache.pop(next(iter(self._cache)))
                self._cache[key] = (time.monotonic(), vector)
            pending.set_result(vector)
            return list(vector)
        except BaseException as exc:
            pending.set_exception(exc)
            raise
        finally:
            with self._cache_lock:
                del self._inflight[key]

    def query_embedding(self, query: str) -> list[float]:
        def infer():
            content = "task: search result | query: " + query
            # Byte length bounds token count without a second tokenizer. Keep very
            # long inputs on the original, larger context for compatibility.
            if self.settings.multimodal_query_url and len(content.encode("utf-8")) <= 2000:
                return self.embed(content, timeout=60, query_only=True)
            return self.embed(content, timeout=60)

        return self._cached_embedding(query, 600, infer)

    def search(self, query: str, limit: int, kind: str = "", library_ids=None, file_ids=None) -> list[dict]:
        if not self.enabled or kind not in {"", "image", "video", "audio", "document"}:
            return []
        if library_ids == [] or file_ids == []:
            return []
        vector = self.query_embedding(query)
        return [hit for hit in self.vectors.search(vector, limit, kind, library_ids, file_ids, group_files=kind in ("", "document"))
                if float(hit.get("score") or 0) >= self.settings.multimodal_min_score]

    @contextmanager
    def _state(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.state_path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS media_index (
            file_id INTEGER PRIMARY KEY, signature TEXT NOT NULL, status TEXT NOT NULL,
            points INTEGER NOT NULL DEFAULT 0, coverage TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL)""")
        db.execute("CREATE TABLE IF NOT EXISTS worker_status (id INTEGER PRIMARY KEY, heartbeat REAL, status TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS controls(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS interactive_requests(id TEXT PRIMARY KEY,expires_at REAL)")
        db.execute("CREATE TABLE IF NOT EXISTS retry_state(file_id INTEGER PRIMARY KEY,attempts INTEGER,next_retry REAL,terminal INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS media_warnings(file_id INTEGER PRIMARY KEY,signature TEXT NOT NULL,message TEXT NOT NULL,updated_at REAL NOT NULL)")
        try:
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def maintenance_lock(self):
        """Cross-process lock shared by the writer and coordinated recovery backups."""
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        with (self.settings.data_dir / 'multimodal-maintenance.lock').open('a+b') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def policy(self) -> dict:
        defaults = {"paused": False, "mode": "continuous", "start_hour": 0, "end_hour": 7,
                    "order": "latest", "batch_size": self.settings.multimodal_batch_size,
                    "library_id": None, "kind": ""}
        with self._state() as db:
            row = db.execute("SELECT value FROM controls WHERE key='policy'").fetchone()
        return {**defaults, **(json.loads(row[0]) if row else {})}

    def set_policy(self, values: dict) -> dict:
        policy = {**self.policy(), **values}
        if policy['mode'] not in {'continuous', 'night'} or policy['order'] not in {'latest', 'oldest', 'smallest'}:
            raise ValueError('索引模式或顺序无效')
        if policy['kind'] not in {'', 'image', 'video', 'audio', 'document'}:
            raise ValueError('素材类型无效')
        if not 1 <= int(policy['batch_size']) <= 200 or any(not 0 <= int(policy[k]) <= 23 for k in ['start_hour','end_hour']):
            raise ValueError('索引批次或时间无效')
        with self._state() as db:
            db.execute("INSERT OR REPLACE INTO controls VALUES ('policy',?)", (json.dumps(policy),))
        return policy

    @contextmanager
    def interactive_request(self):
        # This is transient coordination, not durable application data. Inserting
        # and deleting SQLite leases forced two WAL commits into every uncached
        # query, making it wait on unrelated backup I/O or a busy index writer.
        # A shared advisory lock works across app/worker containers, supports
        # concurrent readers, and is released by the OS if a reader crashes.
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        with (self.settings.data_dir / 'multimodal-interactive.lock').open('a+b') as handle:
            fcntl.flock(handle, fcntl.LOCK_SH)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _interactive_active(self) -> bool:
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        with (self.settings.data_dir / 'multimodal-interactive.lock').open('a+b') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)
                return False

    def wait_reason(self) -> str:
        if self.stopping():return 'stopping'
        if self._interactive_active():return 'interactive'
        policy = self.policy()
        if policy['paused']:
            return 'paused'
        now = datetime.now()
        if policy['mode'] == 'night':
            start,end = int(policy['start_hour']),int(policy['end_hour'])
            allowed = start == end or (start <= now.hour < end if start < end else now.hour >= start or now.hour < end)
            if not allowed:
                return 'scheduled'
        with self._state() as db:
            if db.execute('SELECT COUNT(*) FROM interactive_requests WHERE expires_at>?', (time.time(),)).fetchone()[0]:
                return 'interactive'
        from app.services.hardware import memory_runtime
        memory = memory_runtime()
        if memory.get('available_bytes', 0) and memory['available_bytes'] < self.settings.multimodal_memory_floor_mb * 1024 * 1024:
            return 'low_memory'
        if memory.get('swap_total_bytes',0) and memory.get('swap_total_bytes',0)-memory.get('swap_used_bytes',0) < self.settings.min_free_swap_bytes:
            return 'low_swap'
        return ''

    def reset_checkpoints(self, ids: list[int]) -> int:
        # The caller holds maintenance_lock. Reset page progress too, unlike a retry.
        with self._state() as db:
            db.executemany("""UPDATE media_index SET status='pending',points=0,coverage='',error='',updated_at=0
                              WHERE file_id=?""", ((fid,) for fid in ids))
            db.executemany("DELETE FROM retry_state WHERE file_id=?", ((fid,) for fid in ids))
            db.executemany("DELETE FROM media_warnings WHERE file_id=?", ((fid,) for fid in ids))
        return len(ids)

    def _check_project_scope(self, fid):
        # The worker may have queued this file before a manager edited a project.
        with sqlite3.connect(f"file:{self.settings.database_path}?mode=ro", uri=True) as source:
            if source.execute("SELECT 1 FROM project_nas_settings WHERE exclude_ai=1 LIMIT 1").fetchone() and source.execute(
                "SELECT 1 FROM excluded_project_files WHERE file_id=? LIMIT 1", (fid,)
            ).fetchone():
                raise InterruptedError("项目已从 AI 索引排除")

    def retry(self, file_ids: list[int] | None = None) -> int:
        with self._state() as db:
            ids = file_ids if file_ids is not None else [r[0] for r in db.execute("SELECT file_id FROM media_index WHERE status='error'")]
            for file_id in ids:
                db.execute("UPDATE media_index SET status='pending',error='',updated_at=0 WHERE file_id=?",(file_id,))
                db.execute('DELETE FROM retry_state WHERE file_id=?',(file_id,))
        return len(ids)

    def health(self, *, query_only: bool = False) -> dict:
        if not self.enabled:
            return {'enabled':False,'reachable':False}
        try:
            base_url = self.settings.multimodal_query_url if query_only else self.settings.multimodal_base_url
            endpoint = self._validator._validate_endpoint(base_url or self.settings.multimodal_base_url)
            response = self._http.get(endpoint+'/health', timeout=5)
            return {'enabled':True,'reachable':response.is_success, 'status':response.json().get('status','unknown')}
        except (httpx.HTTPError,ValueError,KeyError,RuntimeError) as exc:
            return {'enabled':True,'reachable':False,'error':type(exc).__name__}

    def indexed_reference(self, file: dict, page: int | None = None) -> list[float] | None:
        """Reuse the exact indexed image/page, never an average of a document's pages."""
        if not self.enabled or not self.state_path.is_file():
            return None
        if not (file["kind"] == "image" and page is None or
                file["kind"] == "document" and type(page) is int and 1 <= page <= PAGE_LIMIT):
            return None
        signature = self.signature(file)
        index = (page or 1) - 1
        try:
            # A pending retry or a reset of the same generation invalidates its points.
            with closing(sqlite3.connect(self.state_path.resolve().as_uri() + "?mode=ro",
                                         uri=True, timeout=.15)) as db:
                ready = db.execute("""SELECT 1 FROM media_index WHERE file_id=? AND signature=?
                                    AND status='ready' AND points>?""",
                                   (file["id"], signature, index)).fetchone()
            if not ready:
                return None
            point_id = media_point_id(file["id"], signature, index)
            url = f"{self.settings.qdrant_url}/collections/{self.settings.multimodal_collection}/points"
            response = self._http.post(url, json={"ids": [point_id], "with_payload": True,
                                                  "with_vector": True}, timeout=2)
            response.raise_for_status()
            point, = response.json()["result"]
            payload = point["payload"]
            if (not isinstance(payload, dict) or point["id"] != point_id or payload["signature"] != signature or
                    payload["model_revision"] != MODEL_REVISION or payload.get("page_number") != page or
                    any(payload[key] != file[key] for key in ("library_id", "kind", "size", "mtime_ns")) or
                    payload["file_id"] != file["id"]):
                return None
            return validate_embedding(point["vector"])
        except (httpx.HTTPError, sqlite3.Error, TypeError, ValueError, KeyError, OverflowError, OSError):
            # Old collections, incomplete restores and missing points still have the pixel path.
            return None

    def image_search(self, content: dict, limit: int, kind='', library_ids=None, file_ids=None) -> list[dict]:
        if not self.enabled:
            raise ValueError('请先启用素材语义模型')
        if library_ids == [] or file_ids == []:
            return []
        # Changing filters need not rerun inference. Cache vectors, never the
        # reference pixels or the caller's authorized results.
        key = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).digest()
        vector = self._cached_embedding(key, 120, lambda: self.embed(content, timeout=90))
        return self.visual_hits(vector, limit, kind, library_ids, file_ids)

    def scene_search(self, query: str, limit: int, kind="", library_ids=None, file_ids=None):
        """Search only visual points. Never substitute filenames, captions or soundtracks."""
        if not self.enabled:
            raise ValueError("请先启用素材语义模型")
        if kind not in {"", "image", "video", "document"}:
            raise ValueError("画面检索仅支持图片、视频和文档")
        if library_ids == [] or file_ids == []:
            return []
        hits = self.visual_hits(self.query_embedding(query), limit, kind, library_ids, file_ids)
        return [hit for hit in hits if float(hit["score"]) >= self.settings.multimodal_min_score]

    def visual_hits(self, vector, limit, kind, library_ids, file_ids):
        if file_ids is None:
            return self.vectors.search(vector, limit, kind, library_ids, visual_only=kind != "audio")
        hits = []
        for start in range(0, len(file_ids), 2000):
            hits.extend(self.vectors.search(vector, limit, kind, library_ids, file_ids[start:start+2000],
                                            visual_only=kind != "audio"))
            hits.sort(key=similarity_hit_key)
            del hits[limit:]
        return hits

    def heartbeat(self, status="running"):
        with self._state() as db:
            db.execute("INSERT OR REPLACE INTO worker_status VALUES (1,?,?)", (time.time(), status))

    def status(self, library_ids=None) -> dict:
        result = {"enabled": self.enabled, "model": "EmbeddingGemma 2", "dimension": DIMENSION,
                  "indexed_files": 0, "indexed_points": 0, "total_media": 0, "errors": 0,
                  "video_coverage": "sampled_frames", "audio_coverage": "sampled_30s_segments"}
        result['policy']=self.policy() if self.enabled else {}
        if not self.state_path.exists() or library_ids == []:
            return result
        # Status counts only files visible to the caller, including library permissions.
        try:
            with sqlite3.connect(f"file:{self.state_path}?mode=ro", uri=True, timeout=5) as db:
                db.execute("ATTACH DATABASE ? AS source", (f"file:{self.settings.database_path}?mode=ro",))
                clause = ""
                params = []
                if library_ids is not None:
                    clause = " AND f.library_id IN (" + ",".join("?" for _ in library_ids) + ")"
                    params = list(library_ids)
                result["total_media"] = db.execute(f"""SELECT COUNT(*) FROM source.files f
                    JOIN source.libraries l ON l.id=f.library_id WHERE l.enabled=1
                    AND f.status<>'missing' AND f.id NOT IN (SELECT file_id FROM source.excluded_project_files)
                    AND {MEDIA_SQL}""" + clause, params).fetchone()[0]
                db.row_factory=sqlite3.Row
                entries=[dict(r) for r in db.execute(f"""SELECT m.*,f.mtime_ns,f.size,f.kind,f.name FROM media_index m
                    JOIN source.files f ON f.id=m.file_id JOIN source.libraries l ON l.id=f.library_id
                    WHERE l.enabled=1 AND f.status<>'missing' AND {MEDIA_SQL}
                    AND f.id NOT IN (SELECT file_id FROM source.excluded_project_files)"""+clause,params)]
                current=[r for r in entries if r['signature']==self.signature(r)]
                valid=[r for r in current if r['status']=='ready' and r['points']>0]
                failed=[r for r in current if r['status']=='error']
                result.update(indexed_files=len(valid),indexed_points=sum(r['points'] for r in valid),
                              errors=len(failed))
                result['pending_files']=max(0,result['total_media']-len(valid))
                terminal_ids=set()
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='retry_state'").fetchone():
                    terminal_ids={r[0] for r in db.execute('SELECT file_id FROM retry_state WHERE terminal=1')}
                result['terminal_errors']=sum(r['file_id'] in terminal_ids for r in failed)
                result['processable_pending_files']=max(0,result['pending_files']-result['terminal_errors'])
                result['queue_complete']=result['total_media']>0 and result['processable_pending_files']==0
                result['fully_indexed']=result['total_media']>0 and result['pending_files']==0
                active = [r for r in current if r['kind'] == 'document' and r['status'] != 'ready'
                          and r['coverage'].startswith('pages:') and r['coverage'][6:].isdigit()]
                result['document_progress'] = [
                    {'file_id': r['file_id'], 'name': r['name'], 'pages': r['points'],
                     'total': int(r['coverage'][6:]), 'status': r['status']}
                    for r in sorted(active, key=lambda r: -r['updated_at'])[:20]]
                recent=sorted(r['updated_at'] for r in valid if r['updated_at']>time.time()-3600)
                rate=(len(recent)-1)*3600/(recent[-1]-recent[0]) if len(recent)>1 and recent[-1]>recent[0] else 0
                result.update(files_per_hour=round(rate,1),eta_seconds=round(result['processable_pending_files']*3600/rate)
                              if rate and result['processable_pending_files'] else None)
                result['error_files']=[{'file_id':r['file_id'],'error':r['error'],
                    'action': '请从可靠备份恢复原图后重试，系统不会补写或忽略缺失数据'
                    if 'truncated' in r['error'].lower() or '图片数据不完整' in r['error']
                    else '查看失败原因后单独重试该素材'} for r in failed][:20]
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='media_warnings'").fetchone():
                    valid_ids = {r['file_id']: r['signature'] for r in valid}
                    warnings = [dict(r) for r in db.execute('SELECT file_id,signature,message FROM media_warnings')
                                if valid_ids.get(r['file_id']) == r['signature']]
                    result['partial_files'] = len(warnings)
                    result['warning_files'] = [{'file_id':r['file_id'],'warning':r['message']} for r in warnings[:20]]
                worker = db.execute("SELECT heartbeat,status FROM worker_status WHERE id=1").fetchone()
                if worker:
                    result.update(worker_alive=time.time() - worker[0] < 900, worker_status=worker[1])
        except sqlite3.Error:
            logger.warning("多模态索引状态暂不可用", exc_info=True)
        return result

    def signature(self, file: dict) -> str:
        value = [MODEL_REVISION, file["mtime_ns"], file["size"], self.settings.multimodal_video_frames,
                 self.settings.multimodal_audio_segments]
        if file.get('kind') == 'document':
            value += ['design-pages-v2', PAGE_LIMIT]
        if file.get('kind') == 'video':
            value += ['scene-audio-v2', self.settings.multimodal_scene_frames, self.settings.multimodal_video_audio]
        return hashlib.sha256(json.dumps(value).encode()).hexdigest()

    def source_path(self, file: dict) -> Path:
        return indexed_source_path(self.settings, file)

    def _index_source_path(self, file: dict) -> Path:
        self._check_project_scope(file["id"])
        return self.source_path(file)

    @staticmethod
    def image_input(path: Path, *, preview=None) -> dict:
        from app.services.extractors import _convert_image
        with tempfile.TemporaryDirectory(prefix="gemma-image-") as tmp:
            try:
                image = Image.open(path)
            except (OSError, ValueError):
                converted = Path(tmp) / "source.jpg"
                _convert_image(path, converted)
                image = Image.open(converted)
            with image:
                try:
                    prepared = ImageOps.exif_transpose(image).convert("RGB")
                except OSError as exc:
                    if 'truncated' in str(exc).lower() or 'broken data stream' in str(exc).lower():
                        raise ValueError('原始图片数据不完整，请从可靠备份恢复后重试') from exc
                    raise
                prepared.thumbnail((960, 960))
                buffer = io.BytesIO()
                prepared.save(buffer, format="JPEG", quality=88)
                if preview is not None:
                    preview(prepared)
        encoded = base64.b64encode(buffer.getvalue()).decode()
        return {"content": [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + encoded}}]}

    def media_inputs(self, file: dict, path: Path, temporary: Path):
        kind = file["kind"]
        if kind == "image":
            try:
                from app.services.thumbnails import prefill
                # Reference queries and partial recoveries do not own a persistent grid entry.
                callback = None
                if file.get("path") == str(path) and self.settings.thumbnail_size <= 960:
                    callback = lambda im: prefill(self.settings, file, im)
                image = self.image_input(path, preview=callback)
            except (ValueError, OSError):
                if path.suffix.lower() != ".png":
                    raise
                from app.services.png_prefix import search_png_prefix
                prefix = temporary / "search-prefix.png"
                recovered = search_png_prefix(path, prefix)
                if not recovered:
                    raise
                rows, height = recovered
                image = self.image_input(prefix)
                yield image, "图片可读区域", None, None
                yield None, f"PNG 原件不完整，仅索引前 {rows}/{height} 行。请从备份恢复原件后重新扫描。", None, None
                return
            yield image, "直接图片", None, None
            return
        from app.services.extractors import _probe_media
        duration = float(file.get("duration") or _probe_media(path).get("duration") or 0)
        if kind == "video":
            from app.services.media_sampling import sample_video_frames
            frames = sample_video_frames(path, temporary, duration, self.settings.multimodal_video_frames)
            from app.services.media_exports import scene_frames
            if self.settings.multimodal_scene_frames:
                frames += scene_frames(path,temporary,self.settings.multimodal_scene_frames,duration)
            seen=[]
            for timestamp, frame in sorted(frames):
                if any(abs(timestamp-existing)<0.5 for existing in seen):continue
                if not seen:
                    from app.services.thumbnails import prefill
                    prefill(self.settings, file, frame)
                seen.append(timestamp)
                yield self.image_input(frame), "直接视频画面", timestamp, timestamp
            if self.settings.multimodal_video_audio and _probe_media(path).get('metadata',{}).get('audio_codec'):
                try:
                    for content,label,start,end in self.media_inputs({**file,'kind':'audio'},path,temporary):
                        yield content,'视频音轨',start,end
                except (ValueError, subprocess.SubprocessError, OSError):
                    # Optional audio must not discard already extracted visual evidence.
                    yield None, '视频音轨未完成：抽样音轨读取失败，画面索引保留', None, None
        elif kind == "audio" and duration > 0:
            count = min(self.settings.multimodal_audio_segments, max(1, math.ceil(duration / 30)))
            for index in range(count):
                start = index * 30 if duration <= count * 30 else (duration - 30) * index / max(1, count - 1)
                target = temporary / f"audio-{index}.wav"
                subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-threads", "1", "-filter_threads", "1", "-y", "-ss", str(start),
                                "-i", str(path), "-t", "30", "-vn", "-ac", "1", "-ar", "16000",
                                "-c:a", "pcm_s16le", str(target)], check=True, capture_output=True, timeout=120)
                from app.services.media_sampling import validated_audio
                audio_bytes = validated_audio(target)
                with wave.open(io.BytesIO(audio_bytes), 'rb') as audio:
                    sample_duration = audio.getnframes() / audio.getframerate()
                content = {"content": [{"type": "input_audio", "input_audio": {
                    "data": base64.b64encode(audio_bytes).decode(), "format": "wav"}}]}
                yield content, "直接音频片段", start, min(duration, start + sample_duration)

    def index_file(self, file: dict):
        with self.maintenance_lock():
            return self._index_file(file)

    def _document_batch(self, file, path, signature):
        """Checkpoint acknowledged pages only. Stable point IDs make replays idempotent."""
        pdf = document_pdf(self.settings, path)
        total = page_count(pdf)
        limit = min(total, PAGE_LIMIT)
        fid = int(file["id"])
        url = f"{self.settings.qdrant_url}/collections/{self.settings.multimodal_collection}/points"
        coverage = f"pages:{limit}"
        with self._state() as db:
            row = db.execute("SELECT points FROM media_index WHERE file_id=? AND signature=? AND coverage=?",
                             (fid, signature, coverage)).fetchone()
        done = row[0] if row and 0 <= row[0] <= limit else 0
        self.vectors._ensure_collection(DIMENSION)
        current = [{"key": "file_id", "match": {"value": fid}},
                   {"key": "signature", "match": {"value": signature}}]
        if done:
            # The model database and its vector collection may have been restored separately.
            response = self._http.post(url + "/count", json={"exact": True, "filter": {"must": [
                *current, {"key": "page_number", "range": {"lte": done}}]}}, timeout=30)
            response.raise_for_status()
            if response.json()["result"]["count"] != done:
                done = 0
        def checkpoint():
            with self._state() as db:
                db.execute("INSERT OR REPLACE INTO media_index VALUES (?,?,?,?,?,?,?)",
                           (fid, signature, "indexing", done, coverage, "", time.time()))
        checkpoint()
        pending = []
        self.settings.cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.settings.cache_dir, prefix="gemma-pages-") as tmp:
            try:
                for page in range(done + 1, min(limit, done + PAGE_BATCH) + 1):
                    self.heartbeat('indexing')
                    if self.wait_reason():
                        raise InterruptedError("索引让出交互或维护窗口")
                    frame = Path(tmp) / "page.jpg"
                    frame.unlink(missing_ok=True)
                    render_page(pdf, page, frame)
                    self._check_project_scope(fid)
                    vector = self.embed(self.image_input(frame))
                    label = f"文档 · 第 {page} 页"
                    payload = {"file_id": fid, "library_id": int(file["library_id"]), "kind": "document",
                               "mtime_ns": int(file["mtime_ns"]), "size": int(file["size"]), "signature": signature,
                               "source_label": label, "content": label, "page_number": page,
                               "model_revision": MODEL_REVISION}
                    pending.append({"id": media_point_id(fid, signature, page - 1),
                                    "vector": vector, "payload": payload})
            finally:
                if pending:
                    self._index_source_path(file)
                    self._http.put(url + "?wait=true", json={"points": pending}, timeout=60).raise_for_status()
                    done += len(pending)
                    checkpoint()
        if done < limit:
            return 0
        self._index_source_path(file)
        self._http.post(url + "/delete?wait=true", json={"filter": {
            "must": current[:1], "must_not": current[1:]}}, timeout=60).raise_for_status()
        with self._state() as db:
            db.execute("INSERT OR REPLACE INTO media_index VALUES (?,?,?,?,?,?,?)",
                       (fid, signature, "ready", done, "design_pages", "", time.time()))
            db.execute("DELETE FROM retry_state WHERE file_id=?", (fid,))
            db.execute("DELETE FROM media_warnings WHERE file_id=?", (fid,))
            if total > limit:
                db.execute("INSERT INTO media_warnings VALUES (?,?,?,?)",
                           (fid, signature, f"共 {total} 页，画面搜索覆盖前 {limit} 页", time.time()))
        return done

    def _index_file(self, file: dict):
        path = self._index_source_path(file)
        signature = self.signature(file)
        if file["kind"] == "document":
            return self._document_batch(file, path, signature)
        points = []
        warnings = []
        self.settings.cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.settings.cache_dir, prefix="gemma-media-") as tmp:
            for index, (content, label, start, end) in enumerate(self.media_inputs(file, path, Path(tmp))):
                if content is None:
                    warnings.append(label)
                    continue
                self.heartbeat('indexing')
                # Queries use a separate inference slot and prevent subsequent background requests.
                if self.wait_reason():
                    raise InterruptedError('索引让出交互或维护窗口')
                try:
                    self._check_project_scope(file["id"])
                    vector = self.embed(content)
                except (httpx.HTTPError, ValueError):
                    if file['kind'] != 'video' or label != '视频音轨':
                        raise
                    warnings.append('视频音轨未完成：音轨向量生成失败，画面索引保留')
                    continue
                payload = {"file_id": int(file["id"]), "library_id": int(file["library_id"]),
                           "kind": file["kind"], "mtime_ns": int(file["mtime_ns"]), "size": int(file["size"]),
                           "signature": signature, "source_label": label, "start_time": start, "end_time": end,
                           "content": label + (f" · {start:.1f} 秒" if start is not None else ""),
                           "model_revision": MODEL_REVISION}
                if file['kind'] == 'video':
                    payload['sampling_revision'] = 'boundary-v3'
                points.append({"id": media_point_id(file["id"], signature, index),
                               "vector": vector, "payload": payload})
        if not points:
            raise ValueError("未提取到可索引的素材内容")
        self._index_source_path(file)  # A file that changed during inference must not be published.
        self.vectors._ensure_collection(DIMENSION)
        url = f"{self.settings.qdrant_url}/collections/{self.settings.multimodal_collection}/points"
        response = self._http.put(url + "?wait=true", json={"points": points}, timeout=60)
        response.raise_for_status()
        # Publish first, then remove previous generations and excess points from
        # a same-generation retry with fewer successfully decoded segments.
        response = self._http.post(url + "/delete?wait=true", json={"filter": {
            "must": [{"key": "file_id", "match": {"value": int(file["id"])}}],
            "must_not": [{"has_id": [point['id'] for point in points]}]}}, timeout=60)
        response.raise_for_status()
        coverage = {"image": "image", "video": "sampled_frames", "audio": "sampled_audio"}[file["kind"]]
        with self._state() as db:
            db.execute("INSERT OR REPLACE INTO media_index VALUES (?,?,?,?,?,?,?)",
                       (file["id"], signature, "ready", len(points), coverage, "", time.time()))
        with self._state() as db:
            db.execute('DELETE FROM retry_state WHERE file_id=?',(file['id'],))
            db.execute('DELETE FROM media_warnings WHERE file_id=?',(file['id'],))
            if warnings:
                db.execute('INSERT INTO media_warnings VALUES (?,?,?,?)',
                           (file['id'],signature,'；'.join(dict.fromkeys(warnings)),time.time()))
        return len(points)

    def run_batch(self) -> dict:
        reason = self.wait_reason()
        if reason:
            self.heartbeat(reason)
            return {'ready':0,'errors':0,'waiting':reason}
        self.heartbeat()
        policy = self.policy()
        with sqlite3.connect(f"file:{self.settings.database_path}?mode=ro", uri=True) as source:
            source.row_factory = sqlite3.Row
            files = [dict(row) for row in source.execute(f"""SELECT f.* FROM files f JOIN libraries l ON l.id=f.library_id
                WHERE l.enabled=1 AND f.status<>'missing' AND {MEDIA_SQL}
                  AND f.id NOT IN (SELECT file_id FROM excluded_project_files)""")]
        all_ids={int(f['id']) for f in files}
        with self._state() as db:
            indexed = {int(row['file_id']):dict(row) for row in db.execute('SELECT * FROM media_index')}
            retries={int(r['file_id']):dict(r) for r in db.execute('SELECT * FROM retry_state')}
            db.execute('DELETE FROM interactive_requests WHERE expires_at<?',(time.time(),))
        for file_id in set(indexed)-all_ids:
            with self.maintenance_lock():
                url=f'{self.settings.qdrant_url}/collections/{self.settings.multimodal_collection}/points/delete?wait=true'
                response=self._http.post(url,json={'filter':{'must':[{'key':'file_id','match':{'value':file_id}}]}},timeout=60)
                if response.status_code!=404:response.raise_for_status()
                with self._state() as db:
                    db.execute('DELETE FROM media_index WHERE file_id=?',(file_id,))
                    db.execute('DELETE FROM retry_state WHERE file_id=?',(file_id,))
                    db.execute('DELETE FROM media_warnings WHERE file_id=?',(file_id,))
        if policy['library_id'] is not None:
            files=[f for f in files if int(f['library_id'])==int(policy['library_id'])]
        if policy['kind']:
            files=[f for f in files if f['kind']==policy['kind']]
        files.sort(key=lambda f:(f['size'],f['id']) if policy['order']=='smallest' else (f['mtime_ns'],f['id']),reverse=policy['order']=='latest')
        # Rotate incomplete documents behind untouched files of equal priority.
        def last_attempt(file):
            row = indexed.get(int(file['id']))
            if row and row['status'] == 'indexing' and row['signature'] == self.signature(file):
                return row['updated_at']
            return 0
        files.sort(key=last_attempt)
        ready=errors=progress=0
        for file in files:
            previous=indexed.get(int(file['id']))
            same=previous and previous['signature']==self.signature(file)
            retry=retries.get(int(file['id']),{}) if same else {}
            if same and ((previous['status']=='ready' and previous['points']>0) or retry.get('terminal') or time.time()<retry.get('next_retry',0)):
                continue
            reason=self.wait_reason()
            if reason:
                self.heartbeat(reason)
                break
            try:
                self.heartbeat('indexing')
                points=self.index_file(file)
                if not points:
                    progress += 1
                else:
                    ready+=1
                logger.info('多模态索引批次 file_id=%s kind=%s points=%s',file['id'],file['kind'],points)
            except InterruptedError:
                reason=self.wait_reason() or 'interactive'
                self.heartbeat(reason)
                break
            except Exception as exc:
                errors+=1
                attempts=int(retry.get('attempts',0))+1
                with self._state() as db:
                    db.execute("""INSERT INTO media_index VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(file_id) DO UPDATE SET status='error',error=excluded.error,
                        points=CASE WHEN signature=excluded.signature THEN points ELSE 0 END,
                        coverage=CASE WHEN signature=excluded.signature THEN coverage ELSE '' END,
                        updated_at=excluded.updated_at,signature=excluded.signature""",
                        (file['id'],self.signature(file),'error',0,'',str(exc)[:500],time.time()))
                    db.execute('INSERT OR REPLACE INTO retry_state VALUES (?,?,?,?)',
                               (file['id'],attempts,time.time()+min(3600,60*2**min(attempts,6)),int(attempts>=3)))
                logger.warning('多模态索引失败 file_id=%s: %s',file['id'],exc)
            self.heartbeat('indexing')
            if ready+errors+progress>=policy['batch_size']:break
        self.heartbeat(reason or ('indexing' if ready+errors+progress else 'waiting'))
        return {'ready':ready,'errors':errors,'total_media':len(files),'waiting':reason}
