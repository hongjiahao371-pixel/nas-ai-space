"""Short-lived, one-use admission for staff-only fragmented MP4 playback."""
import asyncio
import secrets
import time
from pathlib import Path

import anyio
from fastapi import HTTPException
from fastapi.responses import StreamingResponse

_PENDING = {}
_SLOTS = asyncio.Semaphore(2)


def offer(result, file, principal, version=None):
    if (result.get("preview_status") != "processing" or file["kind"] != "video"
            or principal.get("auth_type") not in {"session", "api_token", "local"}
            or Path(file["path"]).suffix.lower() not in {
                ".mov", ".avi", ".mxf", ".mkv", ".wmv", ".mp4", ".mpeg", ".mpg", ".ts",
                ".m2ts", ".mts", ".flv", ".m4v", ".webm", ".dnxhd", ".dnxhr", ".vob"}):
        return
    now = time.monotonic()
    while _PENDING and (len(_PENDING) >= 512 or next(iter(_PENDING.values()))[0] <= now):
        _PENDING.pop(next(iter(_PENDING)))
    token = secrets.token_urlsafe(32)
    _PENDING[token] = (now + 90, file["id"], file["size"], file["mtime_ns"], principal, version)
    result["stream_url"] = "/api/live-preview/" + token


def claim(token):
    entry = _PENDING.pop(token, None)
    if not entry or entry[0] <= time.monotonic():
        raise HTTPException(404, "即时预览已过期，请重新打开素材")
    return entry[1:]


async def stream(path):
    if _SLOTS.locked():
        raise HTTPException(429, "即时预览繁忙，请等待代理")
    args = [
        "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file",
        "-format_whitelist", "mov,avi,mxf,matroska,asf,mpeg,mpegts,flv,dnxhd",
        "-threads", "2", "-i", str(path), "-map", "0:V:0", "-map", "0:a:0?",
        "-map_metadata", "-1", "-map_chapters", "-1", "-vf",
        "scale='min(iw,960)':'min(ih,540)':force_original_aspect_ratio=decrease:force_divisible_by=2,format=yuv420p",
        "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast", "-tune", "zerolatency",
        "-crf", "26", "-force_key_frames", "expr:gte(t,n_forced*1)", "-c:a", "aac", "-ac", "2", "-b:a", "96k",
        "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-flush_packets", "1", "-f", "mp4", "pipe:1",
    ]

    async def fragments():
        async with _SLOTS:
            proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                       stderr=asyncio.subprocess.DEVNULL)
            try:
                while block := await asyncio.wait_for(proc.stdout.read(65536), timeout=30):
                    yield block
            except asyncio.TimeoutError:
                return
            finally:
                with anyio.CancelScope(shield=True):
                    if proc.returncode is None:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                    await proc.stdout.read()
                    await proc.wait()

    return StreamingResponse(fragments(), media_type="video/mp4", headers={
        "Cache-Control": "private, no-store", "Accept-Ranges": "none", "X-Accel-Buffering": "no"})
