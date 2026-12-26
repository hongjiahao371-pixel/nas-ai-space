from __future__ import annotations

import base64
import binascii
import io
import ipaddress
import re
from urllib.parse import urlsplit

import cv2
from PIL import Image, ImageOps


LOGO_LIMIT = 1024 * 1024
POSTER_LIMIT = 512 * 1024


def _inline_png(data: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def normalize_stamp_image(encoded: str) -> str:
    """A stamp is independent of the logo on the login and customer pages."""
    if not encoded:
        return ""
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > LOGO_LIMIT:
            raise ValueError
        with Image.open(io.BytesIO(raw)) as src:
            if src.format != "PNG" or max(src.size) > 200 or getattr(src, "is_animated", False):
                raise ValueError
            image = ImageOps.exif_transpose(src).convert("RGBA")
            if not image.getchannel("A").getbbox():
                raise ValueError
        clean = Image.new("RGBA", image.size)
        clean.paste(image)
        out = io.BytesIO()
        clean.save(out, "PNG")
        return _inline_png(out.getvalue())
    except (binascii.Error, OSError, ValueError, EOFError, Image.DecompressionBombError) as exc:
        raise ValueError("水印需为可见的静态 PNG，最大 200 × 200 像素、1 MB") from exc


def normalize_share_logo(encoded: str, *, poster: bool = False) -> str:
    if not encoded:
        return ""
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > (POSTER_LIMIT if poster else LOGO_LIMIT):
            raise ValueError
        with Image.open(io.BytesIO(raw)) as source:
            allowed = {"PNG", "JPEG", "WEBP"} if poster else {"PNG", "JPEG", "WEBP", "GIF"}
            if source.format not in allowed or source.width * source.height > 4_000_000:
                raise ValueError
            # Normalize the first frame only, including animated GIFs used as watermarks.
            source.seek(0)
            logo = ImageOps.exif_transpose(source).convert("RGB" if poster else "RGBA")
        logo.thumbnail((1440, 960) if poster else (384, 144), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        if poster:
            logo.save(out, format="JPEG", quality=86, optimize=True)
            return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")
        logo.save(out, format="PNG")
        return _inline_png(out.getvalue())
    except (binascii.Error, OSError, ValueError, EOFError, Image.DecompressionBombError) as exc:
        requirement = "登录海报应为 512 KB 以内的 PNG、JPEG 或 WebP" if poster else (
            "品牌标识应为 1 MB 以内的 PNG、JPEG、GIF 或 WebP"
        )
        raise ValueError(f"{requirement}，且不超过 400 万像素") from exc


def normalize_share_origin(value: str) -> str:
    try:
        origin = urlsplit(value)
        if (
            origin.scheme not in {"http", "https"}
            or not origin.hostname
            or origin.username is not None
            or origin.path not in {"", "/"}
            or origin.query
            or origin.fragment
            or any(char in value for char in "?#")
            or any(char.isspace() or char == "\\" for char in value)
        ):
            raise ValueError
        host = origin.hostname.encode("idna").decode("ascii")
        if ":" in host:
            ipaddress.IPv6Address(host)
            host = f"[{host}]"
        elif not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?", part) for part in host.split(".")):
            raise ValueError
        if origin.port == 0:
            raise ValueError
        port = f":{origin.port}" if origin.port is not None else ""
        return f"{origin.scheme}://{host}{port}"
    except ValueError as exc:
        raise ValueError("客户访问地址应为 HTTP 或 HTTPS 站点地址，可包含端口") from exc


def share_qr_png(url: str) -> str:
    # Some symbol patterns are hard for the local reader to detect.
    # Keep the URL unchanged and try a different symbol layout when readback fails.
    detector = cv2.QRCodeDetector()
    image = None
    for level, scale in ((cv2.QRCodeEncoder_CORRECT_LEVEL_L, 6),
                         (cv2.QRCodeEncoder_CORRECT_LEVEL_M, 8),
                         (cv2.QRCodeEncoder_CORRECT_LEVEL_Q, 7)):
        try:
            params = cv2.QRCodeEncoder_Params()
            params.correction_level = level
            matrix = cv2.QRCodeEncoder_create(params).encode(url)
            quiet = cv2.copyMakeBorder(matrix, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
            rendered = cv2.resize(quiet, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
            if image is None:
                image = rendered
            if detector.detectAndDecode(rendered)[0] == url:
                image = rendered
                break
        except (cv2.error, UnicodeDecodeError):
            continue
    if image is None:
        raise RuntimeError("二维码生成失败")
    ok, png = cv2.imencode(".png", image)
    if not ok:
        raise RuntimeError("二维码生成失败")
    return _inline_png(png.tobytes())
