"""Bounded audio peak envelopes. Authorize media tickets outside the cache."""
from functools import lru_cache
import math
from pathlib import Path
import subprocess
import threading

from fastapi import HTTPException

_SLOTS = threading.BoundedSemaphore(2)
_INPUT = ["-v", "error", "-protocol_whitelist", "file,pipe", "-format_whitelist",
          "wav,mp3,flac,ogg,mov,mp4,m4a,3gp,3g2,mj2,aac,ac3,aiff,amr,asf,ape,matroska,webm,wv,tta,dsf,dts,caf"]


def _revision(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=128)
def _decode(path: Path, revision: tuple):
    duration = float(subprocess.check_output([
        "ffprobe", *_INPUT, "-show_entries", "format=duration", "-of", "csv=p=0", str(path)
    ], timeout=8, stderr=subprocess.DEVNULL))
    if not math.isfinite(duration) or not 0 < duration <= 14400:
        raise ValueError("unsupported duration")
    # Use fixed-sized PCM windows. Only peak levels cross the process boundary.
    width = max(1, math.ceil(duration * 8000 / 960))
    graph = (f"aresample=8000,asetnsamples=n={width},"
             "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level,"
             "ametadata=print:key=lavfi.astats.Overall.Peak_level:file=-")
    data = subprocess.check_output([
        "ffmpeg", "-nostdin", *_INPUT, "-threads", "1", "-i", str(path), "-map", "0:a:0",
        "-filter_threads", "1", "-af", graph, "-frames:a", "1024", "-f", "null", "-"
    ], timeout=50, stderr=subprocess.DEVNULL)
    levels = []
    for line in data.splitlines():
        if line.startswith(b"lavfi.astats.Overall.Peak_level="):
            peak = float(line.split(b"=")[1])
            levels.append(round(255 * 10 ** (min(0, peak) / 40)) if math.isfinite(peak) else 0)
    if not levels or len(levels) >= 1024 or _revision(path) != revision:
        raise ValueError("incomplete or changed audio")
    return levels


def peaks(path: Path):
    if not _SLOTS.acquire(blocking=False):
        raise HTTPException(429, "波形正在生成，请稍后重试")
    try:
        if not path.is_file() or path.is_symlink():
            raise HTTPException(404, "音频已离线")
        return _decode(path, _revision(path))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(415, "此音频暂不支持波形，仍可使用播放器") from exc
    finally:
        _SLOTS.release()
