"""Bounded visual pages for local search. Only index supported page layouts."""
from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

from PIL import Image
from pypdf import PdfReader

from app.services.document_preview import DESIGN_DOCUMENT_EXTENSIONS, MAX_ARCHIVE_BYTES
from app.services.extractors import _render_pdf_page
from app.services.office_preview import render_office_pdf
from app.services.scanner import indexed_source_path

PAGE_LIMIT = 6
PAGE_FORMATS = frozenset({".pdf", *DESIGN_DOCUMENT_EXTENSIONS})
# Use the same eligibility predicate in the index worker and its progress counters.
_PAGE_TEST = " OR ".join(f"lower(f.name) LIKE '%{ext}'" for ext in sorted(PAGE_FORMATS))
MEDIA_SQL = f"""(f.kind IN ('image','video','audio') OR
    (f.kind='document' AND f.size<={MAX_ARCHIVE_BYTES} AND ({_PAGE_TEST})))"""


def supports_pages(file):
    return (file["kind"] == "document" and file["size"] <= MAX_ARCHIVE_BYTES
            and Path(file["name"]).suffix.lower() in PAGE_FORMATS)


def document_pdf(settings, source):
    if source.suffix.lower() not in PAGE_FORMATS or source.stat().st_size > MAX_ARCHIVE_BYTES:
        raise ValueError("仅支持不超过 64 MB 的 PDF、CDR、IDML 和 INDD")
    return source if source.suffix.lower() == ".pdf" else render_office_pdf(settings, source)


def visual_pages(settings, source, temporary):
    pdf = document_pdf(settings, source)
    with pdf.open("rb") as stream:
        document = PdfReader(stream)
        if document.is_encrypted:
            raise ValueError("无法索引加密文档画面")
        total = len(document.pages)
    if not total:
        raise ValueError("文档没有可预览页面")
    # Use one temporary image at a time. Never reuse a failed conversion's output.
    for page in range(1, min(total, PAGE_LIMIT) + 1):
        frame = temporary / f"page-{page}.jpg"
        if not _render_pdf_page(pdf, page, frame):
            raise ValueError(f"第 {page} 页无法生成画面")
        yield page, frame, total


def page_thumbnail(settings, file, page):
    if not supports_pages(file) or not 1 <= page <= PAGE_LIMIT:
        raise ValueError("不支持此页")
    source = indexed_source_path(settings, file)
    key = hashlib.sha256(f"design-v1:{source}:{file['mtime_ns']}:{file['size']}:{page}".encode()).hexdigest()
    target = settings.cache_dir / "thumbnails" / key[:2] / f"{key}.jpg"
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            rendered = Path(tmp) / "page.jpg"
            if not _render_pdf_page(document_pdf(settings, source), page, rendered):
                raise ValueError("无法读取文档页")
            with Image.open(rendered) as image:
                image.thumbnail((settings.thumbnail_size, settings.thumbnail_size))
                image.convert("RGB").save(rendered, quality=86)
            indexed_source_path(settings, file)
            rendered.replace(target)
    return target
