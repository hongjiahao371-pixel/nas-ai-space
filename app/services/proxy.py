from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable

from app.config import Settings
from app.database import Database
from app.services import rockchip
from app.services.braw import braw_proxy
from app.services.scanner import indexed_source_path
from app.services.hardware import detect_hardware, ffmpeg_input_args
from app.services.look_files import LUT_EXTENSIONS, prepare_lut


LOW_BITRATE_PROFILES = {
    "480p": (854, 480, "620k", "1240k", "64k"),
    "720p": (1280, 720, "1250k", "2500k", "80k"),
}
# Full HD is on-demand for staff viewing high-resolution originals. Do not
# expand the set of qualities available on a customer's share.
PLAYBACK_PROFILES = {**LOW_BITRATE_PROFILES, "1080p": (1920, 1080, "3000k", "6000k", "128k")}


def needs_browser_proxy(source: Path) -> bool:
    if source.suffix.lower() not in {".mp4", ".m4v", ".webm"}:
        return True
    info = source.stat()
    return _incompatible_browser_video(str(source), info.st_size, info.st_mtime_ns)


def needs_browser_audio_proxy(source: Path) -> bool:
    # These containers/codecs play directly in the supported desktop browsers.
    # FFmpeg handles the remaining audio formats through the existing AAC proxy.
    if source.suffix.lower() not in {".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".wav"}:
        return True
    info = source.stat()
    return _incompatible_browser_video(str(source), info.st_size, info.st_mtime_ns, audio_only=True)


@lru_cache(maxsize=256)
def _incompatible_browser_video(path: str, size: int, mtime_ns: int, audio_only: bool = False) -> bool:
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,pix_fmt",
             "-of", "json", path], capture_output=True, timeout=15, check=True,
        )
        streams = json.loads(result.stdout).get("streams", [])
        audio_codecs = {"aac", "mp3", "opus", "vorbis"}
        if audio_only:
            audio_codecs.update({"flac", "pcm_s16le", "pcm_s24le"})
        return any(
            (stream.get("codec_type") == "video" and
             (stream.get("codec_name") not in {"h264", "vp8", "vp9"} or
              stream.get("pix_fmt") not in {"yuv420p", "yuvj420p"})) or
            (stream.get("codec_type") == "audio" and stream.get("codec_name") not in audio_codecs)
            for stream in streams
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def low_bitrate_path(source: Path, quality: str) -> Path:
    return source.with_name(f"{source.stem}-{quality}.mp4")


def usable_proxy(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _render_low_bitrate(source: Path, output: Path, quality: str, input_format: str = "", *, fit_portrait: bool = False) -> None:
    width, height, rate, buffer, audio_rate = PLAYBACK_PROFILES[quality]
    input_options = ["-protocol_whitelist", "file", "-f", input_format] if input_format else []
    max_w, max_h = str(width), str(height)
    if fit_portrait:
        max_w, max_h = f"if(gte(iw,ih),{width},{height})", f"if(gte(iw,ih),{height},{width})"
    scale = f"scale='min(iw,{max_w})':'min(ih,{max_h})':force_original_aspect_ratio=decrease:force_divisible_by=2"
    if fit_portrait:
        scale += ",setsar=1"
    inputs = [*input_options, "-i", str(source), "-map", "0:v:0?" if input_format else "0:v:0",
              "-map", "0:a:0?", "-vf", scale]
    _encode_h264(inputs, output, quality, rate, audio_rate, [
        "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "25",
        "-maxrate", rate, "-bufsize", buffer,
    ])


def generate_low_bitrate_variants(source: Path, cancelled: Callable[[], bool], *,
                                  qualities: Iterable[str] = LOW_BITRATE_PROFILES, fit_portrait: bool = False) -> None:
    for quality in qualities:
        if cancelled():
            raise InterruptedError
        with tempfile.TemporaryDirectory(prefix=".quality-", dir=source.parent) as work:
            destination = low_bitrate_path(source, quality)
            temporary = Path(work) / destination.name
            _render_low_bitrate(source, temporary, quality, fit_portrait=fit_portrait)
            if cancelled():
                raise InterruptedError
            temporary.replace(destination)


def comment_video_cache(settings: Settings, source: Path) -> Path:
    return settings.cache_dir / "comment-video" / hashlib.sha256(source.name.encode()).hexdigest()


def comment_video_revision(source: Path) -> str:
    info = source.stat()
    return f"{info.st_size}-{info.st_mtime_ns}"


COMMENT_VIDEO_FORMATS = {
    "video/quicktime": "mov", "video/mp4": "mov", "video/webm": "matroska", "video/x-matroska": "matroska",
}


@lru_cache(maxsize=128)
def comment_is_audio_only(source: Path, revision: str, mime: str) -> bool:
    # A browser may read only the audio track of a MOV with an unsupported picture codec.
    try:
        streams = subprocess.run([
            "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", COMMENT_VIDEO_FORMATS[mime],
            "-show_entries", "stream=codec_type:stream_disposition=attached_pic", "-of", "json", str(source),
        ], capture_output=True, timeout=12, check=True)
        tracks = json.loads(streams.stdout)["streams"]
        return (any(t.get("codec_type") == "audio" for t in tracks)
                and not any(t.get("codec_type") == "video" and not t.get("disposition", {}).get("attached_pic")
                            for t in tracks))
    except (KeyError, ValueError, OSError, subprocess.SubprocessError):
        return False


def generate_comment_video(settings: Settings, db: Database, comment_id: int, name: str,
                           revision: str, cancelled: Callable[[], bool]) -> None:
    if not name or Path(name).name != name or name in {".", ".."}:
        raise ValueError("不支持的视频附件")
    source = settings.data_dir / "comment-attachments" / name
    lookup = "SELECT mime FROM comment_attachments WHERE comment_id=? AND name=?"
    row = db.fetchone(lookup, (comment_id, name))
    input_format = COMMENT_VIDEO_FORMATS.get(row["mime"]) if row else None
    if not input_format or comment_video_revision(source) != revision:
        raise ValueError("视频附件已移除或更改")
    directory = comment_video_cache(settings, source)
    destination = directory / (revision + ".mp4")
    if destination.is_file():
        return
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".render-", dir=directory.parent) as work:
        staged = Path(work) / "preview.mp4"
        _render_low_bitrate(source, staged, "720p", input_format)
        if cancelled():
            raise InterruptedError
        # Serialize publication with the comment deletion that removes this cache.
        with db.transaction() as connection:
            if not connection.execute(lookup, (comment_id, name)).fetchone() or comment_video_revision(source) != revision:
                raise ValueError("视频附件已移除或更改")
            directory.mkdir(exist_ok=True)
            staged.replace(destination)


def _run(command: list[str], timeout: int = 7200) -> None:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode:
        detail = (result.stderr or result.stdout or "FFmpeg failed").strip()
        raise RuntimeError(detail[-2000:])


def _encode_h264(inputs: list[str], destination: Path, profile: str, rate: str, audio: str,
                 codec: list[str], *, allow_mpp: bool = True) -> None:
    pixel_format = "nv12" if codec[1] == "h264_qsv" else "yuv420p"
    output = ["-c:a", "aac", "-b:a", audio, "-movflags", "+faststart"]
    if allow_mpp and rockchip.try_encode(inputs, output, destination, profile, rate):
        return
    started = time.monotonic()
    try:
        _run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *inputs, *codec,
              "-pix_fmt", pixel_format, *output, str(destination)])
    except (RuntimeError, OSError, subprocess.SubprocessError):
        rockchip.logger.warning("proxy_encode profile=%s encoder=%s status=failed", profile, codec[1])
        raise
    rockchip.logger.info("proxy_encode profile=%s encoder=%s status=ok ms=%d",
                         profile, codec[1], round((time.monotonic() - started) * 1000))


