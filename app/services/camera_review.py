"""Explicit review-only movie for a camera version lacking a usable preview."""
import fcntl
import hashlib
import json
from fractions import Fraction
from itertools import product
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
from typing import NamedTuple

from fastapi import HTTPException

from app.services.editing_proxy import probe, _run
from app.services.proxy import generate_low_bitrate_variants, low_bitrate_path, usable_proxy
from app.services.scanner import indexed_source_path
from app.services.workspaces import version_metadata


EXTENSIONS = {".r3d", ".xocn", ".mxf", ".nev", ".crm"}
MAX_BYTES = 512 * 1024 * 1024
MOVIE_SUFFIXES = tuple("".join(letters) for ext in (".mp4", ".mov")
                       for letters in product(*(sorted({ch, ch.upper()}) for ch in ext)))


class CameraSource(NamedTuple):
    id: int
    size: int
    mtime_ns: int
    path: Path
    device: int
    inode: int
    ctime_ns: int
    library_id: int
    indexed_path: str
    frames: int | None
    timecode: str | None


def context(db, settings, version):
    file = db.get_file(version["file_id"]) if version.get("file_id") else None
    if not file or version["kind"] != "video" or Path(file["path"]).suffix.lower() not in EXTENSIONS:
        raise HTTPException(409, "请选择支持配对的相机原片")
    source = indexed_source_path(settings, file)
    if usable_proxy(Path(version.get("proxy_path") or "")):
        raise HTTPException(409, "此版本已有可用代理，不会覆盖")
    stat = source.stat()
    metadata = version_metadata(file.get("metadata_json"))
    frames = metadata.get("video_frame_count")
    tags = metadata.get("tags")
    timecode = metadata.get("timecode") or (tags.get("timecode") if isinstance(tags, dict) else None)
    return CameraSource(file["id"], file["size"], file["mtime_ns"], source, stat.st_dev, stat.st_ino,
                        stat.st_ctime_ns, file["library_id"], file["path"],
                        frames if type(frames) is int and frames > 0 else None,
                        timecode if isinstance(timecode, str) and not metadata.get("timecode_conflict") else None)


def _identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _movie_paths(source: Path):
    """Exact names only. Never guess across takes, rolls or numbered RED segments."""
    red = source.suffix.lower() == ".r3d" and source.parent.suffix.lower() == ".rdc"
    segment = re.fullmatch(re.escape(source.parent.stem) + r"_([0-9]{3})", source.stem) if red else None
    for suffix in MOVIE_SUFFIXES:
        yield source.with_suffix(suffix), ("RED 分段 " + segment[1]) if segment else ""
        for ending in ("_Proxy", "_proxy", "_PROXY"):
            yield source.with_name(source.stem + ending + suffix), "同目录代理"
    # Sony XDROOT cards keep their S03 MP4 proxies beside the Clip folder.
    if (source.suffix.lower() in {".mxf", ".xocn"} and source.parent.name.lower() == "clip"
            and source.parent.parent.name.lower() == "xdroot"):
        for folder in ("Sub", "SUB", "sub"):
            for suffix in MOVIE_SUFFIXES:
                if suffix.lower() == ".mp4":
                    yield source.parent.parent / folder / (source.stem + "S03" + suffix), "XDROOT/" + folder


def indexed_movies(db, settings, version, library_id):
    """Inspect only indexed camera companions. No directory enumeration or decoding."""
    expected = context(db, settings, version)
    if library_id != expected.library_id:
        raise HTTPException(409, "原片资料来源已变化")
    paths = {str(path): label for path, label in _movie_paths(Path(expected.indexed_path))}
    marks = ",".join("?" for _ in paths)
    rows = db.fetchall(f"""SELECT id, path, size, mtime_ns FROM files
                           WHERE path IN ({marks}) AND library_id=? AND kind='video' AND status!='missing'
                           AND size BETWEEN 1 AND ? ORDER BY path""",
                       (*paths, library_id, min(MAX_BYTES, settings.max_upload_bytes)))
    for row in rows:
        try:
            path = indexed_source_path(settings, row)
            identity = _identity(path.stat())
        except (OSError, ValueError):
            continue
        if (row["path"] not in paths or identity[:2] == (expected.device, expected.inode)
                or identity[2:4] != (row["size"], row["mtime_ns"])):
            continue
        # Bind the operator's choice to both filesystem objects and this version.
        # This is a freshness check. Permissions are independently rechecked on submit and publish.
        key = hashlib.sha256(repr((version["id"], expected, row["id"], path, identity)).encode()).hexdigest()
        candidate = {"selection": key, "name": path.name, "size": row["size"]}
        if label := paths[row["path"]]:
            candidate["location"] = label
        if expected.frames:
            candidate["source_frames"] = expected.frames
        yield candidate, path, identity


