"""Render GoPro VC-5 sensor data through an uncompressed DNG in a private worker."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading

_MAX_SOURCE_BYTES = 128 * 1024**2
_MAX_DNG_BYTES = 192 * 1024**2
_MAX_PIXELS = 60_000_000
_DECODER_SLOT = threading.BoundedSemaphore(1)


def render_gpr(source: Path, destination: Path, size: int, *, metadata: dict | None = None) -> tuple[int, int]:
    """Write a JPEG atomically, returning the dimensions of the original photograph."""
    source = source.resolve()
    before = source.stat()
    if destination.resolve() == source or (destination.exists() and source.samefile(destination)):
        raise ValueError("GPR 预览不能覆盖原片")
    if before.st_size > _MAX_SOURCE_BYTES:
        raise ValueError("GPR 超过 128 MiB 预览限制")
    if not 1 <= size <= 4096:
        raise ValueError("GPR 预览尺寸无效")
    decoder = shutil.which("gpr_tools")
    if not decoder:
        raise ValueError("当前实例缺少 GoPro 解码工具 gpr_tools")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not _DECODER_SLOT.acquire(timeout=15):
        raise ValueError("GoPro 预览正在处理其他照片，请稍后重试")
    try:
        with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".gpr-") as folder:
            stage = Path(folder).resolve()
            env = {k: os.environ[k] for k in ("PATH", "LANG", "LD_LIBRARY_PATH") if k in os.environ}
            env.update(OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1", TMPDIR=str(stage))
            command = [sys.executable, "-I", str(Path(__file__).resolve()), decoder, str(source), str(size)]
            if metadata is not None:
                command.append("--metadata")
            with subprocess.Popen(command, cwd=stage, env=env, start_new_session=True,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as worker:
                try:
                    output, _ = worker.communicate(timeout=60)
                except subprocess.TimeoutExpired as exc:
                    os.killpg(worker.pid, signal.SIGKILL)
                    worker.communicate()
                    raise ValueError("GPR 预览超时") from exc
            if worker.returncode:
                raise ValueError("GPR 原片无法解码或超过预览限制")
            width, height, original_info = json.loads(output)
            after = source.stat()
            if (before.st_ino, before.st_mtime_ns, before.st_size) != (after.st_ino, after.st_mtime_ns, after.st_size):
                raise ValueError("GPR 原片已变更，请重新打开")
            (stage / "preview.jpg").replace(destination)
            if metadata is not None:
                metadata.update(original_info)
            return width, height
    finally:
        _DECODER_SLOT.release()


def _coordinate(parts, ref, positive, negative, maximum):
    if ref not in (positive, negative) or not isinstance(parts, (list, tuple)) or len(parts) != 3:
        return None
    try:
        deg, minutes, seconds = map(float, parts)
    except (ArithmeticError, ValueError, TypeError):
        return None
    if not all(map(math.isfinite, (deg, minutes, seconds))) or deg < 0 or not (0 <= minutes < 60 and 0 <= seconds < 60):
        return None
    value = deg + minutes / 60 + seconds / 3600
    return (-value if ref == negative else value) if value <= maximum else None


def _source_metadata(source):
    """Read whitelisted TIFF/EXIF fields, not pixels; keep locations out of JPEGs."""
    from PIL import Image
    result = {}
    try:
        with open(source, "rb") as f:
            exif = Image.Exif()
            exif.load_from_fp(f)
            for tag, label in ((271, "Make"), (272, "Model"), (274, "Orientation")):
                if value := exif.get(tag):
                    result[label] = str(value)[:200]
            if modified := exif.get(306):
                result["DateTime"] = str(modified)[:64]
            sub = exif.get_ifd(34665)
            for tag, label in ((36867, "DateTimeOriginal"), (42036, "LensModel")):
                if value := sub.get(tag):
                    result[label] = str(value)[:200]
            gps = exif.get_ifd(34853)
            lat = _coordinate(gps.get(2), gps.get(1), "N", "S", 90)
            lon = _coordinate(gps.get(4), gps.get(3), "E", "W", 180)
            if lat is not None and lon is not None:
                result.update(latitude=lat, longitude=lon)
    except Exception:
        # Optional tags can be malformed even on an otherwise decodable photograph.
        pass
    return result


def _decode(decoder: str, source: str, size: int, include_metadata: bool = False) -> tuple[int, int, dict]:
    import resource

    limits = [(resource.RLIMIT_CPU, 45), (resource.RLIMIT_FSIZE, _MAX_DNG_BYTES), (resource.RLIMIT_CORE, 0)]
    if sys.platform.startswith("linux"):
        limits.append((resource.RLIMIT_AS, 2 * 1024**3))
    for limit, ceiling in limits:
        soft, hard = resource.getrlimit(limit)
        maximum = min([ceiling] + [value for value in (soft, hard) if value != resource.RLIM_INFINITY])
        resource.setrlimit(limit, (maximum, maximum))

    import rawpy
    from PIL import Image

    dng = Path("sensor.DNG")
    subprocess.run([decoder, "-i", source, "-o", str(dng)], check=True,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with rawpy.RawPy() as raw:
        raw.open_file(str(dng))
        shape = raw.sizes
        if not 0 < shape.raw_width * shape.raw_height <= _MAX_PIXELS:
            raise ValueError("GPR 尺寸超过预览限制")
        width, height = shape.width, shape.height
        if shape.flip & 4:
            width, height = height, width
        raw.unpack()
        pixels = raw.postprocess(use_camera_wb=True, half_size=max(width, height) >= 2 * size, output_bps=8)
    with Image.fromarray(pixels) as image:
        image.thumbnail((size, size), Image.Resampling.LANCZOS)
        image.save("preview.jpg", "JPEG", quality=88, optimize=True)
    return width, height, _source_metadata(source) if include_metadata else {}


if __name__ == "__main__":
    print(json.dumps(_decode(sys.argv[1], sys.argv[2], int(sys.argv[3]), "--metadata" in sys.argv[4:])))