def _encode_video(source: Path, destination: Path, hardware: bool) -> None:
    mpp = hardware and rockchip.available()
    backend = detect_hardware().plan.media_backend if hardware and not mpp else "cpu"
    inputs = ffmpeg_input_args() if hardware and not mpp else []
    if source.suffix.lower() in {".r3d", ".xocn", ".nev", ".crm"}:
        inputs.extend(["-xerror", "-err_detect", "explode"])
    inputs.extend(["-i", str(source), "-map", "0:v:0", "-map", "0:a?", "-vf", "scale='min(1920,iw)':-2"])
    if backend == "cuda":
        codec = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23"]
    elif backend == "qsv":
        # The free Intel media driver can expose VDEnc without ICQ. Try the
        # low-power bitrate mode before the classic QSV path on older GPUs.
        try:
            _encode_h264(inputs, destination, "main", "4400k", "128k", [
                "-c:v", "h264_qsv", "-low_power", "1", "-preset", "medium", "-b:v", "4400k",
            ], allow_mpp=False)
            return
        except RuntimeError:
            codec = ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", "24"]
    elif backend == "vaapi":
        codec = ["-c:v", "h264_vaapi", "-qp", "24"]
    else:
        codec = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]
    _encode_h264(inputs, destination, "main", "4400k", "128k", codec, allow_mpp=mpp)


