"""Render a before/after reference for a standalone LUT in an isolated worker."""

import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

_LIMIT = 32 * 1024**2
_SLOT = threading.BoundedSemaphore(1)


def render_lut_card(source: Path, destination: Path, size: int) -> None:
    source = source.resolve()
    if source.suffix.lower() not in {".cube", ".look", ".lut", ".3dl"}:
        raise ValueError("不支持的调色表格式")
    if destination.resolve() == source or (
        destination.exists() and source.samefile(destination)
    ):
        raise ValueError("预览不能覆盖原调色表")
    before = source.stat()
    if before.st_size > _LIMIT or not 1 <= size <= 4096:
        raise ValueError("调色表超过预览限制")
    if not _SLOT.acquire(timeout=10):
        raise ValueError("调色表预览繁忙，请稍后重试")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=".lut-", dir=destination.parent
        ) as folder:
            stage = Path(folder).resolve()
            env = {
                k: os.environ[k]
                for k in ("PATH", "LANG", "LD_LIBRARY_PATH")
                if k in os.environ
            }
            env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", TMPDIR=str(stage))
            cmd = [
                sys.executable,
                "-I",
                str(Path(__file__).resolve()),
                str(source),
                str(size),
            ]
            try:
                subprocess.run(
                    cmd,
                    cwd=stage,
                    env=env,
                    check=True,
                    timeout=15,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise ValueError("无法预览此调色表，请检查格式或文件是否完整") from exc
            after = source.stat()
            if (before.st_ino, before.st_size, before.st_mtime_ns) != (
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
            ):
                raise ValueError("调色表已变更，请重试")
            (stage / "card.jpg").replace(destination)
    finally:
        _SLOT.release()


def _worker(source, size):
    import resource

    limits = [
        (resource.RLIMIT_CPU, 10),
        (resource.RLIMIT_FSIZE, 40 * 1024**2),
        (resource.RLIMIT_CORE, 0),
    ]
    if sys.platform.startswith("linux"):
        limits.append((resource.RLIMIT_AS, 2 * 1024**3))
    for key, cap in limits:
        soft, hard = resource.getrlimit(key)
        limit = min([cap] + [v for v in (soft, hard) if v != resource.RLIM_INFINITY])
        resource.setrlimit(key, (limit, limit))
    import numpy as np
    import PyOpenColorIO as ocio
    from PIL import Image, ImageDraw, ImageFont

    with source.open("rb") as f:
        data = f.read(_LIMIT + 1)
    if len(data) > _LIMIT or not data:
        raise ValueError("invalid LUT size")
    suffix = source.suffix.lower()
    if suffix == ".lut" and re.search(rb"(?im)^\s*LUT_[13]D_SIZE\s+\d+", data):
        suffix = ".cube"
    if suffix == ".look" and (
        b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper() or b"\0" in data
    ):
        raise ValueError("unsupported XML declarations")
    local = Path("source" + suffix).resolve()
    local.write_bytes(data)
    # OCIO falls back to unrelated parsers for unknown content. Check the expected
    # family before asking it to decode a permitted standalone lookup table.
    body = re.sub(rb"(?m)^\s*#[^\n]*", b"", data).lstrip(b"\xef\xbb\xbf \t\r\n")
    if suffix == ".look":
        import xml.etree.ElementTree as ET

        doc = ET.fromstring(data)
        if doc.tag.lower() != "look" or doc.find(".//LUT/data") is None:
            raise ValueError("missing inline LUT")
    elif suffix == ".cube":
        if re.match(rb"(?i)(?:TITLE\s|LUT_[13]D_|DOMAIN_)", body) is None:
            raise ValueError("invalid Cube header")
    elif suffix == ".3dl" and not re.match(rb"(?i)(?:3DMESH|Mesh\s|\d+\s+\d+)", body):
        raise ValueError("invalid mesh")
    elif suffix == ".lut" and not re.match(rb"(?i)(?:LUT:|Version\s)", body):
        raise ValueError("unknown table")
    config = ocio.Config.CreateRaw()
    processor = config.getProcessor(
        ocio.FileTransform(src=str(local))
    ).getDefaultCPUProcessor()
    chart = Image.new("RGB", (480, 212))
    draw = ImageDraw.Draw(chart)
    for x in range(480):
        n = round(x * 255 / 479)
        for y, c in enumerate(((n, n, n), (n, 0, 0), (0, n, 0), (0, 0, n))):
            draw.line((x, 36 * y, x, 36 * y + 35), fill=c)
    colors = [
        (209, 151, 124),
        (115, 78, 65),
        (100, 145, 178),
        (82, 107, 73),
        (210, 174, 57),
        (180, 65, 68),
    ]
    for i, c in enumerate(colors):
        draw.rectangle((80 * i, 144, 80 * i + 79, 211), fill=c)
    pixels = np.asarray(chart, dtype=np.float32) / 255
    processor.applyRGB(pixels)
    if not np.isfinite(pixels).all():
        raise ValueError("invalid color output")
    graded = Image.fromarray(np.rint(np.clip(pixels, 0, 1) * 255).astype("uint8"))
    card = Image.new("RGB", (984, 276), (28, 32, 40))
    card.paste(chart, (8, 48))
    card.paste(graded, (496, 48))
    labels = ImageDraw.Draw(card)
    font = ImageFont.load_default(size=20)
    labels.text((12, 12), "01   ORIGINAL", font=font, fill="white")
    labels.text((500, 12), "02   LUT", font=font, fill="white")
    card.thumbnail((size, size), Image.Resampling.LANCZOS)
    card.save("card.jpg", "JPEG", quality=90, subsampling=0)


if __name__ == "__main__":
    _worker(Path(sys.argv[1]), int(sys.argv[2]))
