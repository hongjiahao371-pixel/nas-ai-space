from __future__ import annotations

import hashlib
import logging
import secrets
import time
from contextlib import closing
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, RLock
from datetime import datetime, timedelta, timezone
from functools import cached_property
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlsplit

import httpx

from app.config import Settings
from app.database import Database
from app.services.proxy import LOW_BITRATE_PROFILES, generate_proxy, low_bitrate_path, usable_proxy
from app.services.scanner import indexed_source_path
from app.services.share_watermarks import render_share_watermark, watermark_copy
from app.services.workspaces import WorkspaceService, share_expiry_utc, share_is_active, shared_versions


logger = logging.getLogger(__name__)
MAX_ASSETS = 20
MAX_OBJECT_BYTES = 512 * 1024 * 1024
MAX_SHARE_BYTES = 4 * 1024 * 1024 * 1024
SIGNED_URL_SECONDS = 300
OBJECT_PREFIX = "nas-ai-space/video-cache/"


def cache_limits(database: Database) -> dict[str, int]:
    # One settings row keeps all three ceilings consistent during updates.
    return database.get_setting("share_cache_limits") or {
        "max_assets": MAX_ASSETS, "max_object_bytes": MAX_OBJECT_BYTES, "max_share_bytes": MAX_SHARE_BYTES,
    }