def _decode_professional_source(settings: Settings, source: Path, staged: Path, cancelled: Callable[[], bool]) -> None:
    adapter = shutil.which(settings.pro_video_decoder) if settings.pro_video_decoder else None
    if not adapter:
        raise RuntimeError(f"当前解码器无法读取 {source.suffix.upper()} 视频。请配置兼容的专业视频解码器，或上传相机生成的播放代理。")
    destination = staged.with_name("decoded-source.mov")
    deadline = time.monotonic() + 7200
    with subprocess.Popen([adapter, str(source.resolve()), str(destination)],
                          cwd=Path(adapter).resolve().parent, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as process:
        try:
            while process.poll() is None:
                if cancelled():
                    raise InterruptedError
                if time.monotonic() >= deadline:
                    raise TimeoutError("专业视频解码超时")
                time.sleep(.1)
            if process.returncode or not destination.is_file() or destination.stat().st_size == 0:
                raise RuntimeError("授权解码器未生成可用画面")
        finally:
            if process.poll() is None:
                process.kill()
    _encode_video(destination, staged, hardware=False)


def _render_video_proxy(settings: Settings, source: Path, staged: Path, cancelled: Callable[[], bool]) -> None:
    if source.suffix.lower() == ".braw":
        braw_proxy(settings.braw_decoder, source, staged, cancelled)
        return
    if source.suffix.lower() == ".xocn":
        _decode_professional_source(settings, source, staged, cancelled)
        return
    try:
        _encode_video(source, staged, hardware=True)
    except (RuntimeError, subprocess.SubprocessError):
        try:
            _encode_video(source, staged, hardware=False)
        except (RuntimeError, subprocess.SubprocessError) as exc:
            if source.suffix.lower() not in {".r3d", ".mxf", ".nev", ".crm"}:
                raise
            if source.suffix.lower() == ".r3d" and _complete_r3d_proxy(source, staged, str(exc)):
                return
            staged.unlink(missing_ok=True)
            _decode_professional_source(settings, source, staged, cancelled)


def _complete_r3d_proxy(source: Path, staged: Path, error: str) -> bool:
    # Some early R3D cameras produce a demuxer error at EOF even after all the declared frames were written.
    if not staged.is_file() or "Error during demuxing: Operation not permitted" not in error:
        return False
    if any("[in#0/r3d " not in line or not any(message in line for message in (
        "Error during demuxing: Operation not permitted", "Task finished with error code: -1",
        "Terminating thread with return code -1",
    )) for line in error.splitlines()):
        return False
    try:
        def probe(path: Path) -> list[dict[str, Any]]:
            result = subprocess.check_output([
                "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,avg_frame_rate,duration,nb_frames",
                "-of", "json", str(path),
            ], stderr=subprocess.DEVNULL, timeout=30)
            return json.loads(result).get("streams", [])

        original, copy = probe(source), probe(staged)
        if len(original) != 1 or len(copy) != 1 or original[0]["codec_type"] != "video" or copy[0]["codec_name"] != "h264":
            return False
        expected = Fraction(original[0]["duration"]) * Fraction(original[0]["avg_frame_rate"])
        count = int(copy[0]["nb_frames"])
        return count > 1 and abs(expected - count) < Fraction(1, 20)
    except (ValueError, KeyError, ZeroDivisionError, OSError, subprocess.SubprocessError):
        return False


def _encode_look_video(source: Path, lut: Path, destination: Path, hardware: bool, lut_filter: str) -> None:
    mpp = hardware and rockchip.available()
    backend = detect_hardware().plan.media_backend if hardware and not mpp else "cpu"
    inputs = [
        "-i", str(source), "-t", "30", "-map", "0:v:0", "-map", "0:a?",
        "-vf", f"{lut_filter}=file={lut},scale='min(1280,iw)':-2",
    ]
    if backend == "cuda":
        codec = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "22"]
    else:
        codec = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"]
    _encode_h264(inputs, destination, "look", "3000k", "128k", codec, allow_mpp=mpp)


