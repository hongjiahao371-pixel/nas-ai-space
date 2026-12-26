"""Prepare protected preview copies in the local cache."""
from __future__ import annotations

import base64
import fcntl
import hashlib
import io
import json
import logging
import math
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable, Iterator, Literal
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.config import Settings
from app.database import Database
from app.services.extractors import DESIGN_EXTENSIONS, create_thumbnail
from app.services.proxy import LOW_BITRATE_PROFILES, generate_low_bitrate_variants, low_bitrate_path, usable_proxy
from app.services.workspaces import WorkspaceService, share_is_active, shared_versions
from app.services.office_preview import office_pdf_path, render_office_pdf
from app.services.document_preview import LAYOUT_EXTENSIONS


WatermarkResolution = Literal["auto", "480p", "720p", "1080p"]
VIDEO_BOUNDS = {"480p": (854, 480), "720p": (1280, 720), "1080p": (1920, 1080)}


@contextmanager
def _share_cache_dir(settings: Settings, share_id: int, *, create: bool = False) -> Iterator[tuple[int, int]]:
    # Anchor each lookup to its parent descriptor. Never follow a substituted
    # cache, watermark root or numeric share directory into another tree.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    if create:
        settings.cache_dir.mkdir(parents=True, exist_ok=True)
    fds = [os.open(settings.cache_dir, flags)]
    try:
        for name in ("share-watermarks", str(share_id)):
            if create:
                try:
                    os.mkdir(name, dir_fd=fds[-1])
                except FileExistsError:
                    pass
            fds.append(os.open(name, flags, dir_fd=fds[-1]))
        yield fds[1], fds[2]
    finally:
        for fd in reversed(fds):
            os.close(fd)


def cleanup_deleted_watermarks(database: Database, settings: Settings, share_id: int) -> bool:
    """Remove just a permanently deleted share's copies, deferring to any active renderer."""
    if type(share_id) is not int or share_id <= 0 or not shutil.rmtree.avoids_symlink_attacks:
        return False
    if database.fetchone("SELECT 1 FROM share_links WHERE id=?", (share_id,)):
        return False
    try:
        with _share_cache_dir(settings, share_id) as (root, directory):
            try:
                fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                # The last renderer retries after releasing its shared lock.
                return False
            name = str(share_id)
            if not os.path.samestat(os.fstat(directory), os.stat(name, dir_fd=root, follow_symlinks=False)):
                return False
            shutil.rmtree(name, dir_fd=root)
    except FileNotFoundError:
        return True
    except OSError:
        logging.getLogger(__name__).warning("无法安全清理分享 %d 的水印缓存", share_id, exc_info=True)
        return False
    return True


@dataclass(frozen=True)
class WatermarkCopy:
    source: Path
    destination: Path
    kind: str
    text: str
    key: str
    logo: str
    position: str
    scale: int
    resolution: WatermarkResolution = "auto"

    @property
    def mime(self) -> str:
        if self.kind in {"pdf", "native_pdf"}:
            return "application/pdf"
        return "video/mp4" if self.kind == "video" else "image/jpeg"


def watermark_copy(database: Database, settings: Settings, share: dict, version: dict, *,
                   source: Path | None = None, logo: str | None = None) -> WatermarkCopy | None:
    if source is None:
        file = database.get_file(version["file_id"]) if version.get("file_id") else None
        if not file:
            return None
        source = Path(file["path"])
    kind = "image" if source.suffix.lower() in DESIGN_EXTENSIONS else version["kind"]
    if source.suffix.lower() == ".pdf":
        kind = "native_pdf" if share["can_download"] else "pdf_pages"
    elif source.suffix.lower() in LAYOUT_EXTENSIONS:
        try:
            source = office_pdf_path(settings, source)
        except OSError:
            return None
        kind = "pdf"
    if kind not in {"image", "video", "pdf", "native_pdf", "pdf_pages"}:
        return None
    if kind == "video" and version.get("proxy_path") and usable_proxy(Path(version["proxy_path"])):
        source = Path(version["proxy_path"])
    try:
        stat = source.stat()
    except OSError:
        return None
    text = " ".join(share["watermark_text"].split())
    options = share["options"]
    if options.get("stamp_image"):
        # Batch and cloud callers can supply a preloaded brand logo, including "".
        logo = options["stamp_image"]
    elif logo is None:
        logo = WorkspaceService(database).share_logo(share["id"]) if options.get("watermark_logo") else ""
    if not (text or logo) or not source.is_file():
        return None
    position = options.get("watermark_position", "auto")
    if position == "auto":
        position = "tr" if kind == "video" else "br"
    scale = options.get("watermark_scale", 55)
    resolution = options.get("watermark_resolution", "auto") if kind == "video" else "auto"
    recipe = [3, str(source), stat.st_mtime_ns, stat.st_size, text, logo, position, scale]
    if kind in {"native_pdf", "pdf_pages"}:
        recipe.extend(("flattened-pdf-v1", kind))
    if resolution != "auto":
        recipe.append(resolution)
    key = hashlib.sha256(json.dumps(recipe, ensure_ascii=False).encode()).hexdigest()
    suffix = {"video": ".mp4", "pdf": ".pdf", "native_pdf": ".pdf", "pdf_pages": ".zip", "image": ".jpg"}[kind]
    path = settings.cache_dir / "share-watermarks" / str(share["id"]) / str(version["id"]) / (key + suffix)
    return WatermarkCopy(source, path, kind, text, key, logo, position, scale, resolution)


