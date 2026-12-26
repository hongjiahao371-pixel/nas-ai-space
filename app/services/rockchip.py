"""Opt-in host MPP runtime. Only an H.264 encode child uses the supplied loader."""
from __future__ import annotations

import json
import logging
import os
import platform
import subprocess
import tempfile
import threading
import time
from pathlib import Path

RUNTIME = Path("/opt/rkmpp")
DEVICES = (Path("/dev/mpp_service"), Path("/dev/dma_heap/system"), Path("/dev/dma_heap/cma"))
logger = logging.getLogger("uvicorn.error")
_lock = threading.Lock()
_next_probe = 0.0
_ready = False


def _unavailable() -> str:
    if os.getenv("NAS_AI_RKMPP", "auto").strip().lower() not in {"auto", "on", "1", "true"}:
        return "disabled"
    if platform.system() != "Linux" or platform.machine().lower() not in {"aarch64", "arm64"}:
        return "not_linux_arm64"
    if not RUNTIME.is_dir():
        return "runtime_not_mounted"
    for name in ("ffmpeg", "ld.so"):
        path = RUNTIME / name
        if not path.is_file() or not os.access(path, os.X_OK):
            return f"missing_or_not_executable:{name}"
    if not (RUNTIME / "lib").is_dir():
        return "missing_libraries"
    for dev in DEVICES:
        if not dev.is_char_device() or not os.access(dev, os.R_OK | os.W_OK):
            return f"missing_or_denied:{dev}"
    return ""


def _encode(inputs: list[str], outputs: list[str], rate: str, target: Path, timeout: int) -> None:
    command = [
        str(RUNTIME / "ld.so"), "--library-path", str(RUNTIME / "lib"), str(RUNTIME / "ffmpeg"),
        "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *inputs,
        "-c:v", "h264_rkmpp", "-b:v", rate, "-rc_mode", "CBR", "-g", "50",
        "-pix_fmt", "nv12", *outputs, str(target),
    ]
    # The vendor driver can emit messages even for successful encodes. Never
    # forward its unfiltered stderr (which may include customer filenames).
    subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=timeout, check=True)


def _verify(path: Path, *, probe: bool = False) -> None:
    # A successful process with an empty or audio-only MP4 is not a successful encode.
    result = subprocess.run([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
        "-show_entries", "frame=width,height:stream=codec_name,pix_fmt,width,height,nb_frames",
        "-of", "json", str(path),
    ], timeout=10, check=True, capture_output=True)
    info = json.loads(result.stdout)
    streams = info["streams"]
    if result.stderr or len(streams) != 1 or not info.get("frames"):
        raise ValueError("missing_video")
    video = streams[0]
    if (video["codec_name"] != "h264" or video["pix_fmt"] not in {"yuv420p", "yuvj420p"}
            or int(video["nb_frames"]) < 1):
        raise ValueError("invalid_video")
    if probe:
        if (video["width"], video["height"], int(video["nb_frames"])) != (320, 240, 3):
            raise ValueError("invalid_probe")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
                        "-map", "0:v:0", "-f", "null", "-"], check=True, capture_output=True, timeout=10)


_FAILURES = (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError)


def _reason(error: Exception) -> str:
    if isinstance(error, subprocess.CalledProcessError):
        return f"{Path(error.cmd[0]).name}_exit_{error.returncode}"
    return type(error).__name__


def health() -> dict:
    """Actual 3-frame H.264 encode, stream inspection and software decode, uncached."""
    start = time.monotonic()
    try:
        reason = _unavailable()
        if not reason:
            with tempfile.TemporaryDirectory(prefix="mpp-probe-") as folder:
                path = Path(folder) / "sample.mp4"
                _encode(["-f", "lavfi", "-i", "color=c=red:s=320x240:r=25", "-frames:v", "3"],
                        ["-an", "-movflags", "+faststart"], "620k", path, 12)
                _verify(path, probe=True)
    except _FAILURES as exc:
        reason = _reason(exc)
    return {"ok": not reason, "encoder": "h264_rkmpp" if not reason else "libx264",
            "reason": reason, "ms": round((time.monotonic() - start) * 1000)}


def available() -> bool:
    global _ready, _next_probe
    with _lock:
        if time.monotonic() >= _next_probe:
            result = health()
            _ready = result["ok"]
            _next_probe = time.monotonic() + (300 if _ready else 60)
            if _ready or result["reason"] not in {"not_linux_arm64", "disabled", "runtime_not_mounted"}:
                logger.log(logging.INFO if _ready else logging.WARNING,
                           "proxy_encode probe=%s encoder=%s reason=%s ms=%d",
                           "ok" if _ready else "fallback", result["encoder"], result["reason"] or "-", result["ms"])
        return _ready


def try_encode(inputs: list[str], outputs: list[str], target: Path, profile: str, rate: str) -> bool:
    if not available():
        return False
    start = time.monotonic()
    try:
        # A failed hardware attempt must never be mistaken for a cached rendition
        # or prevent the unchanged CPU command from creating its own output.
        with tempfile.TemporaryDirectory(prefix=".rkmpp-", dir=target.parent) as folder:
            staged = Path(folder) / "output.mp4"
            _encode(inputs, outputs, rate, staged, 7200)
            _verify(staged)
            staged.replace(target)
    except InterruptedError:
        raise
    except _FAILURES as exc:
        logger.warning("proxy_encode profile=%s encoder=h264_rkmpp status=fallback reason=%s ms=%d",
                       profile, _reason(exc), round((time.monotonic() - start) * 1000))
        return False
    logger.info("proxy_encode profile=%s encoder=h264_rkmpp status=ok bitrate=%s ms=%d",
                profile, rate, round((time.monotonic() - start) * 1000))
    return True


if __name__ == "__main__":
    report = health()
    print(json.dumps(report))
    raise SystemExit(0 if report["ok"] else 1)