def _render_audio_proxy(source: Path, staged: Path) -> None:
    _run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
        "-map", "0:a:0", "-vn", "-ac", "2", "-ar", "48000", "-c:a", "aac",
        "-b:a", "160k", "-movflags", "+faststart", str(staged),
    ])


def library_proxy_path(settings: Settings, file: dict, source_revision: str) -> Path:
    digest = hashlib.sha256(source_revision.encode()).hexdigest()
    suffix = ".mp4" if file["kind"] == "video" else ".m4a"
    return settings.cache_dir / "library-media" / str(int(file["id"])) / (digest + suffix)


def generate_library_proxy(
    settings: Settings, file: dict | None, revision: str, cancelled: Callable[[], bool],
    *, quality: str | None = None,
) -> Path:
    if not file or file["kind"] not in {"video", "audio"}:
        raise ValueError("可预览的音视频文件不存在")
    if quality is not None and (file["kind"] != "video" or quality not in PLAYBACK_PROFILES):
        raise ValueError("不支持的代理画质")
    if revision != f"{file['size']}:{file['mtime_ns']}":
        raise ValueError("原文件已更新，请重新打开预览")
    base = library_proxy_path(settings, file, revision)
    target = low_bitrate_path(base, quality) if quality else base
    base.parent.mkdir(parents=True, exist_ok=True)
    # Multiple project versions can reference the same library file. Only take
    # this lock after a version lock, never wait for another queued worker.
    with (base.parent / ".render.lock").open("a+b") as lock:
        while not cancelled():
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(.1)
        else:
            raise InterruptedError
        source = indexed_source_path(settings, file)
        if usable_proxy(target):
            return target
        with tempfile.TemporaryDirectory(prefix=".render-", dir=base.parent) as work:
            def publish(path: Path) -> None:
                staged = Path(work) / path.name
                if cancelled():
                    raise InterruptedError
                indexed_source_path(settings, file)
                if not usable_proxy(staged):
                    raise RuntimeError("生成的代理文件为空")
                staged.replace(path)

            # A directly playable source only needs the requested rendition.
            if not usable_proxy(base) and (not quality or needs_browser_proxy(source)):
                if file["kind"] == "video":
                    _render_video_proxy(settings, source, Path(work) / base.name, cancelled)
                else:
                    _render_audio_proxy(source, Path(work) / base.name)
                publish(base)
            if quality:
                _render_low_bitrate(base if usable_proxy(base) else source, Path(work) / target.name, quality,
                                    fit_portrait=True)
                publish(target)
        return target