class ShareCloudCache:
    def __init__(self, database: Database, settings: Settings):
        self.database = database
        self.settings = settings
        self.workspaces = WorkspaceService(database)
        self._lock = RLock()
        self._testing = Lock()
        self.origin = self._origin(settings.share_cache_endpoint)
        self.backend = hashlib.sha256(
            f"{self.origin}\n{settings.share_cache_bucket}\n{settings.share_cache_region}".encode(),
        ).hexdigest()

    @staticmethod
    def _origin(endpoint: str) -> str:
        try:
            url = urlsplit(endpoint)
            secure = url.scheme == "https" or (url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"})
            if not secure or not url.hostname or url.username is not None or url.path or url.query or url.fragment:
                return ""
            if not url.netloc.isascii() or not all(char.isalnum() or char in ".-:[]" for char in url.netloc):
                return ""
            _ = url.port
            return f"{url.scheme}://{url.netloc}"
        except ValueError:
            return ""

    @property
    def configured(self) -> bool:
        return bool(self.origin and self.settings.share_cache_bucket and self.settings.share_cache_access_key
                    and self.settings.share_cache_secret_key)

    @cached_property
    def client(self):
        from botocore.config import Config
        from botocore.session import get_session

        return get_session().create_client(
            "s3", endpoint_url=self.origin, region_name=self.settings.share_cache_region,
            aws_access_key_id=self.settings.share_cache_access_key,
            aws_secret_access_key=self.settings.share_cache_secret_key,
            config=Config(
                signature_version="s3v4", s3={"addressing_style": "path"},
                connect_timeout=5, read_timeout=30, retries={"max_attempts": 1, "mode": "standard"},
                request_checksum_calculation="when_required", response_checksum_validation="when_required",
            ),
        )

    @staticmethod
    def _fingerprint(path: Path) -> tuple[int, str]:
        info = path.stat()
        return info.st_size, f"{info.st_size}:{info.st_mtime_ns}"

    def object_for(self, share_id: int, version_id: int, quality: str, path: Path, recipe: str = "") -> str:
        if not self.configured:
            return ""
        try:
            _, fingerprint = self._fingerprint(path)
        except OSError:
            return ""
        row = self.database.fetchone(
            """SELECT o.object_key FROM cloud_cache_objects o JOIN cloud_cache_links l USING(object_key)
               WHERE o.backend = ? AND l.share_id = ? AND o.version_id = ? AND o.quality = ?
                 AND o.fingerprint = ? AND o.ready = 1 AND julianday(l.expires_at) > julianday('now')""",
            (self.backend, share_id, version_id, quality, recipe or fingerprint),
        )
        if row:
            return row["object_key"]
        row = self.database.fetchone(
            """SELECT object_key FROM share_video_cache
               WHERE backend = ? AND share_id = ? AND version_id = ? AND quality = ? AND fingerprint = ?
               AND ready = 1 AND julianday(expires_at) > julianday('now')""",
            (self.backend, share_id, version_id, quality, fingerprint),
        )
        return row["object_key"] if row else ""

    def signed_url(self, share_id: int, object_key: str) -> str:
        if not self.configured or not object_key.startswith(OBJECT_PREFIX):
            return ""
        share = self.workspaces.share(share_id, with_options=True)
        if not share_is_active(share):
            return ""
        quality = share["options"].get("cloud_quality")
        row = self.database.fetchone(
            """SELECT l.expires_at FROM cloud_cache_links l JOIN cloud_cache_objects o USING(object_key)
               WHERE o.backend = ? AND l.share_id = ? AND l.object_key = ? AND o.quality = ?
                 AND o.ready = 1 AND julianday(l.expires_at) > julianday('now')""",
            (self.backend, share_id, object_key, quality),
        ) or self.database.fetchone(
            """SELECT expires_at FROM share_video_cache WHERE backend = ? AND share_id = ?
               AND object_key = ? AND quality = ? AND ready = 1 AND julianday(expires_at) > julianday('now')""",
            (self.backend, share_id, object_key, quality),
        )
        if not row:
            return ""
        try:
            deadline = share_expiry_utc(row["expires_at"])
        except ValueError:
            return ""
        if deadline is None:
            return ""
        share_deadline = share_expiry_utc(share["expires_at"])
        if share_deadline is not None:
            deadline = min(deadline, share_deadline)
        seconds = int((deadline - datetime.now(timezone.utc)).total_seconds())
        if seconds < 10:
            return ""
        try:
            return self.client.generate_presigned_url(
                "get_object", Params={"Bucket": self.settings.share_cache_bucket, "Key": object_key},
                ExpiresIn=min(seconds, SIGNED_URL_SECONDS), HttpMethod="GET",
            )
        except Exception:
            logger.warning("无法签发云缓存播放地址，将继续使用 NAS 视频")
            return ""

    def _share(self, share_id: int, revision: str | None = None) -> dict:
        share = self.workspaces.share(share_id, with_options=True)
        if not share_is_active(share):
            raise ValueError("分享已关闭或已过期")
        if revision is not None and str(share["options"].get("cloud_revision") or "") != revision:
            raise ValueError("缓存配置已更新")
        return share

    def _cached_version(self, share: dict, version: dict, quality: str, logo: str) -> tuple[str, Path] | None:
        """Check the same rendition and object identity as customer playback, without rendering or signing."""
        if not version["path"] or version["status"] == "missing":
            return None
        try:
            indexed_source_path(self.settings, version)
        except (OSError, ValueError):
            return None
        recipe = ""
        if share["options"].get("file_watermark"):
            copy = watermark_copy(self.database, self.settings, share, version,
                                  source=Path(version["path"]), logo=logo)
            if not copy:
                return None
            base, recipe = copy.destination, copy.key
        else:
            base = Path(version["proxy_path"] or "")
        if not usable_proxy(base):
            return None
        path = low_bitrate_path(base, quality)
        key = self.object_for(share["id"], version["id"], quality, path, recipe) if usable_proxy(path) else ""
        return (key, path) if key else None

    def _remote_state(self, cached: tuple[str, Path] | None) -> str:
        if not cached:
            return "absent"
        key, path = cached
        if not self.valid_object_key(key):
            return "unknown"
        try:
            meta = self.client.head_object(Bucket=self.settings.share_cache_bucket, Key=key)
            return "verified" if meta["ContentLength"] == path.stat().st_size else "mismatch"
        except Exception as exc:
            code = getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode")
            return "missing" if code == 404 else "unknown"

    def verify_content(self, share_id: int, version_id: int) -> str:
        # Resolve the key from the current share, never from a client-supplied path.
        def resolve():
            options, _, _, videos, cached = self._delivery_videos(share_id)
            for video, entry in zip(videos, cached):
                if video["id"] == version_id and entry and self.valid_object_key(entry[0]):
                    return options.get("cloud_revision"), entry
            raise ValueError("该视频未缓存或已不在交付范围内")

        revision, (key, path) = resolve()
        try:
            start = time.monotonic()
            fingerprint = self._fingerprint(path)
            size = fingerprint[0]
            remote = self.client.get_object(Bucket=self.settings.share_cache_bucket, Key=key)
            result = "different"
            with closing(remote["Body"]) as body, path.open("rb") as local:
                if remote.get("ContentLength") == size:
                    remaining = size
                    while remaining:
                        if time.monotonic() - start > 120:
                            raise TimeoutError
                        chunk = body.read(min(1024 * 1024, remaining))
                        if not chunk or chunk != local.read(len(chunk)):
                            break
                        remaining -= len(chunk)
                    if remaining == 0 and not body.read(1) and not local.read(1):
                        result = "identical"
            if fingerprint != self._fingerprint(path):
                raise OSError
        except Exception:
            raise ValueError("无法完整读取代理，请检查本地文件和云存储后重试") from None
        if (revision, (key, path)) != resolve():
            raise ValueError("核对期间交付内容已更新，请刷新后重试")
        return result

    def video_scope(self, share, limits=None):
        """Bound the snapshot by both assets and video versions, without loading comments."""
        max_assets = (limits or cache_limits(self.database))["max_assets"]
        page = self.workspaces.list_assets(
            share["project_id"], **self.workspaces.share_asset_filters(share), limit=max_assets + 1,
        )
        if page["total"] > max_assets:
            raise ValueError(f"一次最多缓存 {max_assets} 项交付素材，请缩小分享范围")
        pinned = share["options"].get("version_id")
        history = bool(share["can_view_versions"] and pinned is None)
        selected = {item["id"]: pinned or item["version_id"] for item in page["items"]}
        if not selected:
            return page, []
        field = "av.asset_id" if history else "av.id"
        rows = self.database.fetchall(
            f"""SELECT av.id, av.asset_id, av.file_id, av.kind, av.version_number, av.proxy_path,
                       f.path, f.status, f.size, f.mtime_ns
                FROM asset_versions av LEFT JOIN files f ON f.id=av.file_id
                WHERE {field} IN ({','.join('?' for _ in selected)}) AND av.archived_at IS NULL AND av.kind='video'
                ORDER BY av.asset_id, av.version_number DESC LIMIT ?""",
            [*(selected if history else selected.values()), max_assets + 1],
        )
        videos = [v for v in rows if history or selected.get(v["asset_id"]) == v["id"]]
        if len(videos) > max_assets:
            raise ValueError(f"一次最多缓存 {max_assets} 个视频版本，请缩小范围或仅分享当前版")
        return page, videos

    def _delivery_videos(self, share_id: int):
        if not self.configured:
            raise ValueError("管理员尚未配置对象存储")
        share = self._share(share_id)
        options = share["options"]
        quality = options.get("cloud_quality")
        if quality not in LOW_BITRATE_PROFILES:
            raise ValueError("此链接未启用有效的视频云缓存")
        page, videos = self.video_scope(share)
        logo = self.workspaces.share_logo(share_id) if options.get("watermark_logo") else ""
        cached = [self._cached_version(share, v, quality, logo) for v in videos]
        return options, quality, page, videos, cached

    def progress(self, share_id: int, *, details: bool = False, verify: bool = False) -> dict:
        options, quality, page, videos, cached = self._delivery_videos(share_id)
        states = ["registered" if entry else "absent" for entry in cached]
        if verify and any(cached):
            # Explicit manager action only. Routine polling must stay local.
            with ThreadPoolExecutor(max_workers=4) as pool:
                states = list(pool.map(self._remote_state, cached))
            self._share(share_id, str(options.get("cloud_revision") or ""))
        ready = sum(value in {"registered", "verified"} for value in states)
        task = self.database.fetchone(
            """SELECT status, progress FROM tasks
               WHERE type='share_cloud_cache' AND json_valid(payload_json)
                 AND json_extract(payload_json,'$.share_id')=?
                 AND coalesce(json_extract(payload_json,'$.revision'),'')=?
               ORDER BY (status='running') DESC, (status='pending') DESC,
                        coalesce(finished_at,created_at) DESC, id DESC LIMIT 1""",
            (share_id, str(options.get("cloud_revision") or "")),
        )
        status = task["status"] if task else "idle"
        if status == "pending":
            status = "queued"
        elif status not in {"running", "completed", "failed", "cancelled"}:
            status = "idle"
        active = status in {"queued", "running"}
        fraction = ready / len(videos) if videos else 0
        if active:
            fraction = task["progress"]
        result = {"quality": quality, "total": len(videos), "ready": ready, "active": active,
                  "status": status, "progress": max(0, min(1, fraction))}
        if details or verify:
            titles = {item["id"]: item["title"] for item in page["items"]}
            result["videos"] = [
                {"version_id": v["id"], "version_number": v["version_number"],
                 "title": titles[v["asset_id"]], "state": value}
                for v, value in zip(videos, states)
            ]
        return result

    def _rendition(self, share: dict, version: dict, file: dict, quality: str,
                   progress: Callable[[float, str], None], cancelled: Callable[[], bool]) -> tuple[Path, str]:
        indexed_source_path(self.settings, file)
        if share["options"].get("file_watermark"):
            copy = watermark_copy(self.database, self.settings, share, version)
            if not copy:
                raise ValueError("水印副本无法生成")
            if not render_share_watermark(self.database, self.settings, share["id"], copy, cancelled,
                                          ensure_quality=quality):
                raise ValueError("分享已关闭或删除")
            return low_bitrate_path(copy.destination, quality), copy.key
        result = generate_proxy(
            self.database, self.settings, version["id"], progress, cancelled,
            f"{file['size']}:{file['mtime_ns']}", ensure_quality=quality,
        )
        return low_bitrate_path(Path(result["proxy_path"]), quality), ""

    def _still_shared(self, share_id: int, revision: str, version: dict, file: dict) -> bool:
        # A long render may overlap a folder move, source rescan or cover change.
        share = self._share(share_id, revision)
        asset = self.workspaces.asset_detail(version["asset_id"])
        if not asset or not self.workspaces.share_allows_asset(share, asset["id"]):
            return False
        if not any(v["id"] == version["id"] and v["file_id"] == file["id"]
                   for v in shared_versions(asset, share)):
            return False
        current = self.database.get_file(file["id"])
        if not current or any(current[k] != file[k] for k in ("path", "size", "mtime_ns")):
            return False
        try:
            indexed_source_path(self.settings, current)
        except (OSError, ValueError):
            return False
        return True

    def prepare(
        self, share_id: int, progress: Callable[[float, str], None], cancelled: Callable[[], bool],
        expected_revision: str | None = None, repair_version: int | None = None,
    ) -> dict[str, int]:
        if not self.configured:
            raise RuntimeError("云视频缓存尚未配置")
        share = self._share(share_id, expected_revision)
        revision = str(share["options"].get("cloud_revision") or "")
        quality = share["options"].get("cloud_quality")
        if quality not in LOW_BITRATE_PROFILES:
            raise ValueError("此分享没有选择云缓存画质")
        limits = cache_limits(self.database)
        _, videos = self.video_scope(share, limits)
        max_object, max_share = limits["max_object_bytes"], limits["max_share_bytes"]
        if repair_version is not None:
            videos = [v for v in videos if v["id"] == repair_version]
            if not videos:
                raise ValueError("该版本已不在交付范围内")
        expiry = datetime.now(timezone.utc) + timedelta(days=self.settings.share_cache_days)
        share_deadline = share_expiry_utc(share["expires_at"])
        if share_deadline is not None:
            expiry = min(expiry, share_deadline)
        uploaded = missing = covered = total_size = 0
        privacy_checked = False
        references: set[str] = set()
        for index, target in enumerate(videos):
            if cancelled():
                raise InterruptedError
            self._share(share_id, revision)
            asset = self.workspaces.asset_detail(target["asset_id"])
            if asset is None or not self.workspaces.share_allows_asset(share, target["asset_id"]):
                continue
            version = next((v for v in shared_versions(asset, share) if v["id"] == target["id"]), None)
            if not version or version["kind"] != "video" or version["file_id"] != target["file_id"]:
                continue
            file = self.database.get_file(version["file_id"]) if version.get("file_id") else None
            if not file or file["status"] == "missing":
                missing += 1
                continue
            try:
                count = len(videos)
                path, recipe = self._rendition(
                    share, version, file, quality,
                    lambda pct, message: progress((index + pct * .85) / count, f"{index+1}/{count} · {message}"),
                    cancelled,
                )
                if not usable_proxy(path):
                    raise ValueError("未生成可播放的代理")
            except InterruptedError:
                raise
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, IndexError):
                logger.warning("无法生成云缓存视频，分享 %s，版本 %s", share_id, version["id"])
                missing += 1
                continue
            if cancelled():
                raise InterruptedError
            if not self._still_shared(share_id, revision, version, file):
                missing += 1
                continue
            size, fingerprint = self._fingerprint(path)
            if not 0 < size <= max_object:
                raise ValueError(f"请检查视频代理，单个文件须在 {max_object // 1048576} MiB 以内")
            if total_size + size > max_share:
                raise ValueError(f"云缓存达到单分享 {max_share // 1048576} MiB 限制")
            total_size += size
            with self._lock:
                self._share(share_id, revision)
                if repair_version is not None:
                    used = self.database.fetchone(
                        """SELECT coalesce(sum(o.size), 0) AS bytes FROM cloud_cache_links l
                           JOIN cloud_cache_objects o USING(object_key)
                           WHERE l.share_id=? AND o.backend=? AND o.version_id<>? AND o.ready=1
                             AND julianday(l.expires_at)>julianday('now')""",
                        (share_id, self.backend, repair_version),
                    )
                    if used["bytes"] + size > max_share:
                        raise ValueError(f"云缓存达到单分享 {max_share // 1048576} MiB 限制")
                object_row = self.database.fetchone(
                    """SELECT object_key, ready FROM cloud_cache_objects
                       WHERE backend = ? AND version_id = ? AND quality = ? AND fingerprint = ?""",
                    (self.backend, version["id"], quality, recipe or fingerprint),
                )
                if object_row and object_row["ready"] == -1:
                    raise RuntimeError("旧云缓存正在清理，请完成后再刷新")
                if repair_version is not None or not object_row or object_row["ready"] != 1:
                    if not privacy_checked:
                        self._check_bucket()
                        privacy_checked = True
                    if cancelled():
                        raise InterruptedError
                    if not self._still_shared(share_id, revision, version, file):
                        missing += 1
                        continue
                    object_key = self._upload(version["id"], quality, path, recipe or fingerprint, size, fingerprint)
                    uploaded += 1
                else:
                    object_key = object_row["object_key"]
                if cancelled():
                    raise InterruptedError
                if not self._still_shared(share_id, revision, version, file):
                    missing += 1
                    continue
                with self.database.transaction() as connection:
                    self._check_link_revision(connection, share_id, revision, quality)
                    if repair_version is not None:
                        connection.execute(
                            """DELETE FROM cloud_cache_links WHERE share_id=? AND object_key<>?
                               AND object_key IN (SELECT object_key FROM cloud_cache_objects
                                                  WHERE backend=? AND version_id=?)""",
                            (share_id, object_key, self.backend, repair_version),
                        )
                    if not connection.execute(
                        "SELECT 1 FROM cloud_cache_objects WHERE object_key=? AND ready=1", (object_key,),
                    ).fetchone():
                        raise RuntimeError("旧云缓存正在清理，请完成后再刷新")
                    connection.execute(
                        """INSERT INTO cloud_cache_links(share_id, object_key, expires_at) VALUES (?, ?, ?)
                           ON CONFLICT(share_id, object_key) DO UPDATE SET expires_at=excluded.expires_at""",
                        (share_id, object_key, expiry.isoformat()),
                    )
                    connection.execute("UPDATE cloud_cache_objects SET idle_at=NULL WHERE object_key=?", (object_key,))
                references.add(object_key)
                covered += 1
            progress((index + 1) / len(videos), f"已检查 {index + 1} 项，云缓存已就绪 {covered} 个视频")
        if not covered:
            if missing:
                raise ValueError("视频暂时无法缓存，请检查原件、可用空间和分享范围后刷新缓存")
            raise ValueError("当前分享范围内没有可缓存的视频")
        result = {"uploaded": uploaded, "ready": covered, "missing": missing}
        if repair_version is not None:
            return result
        with self._lock, self.database.transaction() as connection:
            self._check_link_revision(connection, share_id, revision, quality)
            connection.executemany(
                "DELETE FROM cloud_cache_links WHERE share_id=? AND object_key=?",
                ((share_id, row["object_key"]) for row in connection.execute(
                    "SELECT object_key FROM cloud_cache_links WHERE share_id=?", (share_id,),
                ).fetchall() if row["object_key"] not in references),
            )
        return result

    def _anonymous_denied(self, key: str) -> bool:
        url = f"{self.origin}/{quote(self.settings.share_cache_bucket, safe='')}/{quote(key, safe='/')}"
        with httpx.stream("GET", url, headers={"Range": "bytes=0-0"}, timeout=8, trust_env=False) as response:
            return response.status_code in {401, 403}

    def setup_hint(self) -> str:
        if self.settings.share_cache_endpoint and not self.origin:
            return "对象存储地址无效，请配置 HTTPS 服务地址，路径和桶名需分开填写。"
        missing = [label for label, value in (
            ("服务地址", self.origin), ("存储桶", self.settings.share_cache_bucket),
            ("访问凭据", self.settings.share_cache_access_key and self.settings.share_cache_secret_key),
        ) if not value]
        return "请在部署配置中补充" + "、".join(missing) + "，然后重建应用容器。" if missing else ""

    @staticmethod
    def _probe_failure(error: Exception, stage: str) -> str:
        # Do not expose raw S3 errors, URLs, object names, request headers or credentials.
        from botocore.exceptions import ClientError, ConnectionError, ReadTimeoutError

        code = error.response.get("Error", {}).get("Code", "") if isinstance(error, ClientError) else ""
        if code == "NoSuchBucket":
            return "找不到存储桶，请检查桶名、区域和服务地址。"
        if code in {"InvalidAccessKeyId", "SignatureDoesNotMatch", "InvalidToken", "ExpiredToken"}:
            return "签名验证失败，请检查访问凭据和区域。"
        if code == "RequestTimeTooSkewed":
            return "NAS 时间偏差过大，请同步系统时间后重试。"
        if isinstance(error, (ConnectionError, ReadTimeoutError)):
            return "连接失败，请检查网络、服务地址和 HTTPS 证书。"
        return {
            "write": "无法写入对象存储，请检查存储桶、区域和写入权限。",
            "read": "无法读取测试对象，请检查读取权限和存储桶配置。",
            "privacy": "无法验证私有访问，请检查网络和禁止匿名读取的策略。",
        }[stage]

    def probe(self) -> dict:
        if not self._testing.acquire(blocking=False):
            raise ValueError("正在检查对象存储，请稍后重试")
        try:
            return self._probe_bucket(read=True)
        finally:
            self._testing.release()

    def _check_bucket(self) -> None:
        result = self._probe_bucket(read=False)
        if not result["ok"]:
            raise RuntimeError(result["message"])

    def _probe_bucket(self, *, read: bool) -> dict:
        key = OBJECT_PREFIX + "access-check-" + secrets.token_hex(24)
        target = {"Bucket": self.settings.share_cache_bucket, "Key": key}
        data = secrets.token_bytes(32) if read else b"0"
        try:
            written = self.client.put_object(**target, Body=data, CacheControl="private, no-store",
                                             **({"IfNoneMatch": "*"} if read else {}))
        except Exception as exc:
            # Never delete after a failed write. The object, if any, might predate this request.
            return {"ok": False, "stage": "write", "message": self._probe_failure(exc, "write")}
        stage = "read" if read else "privacy"
        error = ""
        try:
            if read:
                remote = self.client.get_object(**target)
                with closing(remote["Body"]) as stream:
                    if stream.read(len(data) + 1) != data:
                        error = "测试对象读回内容不一致，请检查存储服务和代理。"
            if not error:
                stage = "privacy"
                if not self._anonymous_denied(key):
                    error = "存储桶允许匿名读取或未明确拒绝访问，请改用私有存储桶。"
        except Exception as exc:
            error = self._probe_failure(exc, stage)
        finally:
            try:
                # A bare DELETE leaves a marker and the test data behind in versioned buckets.
                if isinstance(written, dict) and written.get("VersionId"):
                    target["VersionId"] = written["VersionId"]
                self.client.delete_object(**target)
            except Exception:
                if not error:
                    stage = "cleanup"
                error += "测试对象未确认清理，请检查删除权限、版本策略和 access-check- 临时对象。"
        return {"ok": not error, "stage": stage if error else "complete",
                "message": error or "已写入并读回测试数据，匿名访问被拒绝，测试对象已清理。"}

    @staticmethod
    def _check_link_revision(connection, share_id: int, revision: str, quality: str) -> None:
        row = connection.execute(
            """SELECT s.enabled, s.expires_at FROM share_links s JOIN share_options o ON o.share_id=s.id
               WHERE s.id=?
                 AND coalesce(json_extract(o.options_json,'$.cloud_revision'),'')=?
                 AND json_extract(o.options_json,'$.cloud_quality')=?""",
            (share_id, revision, quality),
        ).fetchone()
        if not share_is_active(row):
            raise ValueError("缓存配置已更新或分享已失效")

    def _upload(self, version_id: int, quality: str, path: Path,
                identity: str, size: int, fingerprint: str) -> str:
        proposed_key = OBJECT_PREFIX + secrets.token_hex(24) + ".mp4"
        with self.database.transaction() as connection:
            row = connection.execute(
                """INSERT INTO cloud_cache_objects(object_key, backend, version_id, quality, fingerprint, size, idle_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(backend, version_id, quality, fingerprint)
                   DO UPDATE SET size=CASE WHEN cloud_cache_objects.ready=1 THEN cloud_cache_objects.size ELSE excluded.size END,
                       idle_at=CASE WHEN cloud_cache_objects.ready=1 THEN cloud_cache_objects.idle_at ELSE excluded.idle_at END
                   WHERE cloud_cache_objects.ready>=0 RETURNING object_key""",
                (proposed_key, self.backend, version_id, quality, identity, size, datetime.now(timezone.utc).isoformat()),
            ).fetchone()
            if not row:
                raise RuntimeError("旧云缓存正在清理，请完成后再刷新")
            object_key = row["object_key"]
            if not self.valid_object_key(object_key):
                raise ValueError("视频缓存记录异常")
        try:
            with path.open("rb") as body:
                self.client.put_object(
                    Bucket=self.settings.share_cache_bucket, Key=object_key, Body=body,
                    ContentType="video/mp4", ContentDisposition="inline", CacheControl="private, no-store",
                )
            if not self._anonymous_denied(object_key):
                self.client.delete_object(Bucket=self.settings.share_cache_bucket, Key=object_key)
                raise RuntimeError("对象存储允许匿名读取")
            if self._fingerprint(path)[1] != fingerprint:
                raise ValueError("上传期间代理已更新")
        except Exception:
            raise RuntimeError("上传云缓存失败，请检查对象存储权限或稍后重试") from None
        self.database.execute("UPDATE cloud_cache_objects SET ready=1,size=? WHERE object_key=? AND ready>=0", (size, object_key))
        return object_key

    def retention_days(self) -> int:
        return int(self.database.get_setting("share_cache_idle_days", 0))

    @staticmethod
    def valid_object_key(key: str) -> bool:
        if not key.startswith(OBJECT_PREFIX) or not key.endswith(".mp4"):
            return False
        name = key[len(OBJECT_PREFIX):-4]
        return bool(name) and name.isascii() and all(c.isalnum() or c in "_-" for c in name)

    def remove_claimed(self, key: str) -> bool:
        """Delete only a reserved object, leaving failed attempts for maintenance."""
        if not self.configured or not self.valid_object_key(key) or not self.database.fetchone(
            """SELECT 1 FROM cloud_cache_objects o WHERE o.backend=? AND o.object_key=? AND o.ready=-1
               AND NOT EXISTS (SELECT 1 FROM cloud_cache_links l WHERE l.object_key=o.object_key)
               AND NOT EXISTS (SELECT 1 FROM share_video_cache v WHERE v.backend=o.backend AND v.object_key=o.object_key)""",
            (self.backend, key),
        ):
            return False
        try:
            self.client.delete_object(Bucket=self.settings.share_cache_bucket, Key=key)
        except Exception:
            logger.warning("云缓存清理失败，将在维护任务中重试")
            return False
        self.database.execute("DELETE FROM cloud_cache_objects WHERE backend=? AND object_key=? AND ready=-1",
                              (self.backend, key))
        return True

    def summary(self) -> dict:
        counts = self.database.fetchone(
            """SELECT count(*) AS objects, coalesce(sum(size),0) AS bytes,
                      coalesce(sum(idle_at IS NOT NULL),0) AS idle
               FROM cloud_cache_objects WHERE backend=? AND ready=1""", (self.backend,),
        )
        return counts | {
            "configured": self.configured, "idle_days": self.retention_days(), "limits": cache_limits(self.database),
            "setup_hint": self.setup_hint(),
        }

    def purge(self, share_id: int | None = None) -> int:
        if not self.configured:
            return 0
        with self._lock:
            with self.database.transaction() as connection:
                connection.execute(
                    """DELETE FROM cloud_cache_links WHERE object_key IN
                         (SELECT object_key FROM cloud_cache_objects WHERE backend=?)
                       AND (julianday(expires_at)<=julianday('now') OR NOT EXISTS(
                         SELECT 1 FROM share_links s JOIN share_options so ON so.share_id=s.id
                         JOIN cloud_cache_objects o ON o.object_key=cloud_cache_links.object_key
                         WHERE s.id=cloud_cache_links.share_id AND s.enabled=1
                           AND (s.expires_at IS NULL OR s.expires_at='' OR julianday(s.expires_at)>julianday('now'))
                           AND json_extract(so.options_json,'$.cloud_quality')=o.quality))""",
                    (self.backend,),
                )
                connection.execute(
                    """UPDATE cloud_cache_objects SET idle_at=?
                       WHERE backend=? AND idle_at IS NULL AND NOT EXISTS(
                         SELECT 1 FROM cloud_cache_links l WHERE l.object_key=cloud_cache_objects.object_key)""",
                    (datetime.now(timezone.utc).isoformat(), self.backend),
                )
            days = self.retention_days()
            cutoff = (datetime.now(timezone.utc) - timedelta(days=max(0, days))).isoformat()
            rows = self.database.fetchall(
                """SELECT object_key FROM cloud_cache_objects o WHERE backend=?
                   AND (ready=-1 OR (ready=0 AND julianday(idle_at)<=julianday('now','-1 hour'))
                        OR (ready=1 AND ? >= 0 AND julianday(idle_at)<=julianday(?)))
                   AND NOT EXISTS(SELECT 1 FROM cloud_cache_links l WHERE l.object_key=o.object_key) LIMIT 100""",
                (self.backend, days, cutoff),
            )
            removed = 0
            for row in rows:
                key = row["object_key"]
                if not self.valid_object_key(key):
                    continue
                with self.database.transaction() as connection:
                    claimed = connection.execute(
                        """UPDATE cloud_cache_objects SET ready=-1 WHERE backend=? AND object_key=?
                           AND NOT EXISTS (SELECT 1 FROM cloud_cache_links WHERE object_key=?)
                           AND NOT EXISTS (SELECT 1 FROM share_video_cache v WHERE v.backend=cloud_cache_objects.backend
                                           AND v.object_key=cloud_cache_objects.object_key)
                           AND (ready=-1 OR (ready=0 AND julianday(idle_at)<=julianday('now','-1 hour'))
                                OR (ready=1 AND ? >= 0 AND julianday(idle_at)<=julianday(?)))""",
                        (self.backend, key, key, days, cutoff),
                    ).rowcount
                if not claimed:
                    continue
                if not self.remove_claimed(key):
                    break
                removed += 1
            return removed + self._purge_legacy(share_id)

    def _purge_legacy(self, share_id: int | None = None) -> int:
        if not self.configured:
            return 0
        predicate = "" if share_id is None else "AND v.share_id = ?"
        rows = self.database.fetchall(
            f"""SELECT v.object_key FROM share_video_cache v LEFT JOIN share_links s ON s.id = v.share_id
                WHERE v.backend = ? AND (julianday(v.expires_at) <= julianday('now')
                    OR (v.ready = 1 AND (s.id IS NULL OR s.enabled = 0)))
                {predicate} LIMIT 100""",
            (self.backend,) if share_id is None else (self.backend, share_id),
        )
        removed = 0
        for row in rows:
            key = row["object_key"]
            if self.database.fetchone("SELECT 1 FROM cloud_cache_objects WHERE backend=? AND object_key=?",
                                      (self.backend, key)):
                # The managed object now owns the bytes and may have other live shares.
                self.database.execute("DELETE FROM share_video_cache WHERE backend=? AND object_key=?", (self.backend, key))
                continue
            if not self.valid_object_key(key):
                continue
            try:
                self.client.delete_object(Bucket=self.settings.share_cache_bucket, Key=key)
            except Exception:
                logger.warning("云缓存清理失败，将在维护任务中重试")
                break
            self.database.execute("DELETE FROM share_video_cache WHERE object_key = ?", (key,))
            removed += 1
        return removed