def selected_movie(db, settings, version, library_id, selection):
    for metadata, path, identity in indexed_movies(db, settings, version, library_id):
        if metadata["selection"] == selection:
            return path, identity
    raise HTTPException(409, "原片或同名视频已变更，请重新选择")


def stage_movie(path, identity, incoming):
    """Copy a bounded snapshot to the private staging area used by uploaded movies."""
    if shutil.disk_usage(incoming.parent).free < identity[2] + 256 * 1024 * 1024:
        raise HTTPException(507, "缓存空间不足")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source, incoming.open("xb") as output:
        if _identity(os.fstat(source.fileno())) != identity:
            raise HTTPException(409, "同名视频已变化")
        left = identity[2]
        while left:
            chunk = source.read(min(left, 1024 * 1024))
            if not chunk:
                raise HTTPException(409, "同名视频不完整")
            output.write(chunk)
            left -= len(chunk)
        if _identity(os.fstat(source.fileno())) != identity:
            raise HTTPException(409, "同名视频已变化")


def render(incoming, folder, rate, frames, source_timecode=None):
    # Decode only a local MOV-family container. Do not publish any untrusted input
    # streams, file references, chapters or original metadata to a visitor.
    read = ["-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0", "-use_absolute_path", "0"]
    data = json.loads(subprocess.check_output(["ffprobe","-v","error",*read,"-show_streams","-show_entries","format_tags=timecode",
                      "-of","json",str(incoming)], timeout=20, stderr=subprocess.DEVNULL))
    if source_timecode:
        timecodes = {s.get("tags", {}).get("timecode") for s in [*data["streams"], data.get("format", {})]}
        timecodes.discard(None)
        if timecodes and timecodes != {source_timecode}:
            raise HTTPException(409, "审阅视频与原片起始时间码不一致，请核对镜头和剪辑点")
    video = [v for v in data["streams"] if v["codec_type"]=="video"]
    if (len(video)!=1 or video[0].get("disposition",{}).get("attached_pic")
            or not 0 < video[0]["width"]*video[0]["height"] <= 4096*2160
            or Fraction(video[0]["avg_frame_rate"]) != rate or Fraction(video[0]["r_frame_rate"]) != rate
            or int(video[0].get("nb_frames",0)) != frames):
        raise ValueError("代理需要单路恒定帧率画面，帧数和帧率须与原片读数一致，最大 4K")
    proxy = folder / ("camera-" + secrets.token_hex(12) + ".mp4")
    _run(["ffmpeg","-nostdin","-v","error","-xerror","-threads","2",*read,"-i",str(incoming),
          "-map","0:v:0","-map","0:a:0?","-map_metadata","-1","-map_chapters","-1",
          "-vf","scale='min(1920,iw)':'min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
          "-fps_mode","passthrough","-c:v","libx264","-pix_fmt","yuv420p","-threads","2",
          "-preset","veryfast","-crf","21","-c:a","aac","-ac","2","-movflags","+faststart",str(proxy)],
         lambda: False, storage=folder)
    checked = probe(proxy)
    if (checked["frames"] != frames or Fraction(checked["fps"]) != rate
            or abs(checked["duration"]*float(rate)-frames) >= .5):
        raise ValueError("逐帧核对未通过，请检查剪辑点及变速")
    generate_low_bitrate_variants(proxy, lambda: False)
    poster = proxy.with_suffix(".jpg")
    _run(["ffmpeg","-nostdin","-v","error","-i",str(proxy),"-frames:v","1",str(poster)], lambda: False)
    if not usable_proxy(poster):
        raise ValueError("无法解码首帧")
    return proxy, poster