def _reuse_project_video(settings, version, proxy, progress, cancelled):
    file = {"id": version["file_id"], "path": version["path"], "kind": "video",
            "size": version["source_size"], "mtime_ns": version["mtime_ns"]}
    revision = f"{file['size']}:{file['mtime_ns']}"
    for quality in (None, *LOW_BITRATE_PROFILES):
        if quality:
            progress(.45, f"正在准备 {quality} 省流版本")
        cached = generate_library_proxy(settings, file, revision, cancelled, quality=quality)
        destination = low_bitrate_path(proxy, quality) if quality else proxy
        # Both are immutable cache entries, replaced atomically on refresh.
        try:
            os.link(cached, destination)
        except OSError:
            shutil.copyfile(cached, destination)


# A scan can invalidate a version while FFmpeg is running. Only the worker
# for the currently indexed source may publish files or change its status.
_CURRENT_VERSION = """ WHERE id = ? AND file_id = (
    SELECT id FROM files WHERE id = ? AND size = ? AND mtime_ns = ?
)"""


def _render_project_proxy(settings, version, source, work, progress, cancelled):
    proxy = work / ("proxy.mp4" if version["kind"] == "video" else "proxy.m4a")
    poster = work / "poster.jpg"
    filmstrip = work / "filmstrip.jpg"
    waveform = work / "waveform.png"
    if version["kind"] == "video":
        if version.get("reuse_source"):
            _reuse_project_video(settings, version, proxy, progress, cancelled)
        else:
            _render_video_proxy(settings, source, proxy, cancelled)
            progress(0.45, "正在生成 480p 和 720p 省流版本")
            generate_low_bitrate_variants(proxy, cancelled)
        source = proxy
        progress(0.7, "正在生成封面与胶片条")
        _run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(source), "-frames:v", "1",
            "-vf", "scale='min(1280,iw)':-2", "-q:v", "3", str(poster),
        ])
        try:
            duration = max(0.2, float(version.get("duration") or 0))
            filmstrip_rate = f"{5 / duration:.6f}" if version.get("duration") else "0.1"
            _run([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source), "-frames:v", "1",
                "-vf", (
                    f"fps={filmstrip_rate},scale=200:-2,"
                    "tile=5x1:padding=2:margin=2"
                ),
                "-q:v", "4", str(filmstrip),
            ])
        except Exception:
            filmstrip.unlink(missing_ok=True)
    else:
        # Some lossless formats report a channel count without a named
        # layout, which AAC rejects. A stereo listening copy is portable;
        # the original file and its channel layout remain untouched.
        _render_audio_proxy(source, proxy)
    if cancelled():
        raise InterruptedError
    progress(0.88, "正在生成音频波形")
    try:
        _run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(source), "-filter_complex",
            "aformat=channel_layouts=mono,showwavespic=s=1200x160:colors=7c8cff",
            "-frames:v", "1", str(waveform),
        ])
    except Exception:
        waveform.unlink(missing_ok=True)
    return proxy, poster, filmstrip, waveform


def generate_proxy(
    database: Database,
    settings: Settings,
    version_id: int,
    progress: Callable[[float, str], None],
    cancelled: Callable[[], bool],
    source_revision: str | None = None,
    *,
    ensure_quality: str | None = None,
) -> dict[str, Any]:
    """Coordinate review, guest preview and cloud workers without waiting on another queued task."""
    if ensure_quality is not None and ensure_quality not in LOW_BITRATE_PROFILES:
        raise ValueError("不支持的代理画质")
    row = database.fetchone("SELECT asset_id FROM asset_versions WHERE id=?", (version_id,))
    if not row:
        raise FileNotFoundError("素材版本不存在")
    target = settings.cache_dir / "proxies" / str(row["asset_id"]) / str(version_id)
    target.mkdir(parents=True, exist_ok=True)
    with (target / ".generate.lock").open("a+b") as lock:
        while not cancelled():
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(.1)
        else:
            raise InterruptedError
        return _generate_proxy_locked(database, settings, version_id, progress, cancelled, source_revision,
                                      target, ensure_quality)


