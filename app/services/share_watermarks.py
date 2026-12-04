"""Prepare protected preview copies in the local cache."""
from __future__ import annotations

import base64
import fcntl
import hashlib
import io
import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.config import Settings
from app.database import Database
from app.services.extractors import DESIGN_EXTENSIONS, create_thumbnail
from app.services.proxy import LOW_BITRATE_PROFILES, generate_low_bitrate_variants, low_bitrate_path
from app.services.workspaces import WorkspaceService
from app.services.office_preview import office_pdf_path
from app.services.document_preview import LAYOUT_EXTENSIONS


WatermarkResolution = Literal["auto", "480p", "720p", "1080p"]
VIDEO_BOUNDS = {"480p": (854, 480), "720p": (1280, 720), "1080p": (1920, 1080)}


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
        if self.kind == "pdf":
            return "application/pdf"
        return "video/mp4" if self.kind == "video" else "image/jpeg"


def watermark_copy(database: Database, settings: Settings, share: dict, version: dict) -> WatermarkCopy | None:
    file = database.get_file(version["file_id"]) if version.get("file_id") else None
    if not file:
        return None
    source = Path(file["path"])
    kind = "image" if source.suffix.lower() in DESIGN_EXTENSIONS else version["kind"]
    if source.suffix.lower() in LAYOUT_EXTENSIONS:
        try:
            source = office_pdf_path(settings, source)
        except OSError:
            return None
        kind = "pdf"
    if kind not in {"image", "video", "pdf"}:
        return None
    if kind == "video" and version.get("proxy_path") and Path(version["proxy_path"]).is_file():
        source = Path(version["proxy_path"])
    try:
        stat = source.stat()
    except OSError:
        return None
    text = " ".join(share["watermark_text"].split())
    options = share["options"]
    row = database.fetchone("SELECT image FROM share_logos WHERE share_id = ?", (share["id"],)) if options.get("watermark_logo") else None
    logo = row["image"] if row else ""
    if not (text or logo) or not source.is_file():
        return None
    position = options.get("watermark_position", "auto")
    if position == "auto":
        position = "tr" if kind == "video" else "br"
    scale = options.get("watermark_scale", 55)
    resolution = options.get("watermark_resolution", "auto") if kind == "video" else "auto"
    recipe = [3, str(source), stat.st_mtime_ns, stat.st_size, text, logo, position, scale]
    if resolution != "auto":
        recipe.append(resolution)
    key = hashlib.sha256(json.dumps(recipe, ensure_ascii=False).encode()).hexdigest()
    suffix = {"video": ".mp4", "pdf": ".pdf", "image": ".jpg"}[kind]
    path = settings.cache_dir / "share-watermarks" / str(share["id"]) / str(version["id"]) / (key + suffix)
    return WatermarkCopy(source, path, kind, text, key, logo, position, scale, resolution)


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


def render_watermark(copy: WatermarkCopy) -> None:
    destination = copy.destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    # The playback worker and the cloud uploader can request the same recipe at once.
    with (destination.parent / ".render.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not destination.is_file():
            _render_watermark(copy)


def _render_watermark(copy: WatermarkCopy) -> None:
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
        elif copy.kind == "pdf":
            from pypdf import PdfReader, PdfWriter
            from reportlab.pdfgen.canvas import Canvas
            from reportlab.lib.utils import ImageReader

            reader = PdfReader(copy.source)
            writer = PdfWriter()
            for page in reader.pages:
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
                writer.add_page(page)
            writer.write(output)
        else:
            probe = _run([
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height,sample_aspect_ratio:stream_side_data=rotation", "-of", "json", str(copy.source),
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
                "ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(copy.source), "-i", str(label),
                "-filter_complex_threads", "1", "-filter_complex",
                f"[0:v]{scale_filter}[base];[base][1:v]overlay=x={x}:y={y}:eof_action=repeat[out]",
                "-map", "[out]", "-map", "0:a:0?", "-c:v", "libx264", "-threads", "2", "-preset", "veryfast",
                "-crf", "24", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(output),
            ], 7200)
            qualities = ("480p",) if copy.resolution == "480p" else tuple(LOW_BITRATE_PROFILES)
            generate_low_bitrate_variants(output, lambda: False, qualities=qualities, fit_portrait=copy.resolution != "auto")
            for quality in qualities:
                low_bitrate_path(output, quality).replace(low_bitrate_path(destination, quality))
        output.replace(destination)


def prepare_share_watermark(database: Database, settings: Settings, share_id: int, version_id: int, key: str) -> None:
    workspaces = WorkspaceService(database)
    share = workspaces.share(share_id)
    version = workspaces.version(version_id)
    if not share or not share["enabled"] or not version:
        return
    share["options"] = workspaces.share_options(share_id)
    if not share["options"].get("file_watermark") or not workspaces.share_allows_asset(share, version["asset_id"]):
        return
    copy = watermark_copy(database, settings, share, version)
    if copy and copy.key == key and not copy.destination.is_file():
        render_watermark(copy)
