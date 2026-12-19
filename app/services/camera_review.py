"""Explicit review-only movie for a camera version lacking a usable preview."""
import fcntl
import json
from fractions import Fraction
from pathlib import Path
import secrets
import shutil
import subprocess

from fastapi import HTTPException

from app.services.editing_proxy import probe, _run
from app.services.proxy import generate_low_bitrate_variants, low_bitrate_path, usable_proxy
from app.services.scanner import indexed_source_path


EXTENSIONS = {".r3d", ".xocn", ".mxf", ".nev", ".crm"}
MAX_BYTES = 512 * 1024 * 1024


def context(db, settings, version):
    file = db.get_file(version["file_id"]) if version.get("file_id") else None
    if not file or version["kind"] != "video" or Path(file["path"]).suffix.lower() not in EXTENSIONS:
        raise HTTPException(409, "请选择支持配对的相机原片")
    source = indexed_source_path(settings, file)
    if usable_proxy(Path(version.get("proxy_path") or "")):
        raise HTTPException(409, "此版本已有可用代理，不会覆盖")
    stat = source.stat()
    return (file["id"], file["size"], file["mtime_ns"], source, stat.st_dev, stat.st_ino)


def render(incoming, folder, rate, frames):
    # Decode only a local MOV-family container. Do not publish any untrusted input
    # streams, file references, chapters or original metadata to a visitor.
    read = ["-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0", "-use_absolute_path", "0"]
    data = json.loads(subprocess.check_output(["ffprobe","-v","error",*read,"-show_streams",
                      "-of","json",str(incoming)], timeout=20, stderr=subprocess.DEVNULL))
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
    known = version.get("frame_rate")
    if known and abs(known-float(rate)) > .005:
        raise ValueError("代理帧率与已识别的原片帧率不符")
    duration = version.get("duration")
    if duration and abs(float(duration)*float(rate)-frames) > 1:
        raise ValueError("代理时长与已识别的原片时长不符")
    target = incoming.parent.parent
    staged = incoming.parent / "rendered"
    staged.mkdir()
    proxy, poster = render(incoming,staged,rate,frames)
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