def watermark_request(database: Database, settings: Settings, share: dict, version: dict,
                      source: Path, logo: str | None = None) -> tuple[WatermarkCopy | None, str]:
    # A layout needs an intermediate PDF. Keep a stable queue key across the
    # conversion while preserving the on-disk recipe of already rendered PDFs.
    copy = watermark_copy(database, settings, share, version, source=source, logo=logo)
    if source.suffix.lower() in LAYOUT_EXTENSIONS and source.is_file():
        try:
            revision = share["options"].get("watermark_revision", "")
            return copy, "layout:" + office_pdf_path(settings, source).stem + (":" + revision if revision else "")
        except OSError:
            return None, ""
    return copy, copy.key if copy else ""


def watermark_ready(copy: WatermarkCopy | None) -> bool:
    if not copy:
        return False
    try:
        if not copy.destination.is_file() or not copy.destination.stat().st_size:
            return False
        if copy.kind == "pdf_pages":
            with ZipFile(copy.destination) as pages:
                return bool(pages.infolist())
        return True
    except (OSError, BadZipFile):
        return False


def active_watermark_share(share: dict) -> bool:
    return share_is_active(share) and bool(share["options"].get("file_watermark"))


def _font(size: int):
    for candidate in (
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "DejaVuSans.ttf",
    ):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _label(text: str, frame_width: int, frame_height: int, scale: int) -> Image.Image:
    width = min(frame_width, max(32, int(frame_width * scale / 100)))
    available_width = max(1, width - 12)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    max_size = max(8, min(34, width // 10, frame_height // 6))
    for size in range(max_size, 7, -2):
        font = _font(size)
        lines = [""]
        for char in text:
            combined = lines[-1] + char
            if lines[-1] and probe.textlength(combined, font=font) > available_width:
                lines.append(char)
            else:
                lines[-1] = combined
        if len(lines) <= 3:
            break
    step = size + 4
    if len(lines) > 3:
        lines = lines[:3]
        last = lines[-1]
        while last and probe.textlength(last + "…", font=font) > available_width:
            last = last[:-1]
        lines[-1] = last + "…"
    height = min(frame_height, max(20, len(lines) * step + 8))
    canvas = Image.new("RGBA", (width, height), (6, 9, 15, 188))
    draw = ImageDraw.Draw(canvas)
    for row, line in enumerate(lines):
        draw.text((width / 2, (height - len(lines) * step) / 2 + step / 2 + row * step),
                  line, fill="white", font=font, anchor="mm")
    return canvas


def _overlay(copy: WatermarkCopy, width: int, height: int) -> Image.Image:
    logo = None
    if copy.logo:
        source = base64.b64decode(copy.logo.split(",", 1)[1])
        with Image.open(io.BytesIO(source)) as loaded:
            logo = loaded.convert("RGBA")
        logo.thumbnail((max(1, width * copy.scale // 100), max(1, height // 3)), Image.Resampling.LANCZOS)
    caption = _label(copy.text, width, height, copy.scale) if copy.text else None
    if logo is None:
        return caption
    if caption is None:
        return logo
    full_width = max(logo.width, caption.width)
    image = Image.new("RGBA", (full_width, logo.height + caption.height), (0, 0, 0, 0))
    image.alpha_composite(logo, ((full_width - logo.width) // 2, 0))
    image.alpha_composite(caption, ((full_width - caption.width) // 2, logo.height))
    return image


def _offset(side: str, space: int) -> int:
    if side in {"t", "l"}:
        return min(8, max(0, space))
    return max(0, space // 2 if side == "c" else space - 8)


def _run(command: list[str], timeout: int) -> bytes:
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError("无法生成带水印的预览")
    return result.stdout


def _open_watermark_image(source: Path, work: Path) -> Image.Image:
    if source.suffix.lower() not in DESIGN_EXTENSIONS:
        try:
            with Image.open(source) as loaded:
                image = ImageOps.exif_transpose(loaded).convert("RGBA")
            image.thumbnail((1920, 1920))
            return image
        except (OSError, ValueError):
            pass
    thumbnail = work / "source.jpg"
    create_thumbnail(source, thumbnail, "image", 1920)
    with Image.open(thumbnail) as loaded:
        return loaded.convert("RGBA")


def _video_frame_size(stream: dict, resolution: WatermarkResolution) -> tuple[int, int]:
    width, height = Fraction(stream["width"]), Fraction(stream["height"])
    sar = str(stream.get("sample_aspect_ratio", "")).split(":")
    if len(sar) == 2 and all(part.isdigit() and int(part) > 0 for part in sar):
        width *= Fraction(int(sar[0]), int(sar[1]))
    rotation = next((item["rotation"] for item in stream.get("side_data_list", []) if "rotation" in item), 0)
    if abs(int(rotation)) % 180 == 90:
        width, height = height, width
    long_side, short_side = VIDEO_BOUNDS[resolution]
    max_width, max_height = (long_side, short_side) if width >= height else (short_side, long_side)
    ratio = min(1, max_width / width, max_height / height)

    def even(pixels: Fraction) -> int:
        return max(2, min(int(pixels) // 2, round(pixels * ratio / 2)) * 2)

    return even(width), even(height)


def _marked_pdf_pages(copy: WatermarkCopy, work: Path, cancelled: Callable[[], bool]) -> Iterator[tuple[int, Path, float, float]]:
    from pypdf import PdfReader
    from app.services.design_documents import _run as run_design_renderer

    def source_id():
        stat = copy.source.stat()
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns

    revision = source_id()
    raster = work / "raster.png"
    with copy.source.open("rb") as stream:
        reader = PdfReader(stream)
        if reader.is_encrypted:
            raise ValueError("PDF 已加密，请提供解除密码保护的交付副本")
        if not reader.pages:
            raise ValueError("PDF 中没有可预览的页面")
        for number, page in enumerate(reader.pages, 1):
            if cancelled():
                raise InterruptedError("已取消 PDF 水印任务")
            if shutil.disk_usage(work).free < 256 * 1024 * 1024:
                raise OSError("存储空间不足，无法生成带水印的 PDF")
            media, crop = page.mediabox, page.cropbox
            width = float(min(media.right, crop.right) - max(media.left, crop.left)) * page.user_unit
            height = float(min(media.top, crop.top) - max(media.bottom, crop.bottom)) * page.user_unit
            if not all(math.isfinite(side) and side > 0 for side in (width, height)):
                raise ValueError("PDF 页面的可见范围无效")
            if page.rotation % 180 == 90:
                width, height = height, width
            pixels = max(1, math.ceil(min(3200, max(width, height) * 2)))
            run_design_renderer(["pdftoppm", "-f", str(number), "-l", str(number), "-singlefile",
                                 "-cropbox", "-scale-to", str(pixels), "-png", str(copy.source),
                                 str(raster.with_suffix(""))], work, cancelled)
            with Image.open(raster) as frame:
                image = frame.convert("RGBA")
            label = _overlay(copy, *image.size)
            image.alpha_composite(label, (_offset(copy.position[1], image.width - label.width),
                                          _offset(copy.position[0], image.height - label.height)))
            jpeg = work / f"page-{number}.jpg"
            image.convert("RGB").save(jpeg, quality=94, subsampling=0)
            yield number, jpeg, width, height
            jpeg.unlink()
    if cancelled():
        raise InterruptedError("已取消 PDF 水印任务")
    if source_id() != revision:
        raise ValueError("生成水印时原 PDF 已更新，请重新打开分享")


def _render_native_pdf(copy: WatermarkCopy, work: Path, output: Path, cancelled: Callable[[], bool]) -> None:
    from reportlab.pdfgen.canvas import Canvas
    from app.services.design_documents import _run as run_design_renderer

    pages = _marked_pdf_pages(copy, work, cancelled)
    if copy.kind == "pdf_pages":
        with ZipFile(output, "w") as archive:
            for number, jpeg, _, _ in pages:
                archive.write(jpeg, f"{number}.jpg")
        return

    batches: list[Path] = []
    canvas = None
    for number, jpeg, width, height in pages:
        if canvas is None:
            batches.append(work / f"batch-{len(batches)}.pdf")
            canvas = Canvas(str(batches[-1]), pageCompression=1, invariant=1)
            batch_bytes = 0
        canvas.setPageSize((width, height))
        canvas.drawImage(str(jpeg), 0, 0, width, height)
        canvas.showPage()
        batch_bytes += jpeg.stat().st_size
        # Release encoded image data periodically on small-memory NAS devices.
        if batch_bytes >= 16 * 1024 * 1024 or number % 64 == 0:
            canvas.save()
            canvas = None
    if canvas is not None:
        canvas.save()
    if cancelled():
        raise InterruptedError("已取消 PDF 水印任务")
    if len(batches) == 1:
        batches[0].replace(output)
    else:
        merge_bytes = sum(part.stat().st_size for part in batches) + 16 * 1024 * 1024
        if shutil.disk_usage(work).free < merge_bytes:
            raise OSError("存储空间不足，无法合并带水印的 PDF")
        run_design_renderer(["pdfunite", *map(str, batches), str(output)], work, cancelled,
                            max_output_bytes=merge_bytes)


def render_watermark(copy: WatermarkCopy, cancelled: Callable[[], bool] = lambda: False, *,
                     settings: Settings | None = None, ensure_quality: str | None = None) -> None:
    if ensure_quality and (copy.kind != "video" or ensure_quality not in LOW_BITRATE_PROFILES
                           or (copy.resolution == "480p" and ensure_quality != "480p")):
        raise ValueError("不支持的水印视频画质")
    destination = copy.destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    # The playback worker and the cloud uploader can request the same recipe at once.
    fd = os.open(destination.parent / ".render.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not watermark_ready(copy):
            _render_watermark(copy, cancelled, settings)
        elif ensure_quality and not usable_proxy(low_bitrate_path(destination, ensure_quality)):
            # Repair from the protected copy only, even if a plain project proxy exists.
            generate_low_bitrate_variants(destination, cancelled, qualities=(ensure_quality,),
                                          fit_portrait=copy.resolution != "auto")


def render_share_watermark(database: Database, settings: Settings, share_id: int, copy: WatermarkCopy,
                           cancelled: Callable[[], bool], *, ensure_quality: str | None = None) -> bool:
    """Coordinate local and cloud renders with permanent deletion, including stale queued jobs."""
    folder = copy.destination.parent
    if (type(share_id) is not int or share_id <= 0 or not folder.name.isdecimal()
            or folder.parent != settings.cache_dir / "share-watermarks" / str(share_id)):
        raise ValueError("水印缓存路径无效")
    try:
        with _share_cache_dir(settings, share_id, create=True) as (_, directory):
            # Multiple versions may render concurrently. A delete never waits on
            # FFmpeg; the last writer retries cleanup after unlocking, even on error.
            fcntl.flock(directory, fcntl.LOCK_SH)
            if not database.fetchone("SELECT 1 FROM share_links WHERE id=? AND enabled=1", (share_id,)):
                return False
            if folder.is_symlink():
                raise ValueError("水印缓存目录无效")
            render_watermark(copy, cancelled, settings=settings, ensure_quality=ensure_quality)
            return True
    finally:
        cleanup_deleted_watermarks(database, settings, share_id)


def _render_watermark(copy: WatermarkCopy, cancelled: Callable[[], bool], settings: Settings | None) -> None:
    destination = copy.destination
    if shutil.disk_usage(destination.parent).free < 256 * 1024 * 1024:
        raise OSError("存储空间不足，无法生成带水印的副本")
    with tempfile.TemporaryDirectory(prefix=".work-", dir=destination.parent) as stage:
        work = Path(stage)
        output = work / destination.name
        if copy.kind == "image":
            image = _open_watermark_image(copy.source, work)
            label = _overlay(copy, *image.size)
            image.alpha_composite(label, (_offset(copy.position[1], image.width - label.width),
                                          _offset(copy.position[0], image.height - label.height)))
            image.convert("RGB").save(output, quality=88)
        elif copy.kind in {"native_pdf", "pdf_pages"}:
            _render_native_pdf(copy, work, output, cancelled)
        elif copy.kind == "pdf":
            from pypdf import PdfReader, PdfWriter
            from reportlab.pdfgen.canvas import Canvas
            from reportlab.lib.utils import ImageReader

            with copy.source.open("rb") as source:
                reader = PdfReader(source)
                writer = PdfWriter()
                for original_page in reader.pages:
                    # pypdf 7 requires writer-owned pages for content changes.
                    page = writer.add_page(original_page)
                    page.transfer_rotation_to_content()
                    width, height = float(page.mediabox.width), float(page.mediabox.height)
                    label = _overlay(copy, max(1, int(width * 2)), max(1, int(height * 2)))
                    stream = io.BytesIO()
                    canvas = Canvas(stream, pagesize=(width, height))
                    canvas.drawImage(ImageReader(label),
                                     _offset(copy.position[1], int(width - label.width / 2)),
                                     _offset({"t": "b", "b": "t", "c": "c"}[copy.position[0]], int(height - label.height / 2)),
                                     width=label.width / 2, height=label.height / 2, mask="auto")
                    canvas.save()
                    stream.seek(0)
                    page.merge_page(PdfReader(stream).pages[0])
                writer.write(output)
        else:
            video = copy.source
            if settings and video.suffix.lower() in {".braw", ".xocn", ".r3d", ".mxf", ".nev", ".crm"}:
                # Preserve the configured camera decoder when no playback
                # proxy exists yet. Its temporary output is never published.
                from app.services.proxy import _render_video_proxy
                video = work / "camera.mp4"
                _render_video_proxy(settings, copy.source, video, cancelled)
            probe = _run([
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height,sample_aspect_ratio:stream_side_data=rotation", "-of", "json", str(video),
            ], 30)
            stream = json.loads(probe)["streams"][0]
            if copy.resolution == "auto":
                width, height = int(stream["width"]), int(stream["height"])
                factor = min(1, 1280 / max(width, height))
                width, height = max(2, int(width * factor)), max(2, int(height * factor))
                scale_filter = "scale='max(2,trunc(iw*min(1,1280/max(iw,ih))/2)*2)':'max(2,trunc(ih*min(1,1280/max(iw,ih))/2)*2)'"
            else:
                width, height = _video_frame_size(stream, copy.resolution)
                scale_filter = f"scale={width}:{height},setsar=1"
            label = work / "label.png"
            _overlay(copy, width, height).save(label)
            x = {"l": "8", "c": "(W-w)/2", "r": "max(0\\,W-w-8)"}[copy.position[1]]
            y = {"t": "8", "c": "(H-h)/2", "b": "max(0\\,H-h-8)"}[copy.position[0]]
            _run([
                "ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(video), "-i", str(label),
                "-filter_complex_threads", "1", "-filter_complex",
                f"[0:v]{scale_filter}[base];[base][1:v]overlay=x={x}:y={y}:eof_action=repeat[out]",
                "-map", "[out]", "-map", "0:a:0?", "-c:v", "libx264", "-threads", "2", "-preset", "veryfast",
                "-crf", "24", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(output),
            ], 7200)
            qualities = ("480p",) if copy.resolution == "480p" else tuple(LOW_BITRATE_PROFILES)
            generate_low_bitrate_variants(output, cancelled, qualities=qualities, fit_portrait=copy.resolution != "auto")
            for quality in qualities:
                low_bitrate_path(output, quality).replace(low_bitrate_path(destination, quality))
        output.replace(destination)


def prepare_share_watermark(database: Database, settings: Settings, share_id: int, version_id: int, key: str,
                            cancelled: Callable[[], bool] = lambda: False) -> None:
    workspaces = WorkspaceService(database)
    share = workspaces.share(share_id, with_options=True)
    version = workspaces.version(version_id)
    if not share or not share["enabled"] or not version:
        return
    if not active_watermark_share(share) or not workspaces.share_allows_asset(share, version["asset_id"]):
        return
    asset = workspaces.asset_detail(version["asset_id"])
    if not asset or not any(v["id"] == version_id for v in shared_versions(asset, share)):
        return
    file = database.get_file(version["file_id"]) if version.get("file_id") else None
    if not file:
        return
    source = Path(file["path"])
    copy, current = watermark_request(database, settings, share, version, source)
    if current != key and not (copy and copy.key == key):
        return
    if not copy and key.startswith("layout:"):
        render_office_pdf(settings, source, cancelled)
        copy, current = watermark_request(database, settings, share, version, source)
        if current != key:
            return
    if copy and not watermark_ready(copy):
        render_share_watermark(database, settings, share_id, copy, cancelled)