def _generate_proxy_locked(
    database: Database, settings: Settings, version_id: int, progress: Callable[[float, str], None],
    cancelled: Callable[[], bool], source_revision: str | None, target: Path, ensure_quality: str | None,
) -> dict[str, Any]:
    version = database.fetchone(
        """SELECT av.*, f.path, f.size AS source_size, f.mtime_ns FROM asset_versions av
           LEFT JOIN files f ON f.id = av.file_id WHERE av.id = ?""",
        (version_id,),
    )
    if not version or not version.get("path"):
        raise FileNotFoundError("素材版本的原文件不存在")
    file = {"path": version["path"], "size": version["source_size"], "mtime_ns": version["mtime_ns"]}
    source = indexed_source_path(settings, file)
    revision = f"{file['size']}:{file['mtime_ns']}"
    if source_revision is not None and source_revision != revision:
        raise ValueError("原文件已更新，请重新打开预览")
    if version["kind"] not in {"video", "audio"}:
        raise ValueError("只有视频和音频需要生成代理媒体")
    if not shutil.which("ffmpeg"):
        raise RuntimeError("FFmpeg 不可用")

    scope = (version_id, version["file_id"], file["size"], file["mtime_ns"])
    # Explicit requests still regenerate. An automatic request can reuse another
    # worker's finished proxy, or repair one missing rendition without replacing it.
    cached = Path(version["proxy_path"] or "")
    paired = cached.name.startswith("camera-") and database.fetchone(
        "SELECT 1 FROM camera_review_pairs WHERE version_id=? AND proxy_path=?", (version_id,str(cached)))
    if (source_revision is not None or paired) and usable_proxy(cached) and cached.resolve().parent == target.resolve():
        if paired:
            database.execute("UPDATE asset_versions SET proxy_status='ready', proxy_error=''" + _CURRENT_VERSION, scope)
        if ensure_quality and not usable_proxy(low_bitrate_path(cached, ensure_quality)):
            progress(.45, f"正在补齐 {ensure_quality} 视频代理")
            generate_low_bitrate_variants(cached, cancelled, qualities=(ensure_quality,))
        indexed_source_path(settings, file)
        return {"version_id": version_id, **{key: version[key] for key in (
            "proxy_path", "poster_path", "filmstrip_path", "waveform_path",
        )}}
    database.execute(
        "UPDATE asset_versions SET proxy_status = 'processing', proxy_error = ''" + _CURRENT_VERSION,
        scope,
    )
    try:
        progress(0.05, "正在准备代理媒体")
        with tempfile.TemporaryDirectory(prefix=".proxy-", dir=target) as work:
            staged = Path(work)
            version["reuse_source"] = source_revision is not None
            outputs = _render_project_proxy(settings, version, source, staged, progress, cancelled)
            keys = ("proxy_path", "poster_path", "filmstrip_path", "waveform_path")
            paths = {key: str(target / path.name) if path.is_file() else "" for key, path in zip(keys, outputs)}
            if cancelled():
                raise InterruptedError
            with database.transaction() as connection:
                indexed_source_path(settings, file)
                updated = connection.execute(
                    """UPDATE asset_versions SET proxy_status = 'ready', proxy_path = ?, poster_path = ?,
                       filmstrip_path = ?, waveform_path = ?, proxy_error = ''""" + _CURRENT_VERSION,
                    (*paths.values(), *scope),
                )
                if not updated.rowcount:
                    raise ValueError("原文件已更新，请重新打开预览")
                for path in staged.iterdir():
                    path.replace(target / path.name)
        progress(1, "代理媒体已就绪")
        return {"version_id": version_id, **paths}
    except InterruptedError:
        database.execute(
            "UPDATE asset_versions SET proxy_status = 'not_requested', proxy_error = ''" + _CURRENT_VERSION,
            scope,
        )
        raise
    except Exception as exc:
        database.execute(
            "UPDATE asset_versions SET proxy_status = 'error', proxy_error = ?" + _CURRENT_VERSION,
            (f"{type(exc).__name__}: {exc}"[:2000], *scope),
        )
        raise


