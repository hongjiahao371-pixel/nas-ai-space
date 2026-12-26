"""One cache for the browser and the indexers. Publication is atomic across processes."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import logging
import shutil
import tempfile
import threading
import time
from pathlib import Path
from weakref import WeakValueDictionary

from PIL import Image, ImageOps

logger = logging.getLogger(__name__)
_guard = threading.Lock()
_renders = WeakValueDictionary()
# Keep simultaneous video decoders bounded even when several clients scroll at once.
_video_slots = threading.BoundedSemaphore(2)
_counters = {"hits": 0, "generated": 0, "failed": 0, "repaired": 0, "render_ms": 0}


def metrics():
    with _guard:
        return _counters.copy()


@lru_cache(maxsize=2048)
def _valid_jpeg(path, identity):
    # Recheck after truncation/replacement, but avoid another open on every cache hit.
    try:
        with path.open("rb") as data:
            if data.read(2) != b"\xff\xd8":
                return False
            data.seek(-2, 2)
            return data.read(2) == b"\xff\xd9"
    except OSError:
        return False


def _usable(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return False
    return stat.st_size >= 64 and _valid_jpeg(
        path, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    )


def _lock(target):
    with _guard:
        return _renders.setdefault(target, threading.Lock())


def target_for(settings, source, stat, edge, kind):
    # Keep existing cold-start hits. Include file size and type even for prefilled PSDs.
    key = hashlib.sha256(f"{source}:{stat.st_mtime_ns}:{stat.st_size}:{edge}:{kind}".encode()).hexdigest()
    return settings.cache_dir / "thumbnails" / key[:2] / f"{key}.jpg"


def reduce_image(image, destination, edge):
    if image.format == "JPEG" and image.mode in {"L", "RGB"}:
        # JPEG draft chooses a power of two from the *shorter* ratio. A square
        # request wastes full-resolution decoding on panoramas and verticals.
        width, height = image.size
        longest = max(width, height)
        if longest > edge:
            final = (max(1, round(width * edge / longest)), max(1, round(height * edge / longest)))
            draft = image.draft(image.mode, (edge, 1) if width >= height else (1, edge))
            # Draft rounds the decoded dimensions up to whole pixels. Use the
            # unrounded source box so odd sizes keep the original aspect ratio.
            if image.size != final:
                image = image.resize(final, Image.Resampling.BILINEAR, box=draft[1] if draft else None,
                                     reducing_gap=1.0)
    elif image.format == "PNG" and image.mode in {"L", "RGB", "RGBA"}:
        # Let Pillow choose the final size from the original aspect ratio before
        # integer reduction. Preserve real transparency during resampling.
        if (max(image.size) >= edge * 2 and image.mode == "RGBA"
                and image.getchannel("A").getextrema() == (255, 255)):
            image = image.convert("RGB")
        image.thumbnail((edge, edge), Image.Resampling.BILINEAR, reducing_gap=1.0)
    else:
        image.thumbnail((edge, edge), Image.Resampling.BILINEAR)
    if image.getexif().get(274, 1) != 1:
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
        if not _usable(staged):
            raise ValueError("缩略图生成不完整")
        staged.replace(target)


@lru_cache(maxsize=2048)
def _jpeg_dimensions(source, identity):
    # During discovery the DB may not have image dimensions yet. Read the
    # header only, keyed by source revision, before choosing a cache tier.
    with Image.open(source) as image:
        if image.getexif().get(274) in (5, 6, 7, 8):
            return image.height, image.width
        return image.size


def _card_fits(source, stat, box):
    if not box:
        return True
    try:
        width, height = _jpeg_dimensions(source, (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size))
    except (OSError, ValueError):
        return False  # Let the regular renderer try its alternative decoders.
    return max(width, height) * max(box[0] / width, box[1] / height) <= 512


def cached(settings, row, edge, kind, renderer, *, compact=False, box=None):
    try:
        source = Path(row["path"])
        stat = source.stat()
        target = target_for(settings, source, stat, edge, kind)
        if _usable(target):
            with _guard:
                _counters["hits"] += 1
            return target
        # A full preview (including index prefill) is always a usable card.
        # Keep just one extra tier; never hand a smaller card to the viewer.
        if (compact and edge > 512 and kind == "image" and source.suffix.lower() in {".jpg", ".jpeg"}
                and _card_fits(source, stat, box)):
            edge = 512
            target = target_for(settings, source, stat, edge, kind)
        with _lock(target):
            if _usable(target):
                with _guard:
                    _counters["hits"] += 1
                return target
            repair = target.exists()

            def render(staged):
                if kind == "video":
                    with _video_slots:
                        renderer(source, staged, kind, edge)
                else:
                    renderer(source, staged, kind, edge)

            started = time.monotonic()
            _publish(source, stat, target, render)
            with _guard:
                _counters["generated"] += 1
                _counters["repaired"] += int(repair)
                _counters["render_ms"] += round((time.monotonic() - started) * 1000)
            return target
    except Exception:
        with _guard:
            _counters["failed"] += 1
        raise


def prefill(settings, file, prepared):
    """Reuse a decoded preview or video sample. Insufficient cache space never stops indexing."""
    try:
        source = Path(file["path"])
        stat = source.stat()
        edge = settings.thumbnail_size
        if stat.st_mtime_ns != file["mtime_ns"] or stat.st_size != file["size"]:
            return
        target = target_for(settings, source, stat, edge, file["kind"])
        if _usable(target) or shutil.disk_usage(settings.cache_dir).free < 1024 ** 3:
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
            if not _usable(target):
                _publish(source, stat, target, render)
    except Exception:
        logger.debug("Thumbnail cache prefill skipped", exc_info=True)