def attach(db, settings, authorize, expected, incoming, fps, frames):
    rate = Fraction(fps)
    if not 0 < rate <= 240 or frames / rate > 14400:
        raise ValueError("仅支持 240 fps 以内、最长 4 小时的代理")
    version = authorize()
    if context(db,settings,version) != expected:
        raise ValueError("原片已变化，请重新选择")
    if expected.frames and frames != expected.frames:
        raise HTTPException(409, f"原片已识别为 {expected.frames} 帧，请核对审阅视频")
    known = version.get("frame_rate")
    if known and abs(known-float(rate)) > .005:
        raise ValueError("代理帧率与已识别的原片帧率不符")
    duration = version.get("duration")
    if duration and abs(float(duration)*float(rate)-frames) > 1:
        raise ValueError("代理时长与已识别的原片时长不符")
    target = incoming.parent.parent
    staged = incoming.parent / "rendered"
    staged.mkdir()
    proxy, poster = render(incoming, staged, rate, frames, expected.timecode)
    if shutil.disk_usage(target).free < 256*1024*1024:
        raise ValueError("缓存空间不足")
    with (target / ".generate.lock").open("a+b") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        current = authorize()
        if current["asset_id"] != version["asset_id"] or context(db, settings, current) != expected:
            raise ValueError("发布前原片或版本已变化")
        dest = str(target / proxy.name)
        published = []
        try:
            with db.transaction() as conn:
                updated = conn.execute("""UPDATE asset_versions SET proxy_path=?,poster_path=?,filmstrip_path='',
                    waveform_path='',proxy_error='',proxy_status='ready' WHERE id=? AND archived_at IS NULL
                    AND asset_id=? AND COALESCE(proxy_path,'')=? AND file_id IN
                    (SELECT id FROM files WHERE id=? AND size=? AND mtime_ns=?)""",
                    (dest,str(target / poster.name),version["id"],version["asset_id"],current["proxy_path"] or "",*expected[:3]))
                if not updated.rowcount:
                    raise ValueError("版本已更新，未设置代理")
                conn.execute("""INSERT OR REPLACE INTO camera_review_pairs(version_id,proxy_path,fps,frames)
                                VALUES (?,?,?,?)""",(version["id"],dest,float(rate),frames))
                for part in staged.iterdir():
                    path = target / part.name
                    if path.exists() or path.is_symlink():
                        raise ValueError("缓存路径冲突")
                    part.replace(path)
                    published.append(path)
        except BaseException:
            for path in published:
                path.unlink(missing_ok=True)
            raise
    return {"frames":frames,"fps":str(rate),"quality":["480p","720p"]}


def detach(db, settings, authorize, key):
    version = authorize()
    target = settings.cache_dir / "proxies" / str(version["asset_id"]) / str(version["id"])
    proxy = target / f"camera-{key}.mp4"
    if target.resolve() != settings.cache_dir.resolve() / target.relative_to(settings.cache_dir):
        raise HTTPException(409, "缓存路径已变化")
    if not target.is_dir():
        raise HTTPException(409, "配对已变化，请刷新")
    with (target / ".generate.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = authorize()
        if current.get("proxy_path") != str(proxy) or not current.get("paired_frames"):
            raise HTTPException(409, "配对已变化，请刷新")
        scope = (version["id"], str(proxy))
        with db.transaction() as conn:
            paired = conn.execute("DELETE FROM camera_review_pairs WHERE version_id=? AND proxy_path=?", scope)
            updated = conn.execute("""UPDATE asset_versions SET proxy_path='', poster_path='', proxy_error='',
                proxy_status='not_requested' WHERE id=? AND proxy_path=? AND archived_at IS NULL""", scope)
            if not paired.rowcount or not updated.rowcount:
                raise HTTPException(409, "配对已变化，请刷新")
        leftovers = 0
        for item in (proxy, proxy.with_suffix(".jpg"), low_bitrate_path(proxy, "480p"), low_bitrate_path(proxy, "720p")):
            try:
                item.unlink(missing_ok=True)
            except OSError:
                leftovers += 1
    return {"ok": True, "cache_cleanup_pending": leftovers}