def look_revision(file: dict[str, Any]) -> str:
    return f"{file['id']}:{file['size']}:{file['mtime_ns']}"


def generate_look_preview(
    database: Database,
    settings: Settings,
    version_id: int,
    lut_file_id: int,
    progress: Callable[[float, str], None],
    cancelled: Callable[[], bool],
    source_revision: str | None = None,
    lut_revision: str | None = None,
) -> dict[str, Any]:
    version = database.fetchone(
        """SELECT av.*, f.path, f.size AS source_size, f.mtime_ns FROM asset_versions av
           LEFT JOIN files f ON f.id = av.file_id WHERE av.id = ?""",
        (version_id,),
    )
    if not version or not version.get("path"):
        raise FileNotFoundError("素材版本的原文件不存在")
    file = {"id": version["file_id"], "path": version["path"], "size": version["source_size"], "mtime_ns": version["mtime_ns"]}
    if source_revision is not None and source_revision != look_revision(file):
        raise ValueError("原文件已更新，请重新打开预览")
    scope = (version_id, version["file_id"], file["size"], file["mtime_ns"])
    try:
        lut_file = database.get_file(lut_file_id)
        if not lut_file or not lut_file.get("path") or lut_file["status"] == "missing":
            raise FileNotFoundError("LUT 文件不存在")
        if lut_revision is not None and lut_revision != look_revision(lut_file):
            raise ValueError("LUT 文件已更新，请重新选择")
        source = indexed_source_path(settings, file)
        lut_source = indexed_source_path(settings, lut_file)
        if lut_source.suffix.lower() not in LUT_EXTENSIONS:
            raise ValueError("请选择 .cube、.3dl、.look 或 .lut 格式")
        if version["kind"] not in {"image", "video"}:
            raise ValueError("LUT 预览仅支持图片和视频")
        if not shutil.which("ffmpeg"):
            raise RuntimeError("FFmpeg 不可用")

        # Only publish the new name together with the new bytes. The active task
        # reports processing; cancellation needs no mutation of the prior result.
        target = settings.cache_dir / "proxies" / str(version["asset_id"]) / str(version_id) / "looks"
        target.mkdir(parents=True, exist_ok=True)
        preview = target / ("preview.mp4" if version["kind"] == "video" else "preview.jpg")
        with tempfile.TemporaryDirectory(prefix=".look-", dir=target) as work:
            staged = Path(work) / preview.name
            lut, lut_filter = prepare_lut(lut_source, staged.parent)
            progress(0.08, f"正在应用 {lut_file['name']}")
            if version["kind"] == "video":
                try:
                    _encode_look_video(source, lut, staged, hardware=True, lut_filter=lut_filter)
                except InterruptedError:
                    raise
                except Exception:
                    staged.unlink(missing_ok=True)
                    _encode_look_video(source, lut, staged, hardware=False, lut_filter=lut_filter)
            else:
                _run([
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(source),
                    "-vf", f"{lut_filter}=file={lut},scale='min(1600,iw)':-2",
                    "-frames:v", "1",
                    "-q:v", "2",
                    str(staged),
                ])
            if cancelled():
                raise InterruptedError
            with database.transaction() as connection:
                indexed_source_path(settings, file)
                indexed_source_path(settings, lut_file)
                updated = connection.execute(
                    """UPDATE asset_versions SET look_status = 'ready', look_path = ?,
                       look_name = ?, look_error = ''""" + _CURRENT_VERSION,
                    (str(preview), str(lut_file["name"])[:240], *scope),
                )
                if not updated.rowcount:
                    raise ValueError("原文件已更新，请重新打开预览")
                staged.replace(preview)
        progress(1, "LUT 预览已就绪")
        return {"version_id": version_id, "look_path": str(preview), "look_name": lut_file["name"]}
    except InterruptedError:
        raise
    except Exception as exc:
        database.execute(
            """UPDATE asset_versions SET look_status = 'error', look_error = ?""" + _CURRENT_VERSION,
            (f"{type(exc).__name__}: {exc}"[:2000], *scope),
        )
        raise
