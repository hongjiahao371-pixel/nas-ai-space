"""One cache for the browser and the indexers. Publication is atomic across processes."""
from __future__ import annotations

import hashlib
import logging
import shutil
import tempfile
import threading
from pathlib import Path
from weakref import WeakValueDictionary

from PIL import Image, ImageOps

logger = logging.getLogger(__name__)
_guard = threading.Lock()
_renders = WeakValueDictionary()


def _lock(target):
    with _guard:
        return _renders.setdefault(target, threading.Lock())


def target_for(settings, source, stat, edge, kind):
    # Keep existing cold-start hits. Include file size and type even for prefilled PSDs.
    key = hashlib.sha256(f"{source}:{stat.st_mtime_ns}:{stat.st_size}:{edge}:{kind}".encode()).hexdigest()
    return settings.cache_dir / "thumbnails" / key[:2] / f"{key}.jpg"


def reduce_image(image, destination, edge):
    # Ask libjpeg to discard unneeded high-frequency data before decoding large originals.
    if image.format == "JPEG" and image.mode in {"L", "RGB"}:
        image.draft(image.mode, (edge, edge))
    image.thumbnail((edge, edge), Image.Resampling.BILINEAR)
    image = ImageOps.exif_transpose(image)
    if image.mode not in {"RGB", "L"}:
        image = image.convert("RGB")
    image.save(destination, "JPEG", quality=82)


def _publish(source, stat, target, render):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".thumbnail-", dir=target.parent) as temp:
        staged = Path(temp) / "preview.jpg"
        render(staged)
        current = source.stat()
        if (current.st_dev, current.st_ino, current.st_mtime_ns, current.st_size) != (
                stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size):
            raise ValueError("原件已变动，请刷新后重试")
        staged.replace(target)


def cached(settings, row, edge, kind, renderer):
    source = Path(row["path"])
    stat = source.stat()
    target = target_for(settings, source, stat, edge, kind)
    if target.is_file():
        return target
    with _lock(target):
        if not target.is_file():
            _publish(source, stat, target, lambda staged: renderer(source, staged, kind, edge))
    return target


def prefill(settings, file, prepared):
    """Reuse a decoded preview or video sample. Insufficient cache space never stops indexing."""
    try:
        source = Path(file["path"])
        stat = source.stat()
        edge = settings.thumbnail_size
        if stat.st_mtime_ns != file["mtime_ns"] or stat.st_size != file["size"]:
            return
        target = target_for(settings, source, stat, edge, file["kind"])
        if target.is_file() or shutil.disk_usage(settings.cache_dir).free < 1024 ** 3:
            return
        def render(staged):
            if isinstance(prepared, Image.Image):
                if max(prepared.size) < edge and max(file.get("width") or 0, file.get("height") or 0) > max(prepared.size):
                    raise ValueError("索引图小于所需缩略图")
                reduce_image(prepared.copy(), staged, edge)
            else:
                with Image.open(prepared) as image:
                    reduce_image(image, staged, edge)
        with _lock(target):
            if not target.is_file():
                _publish(source, stat, target, render)
    except Exception:
        logger.debug("Thumbnail cache prefill skipped", exc_info=True)
