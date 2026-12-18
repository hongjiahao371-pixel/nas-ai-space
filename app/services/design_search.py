"""Page-at-a-time visual search and previews for local documents."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from app.services.document_preview import PAGE_SIZE_LIMITS
from app.services.office_preview import render_office_pdf
from app.services.scanner import indexed_source_path

PAGE_LIMIT = 10_000
PAGE_BATCH = 8
# Use identical type-specific limits for scheduling, counters, and interactive reads.
_PAGE_TEST = " OR ".join(f"(lower(f.name) LIKE '%{ext}' AND f.size<={size})"
                         for ext, size in sorted(PAGE_SIZE_LIMITS.items()))
MEDIA_SQL = f"""(f.kind IN ('image','video','audio') OR
    (f.kind='document' AND ({_PAGE_TEST})))"""


def supports_pages(file):
    return file["kind"] == "document" and file["size"] <= PAGE_SIZE_LIMITS.get(Path(file["name"]).suffix.lower(), -1)


def document_pdf(settings, source):
    suffix = source.suffix.lower()
    if source.stat().st_size > PAGE_SIZE_LIMITS.get(suffix, -1):
        raise ValueError("仅支持 PDF（1 GB）、CDR、IDML、INDD（256 MB）及 DOCX、PPTX、XLSX（64 MB）")
    return source if suffix == ".pdf" else render_office_pdf(settings, source)


def _poppler(command, *, capture=False):
    # Run without reading the source into the Python process. Constrain the
    # decoder on NAS, including when a tiny PDF contains huge embedded images.
    limiter = shutil.which("prlimit")
    if limiter:
        command = [limiter, "--as=805306368", "--cpu=60", "--fsize=16777216", "--", *command]
    try:
        result = subprocess.run(command, timeout=90, env={**os.environ, "LC_ALL": "C"},
                                stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("文档页面读取超时或缺少 Poppler 组件") from exc
    if result.returncode:
        raise ValueError("文档已加密、损坏或页面超出处理能力")
    return result.stdout


def page_count(pdf):
    info = _poppler(["pdfinfo", str(pdf)], capture=True)
    match = re.search(rb"^Pages:\s*(\d+)\s*$", info, re.M)
    if not match or not int(match[1]) or re.search(rb"^Encrypted:\s*yes", info, re.M):
        raise ValueError("文档已加密或没有可预览页面")
    return int(match[1])


def render_page(pdf, page, frame):
    if not 1 <= page <= PAGE_LIMIT:
        raise ValueError("页码超出支持范围")
    _poppler(["pdftoppm", "-f", str(page), "-l", str(page), "-singlefile", "-jpeg",
              "-scale-to", "1600", str(pdf), str(frame.with_suffix(""))])
    if not frame.is_file() or not frame.stat().st_size:
        raise ValueError(f"第 {page} 页无法生成画面")


def page_thumbnail(settings, file, page, *, large=False):
    if not supports_pages(file) or not 1 <= page <= PAGE_LIMIT:
        raise ValueError("不支持此页")
    source = indexed_source_path(settings, file)
    size = 1600 if large else settings.thumbnail_size
    key = hashlib.sha256(f"design-v2:{source}:{file['mtime_ns']}:{file['size']}:{page}:{size}".encode()).hexdigest()
    target = settings.cache_dir / "thumbnails" / key[:2] / f"{key}.jpg"
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            rendered = Path(tmp) / "page.jpg"
            render_page(document_pdf(settings, source), page, rendered)
            if size < 1600:
                with Image.open(rendered) as image:
                    image.thumbnail((size, size))
                    image.convert("RGB").save(rendered, quality=86)
            indexed_source_path(settings, file)
            rendered.replace(target)
    return target
