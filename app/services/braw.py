from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class RawVideo:
    width: int
    height: int
    fps: float
    pixel_format: str


def decoder_command(configured: str) -> str:
    command = configured or "braw-decode"
    executable = shutil.which(command)
    if not executable:
        raise RuntimeError("BRAW 需要安装 Blackmagic RAW SDK 解码器 braw-decode")
    return str(Path(executable).resolve())


def describe_braw(decoder: str, path: Path, scale: int) -> RawVideo:
    try:
        probe = subprocess.run(
            [decoder, "-c", "rgba", "-t", "2", "-s", str(scale), "-f", str(path.resolve())],
            cwd=Path(decoder).parent, capture_output=True, timeout=45, check=True, text=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Blackmagic RAW SDK 无法打开该原片，请检查运行库和素材") from exc
    match = re.fullmatch(
        r"\s*-f rawvideo -pixel_format (rgba|bgra) -s (\d+)x(\d+) -r ([\d.]+) -i pipe:0\s*",
        probe.stdout,
    )
    if not match:
        raise ValueError("无法读取 BRAW 原片的像素格式、尺寸和帧率")
    pixel_format, w, h, rate = match.groups()
    width, height, fps = int(w), int(h), float(rate)
    if not (2 <= width <= 16384 and 2 <= height <= 16384 and math.isfinite(fps) and 1 <= fps <= 240):
        raise ValueError("BRAW 原片的尺寸或帧率超出支持范围")
    return RawVideo(width, height, fps, pixel_format)


def _decode(
    decoder: str, source: Path, destination: Path, spec: RawVideo, scale: int,
    flags: list[str], *, frame: int | None = None, cancelled: Callable[[], bool] = lambda: False,
) -> None:
    args = [decoder, "-c", "rgba", "-t", "2", "-s", str(scale)]
    if frame is not None:
        args += ["-i", str(frame), "-o", str(frame + 1)]
    args += [str(source.resolve())]
    ffmpeg = [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pixel_format", spec.pixel_format, "-video_size", f"{spec.width}x{spec.height}",
        "-framerate", str(spec.fps), "-i", "pipe:0", *flags, str(destination),
    ]
    deadline = time.monotonic() + (90 if frame is not None else 7200)
    with tempfile.TemporaryFile() as error, subprocess.Popen(
        args, cwd=Path(decoder).parent, stdout=subprocess.PIPE, stderr=error,
    ) as raw:
        try:
            with subprocess.Popen(ffmpeg, stdin=raw.stdout, stderr=error) as output:
                assert raw.stdout is not None
                raw.stdout.close()
                try:
                    while output.poll() is None or raw.poll() is None:
                        if cancelled():
                            raise InterruptedError
                        if time.monotonic() >= deadline:
                            raise TimeoutError("BRAW 解码超时")
                        time.sleep(.05)
                    if raw.returncode or output.returncode or not destination.is_file() or not destination.stat().st_size:
                        raise RuntimeError("BRAW 原片解码或代理生成失败")
                finally:
                    if raw.poll() is None:
                        raw.kill()
                    if output.poll() is None:
                        output.kill()
        finally:
            if raw.poll() is None:
                raw.kill()


def braw_proxy(configured: str, source: Path, destination: Path, cancelled: Callable[[], bool]) -> None:
    decoder = decoder_command(configured)
    scale = 2
    spec = describe_braw(decoder, source, scale)
    # FFmpeg demuxes the original audio. Decoded BRAW video arrives separately from the SDK.
    _decode(decoder, source, destination, spec, scale, [
        "-protocol_whitelist", "file", "-f", "mov", "-discard:v", "all", "-i", str(source),
        "-map", "0:v:0", "-map", "1:a:0?", "-vf", "scale='min(1920,iw)':-2",
        "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "23",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
    ], cancelled=cancelled)


def braw_preview_frame(configured: str, source: Path, destination: Path, size: int, seconds: float = 0) -> None:
    decoder = decoder_command(configured)
    scale = 4
    spec = describe_braw(decoder, source, scale)
    _decode(decoder, source, destination, spec, scale, [
        "-frames:v", "1", "-vf", f"scale='min({size},iw)':-2", "-q:v", "3",
    ], frame=max(0, int(seconds * spec.fps)))
