"""Bounded, read-only previews for Office files and source text."""
from __future__ import annotations

import codecs
import re
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from lxml import etree

from app.services.scanner import is_text_source

MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_DESIGN_BYTES = 256 * 1024 * 1024
MAX_PDF_BYTES = 1024 * 1024 * 1024
MAX_XML_BYTES = 8 * 1024 * 1024
MAX_TEXT_BYTES = 96 * 1024
MAX_SLIDES = 20
MAX_SHEETS = 8
MAX_ROWS = 50
MAX_COLUMNS = 20
MAX_CELL_CHARS = 400

OFFICE_EXTENSIONS = {".docx", ".pptx", ".xlsx"}
DESIGN_DOCUMENT_EXTENSIONS = {".cdr", ".idml", ".indd"}
LAYOUT_EXTENSIONS = OFFICE_EXTENSIONS | DESIGN_DOCUMENT_EXTENSIONS


PAGE_SIZE_LIMITS = {".pdf": MAX_PDF_BYTES, **dict.fromkeys(DESIGN_DOCUMENT_EXTENSIONS, MAX_DESIGN_BYTES),
                    **dict.fromkeys(OFFICE_EXTENSIONS, MAX_ARCHIVE_BYTES)}


def supports_document_preview(path: Path, kind: str) -> bool:
    extension = path.suffix.lower()
    return extension in LAYOUT_EXTENSIONS or is_text_source(extension, kind)


def _xml(archive: ZipFile, name: str, budget: list[int]):
    info = archive.getinfo(name)
    if info.file_size > budget[0]:
        raise ValueError("Office 文件超出预览大小")
    budget[0] -= info.file_size
    with archive.open(info) as member:
        data = member.read(info.file_size + 1)
    if len(data) != info.file_size:
        raise ValueError("Office 内容长度不一致")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, recover=False)
    root = etree.fromstring(data, parser=parser)
    if root.getroottree().docinfo.doctype:
        raise ValueError("Office 内容含不支持的文档类型声明")
    return root


def _paragraphs(root, query: str, separator: str) -> str:
    return "\n".join(
        separator.join(paragraph.xpath(".//*[local-name()='t']/text()")).strip()
        for paragraph in root.xpath(query)
    ).strip()


def _slide_sections(archive: ZipFile, budget: list[int]) -> tuple[list[dict], bool]:
    presentation = _xml(archive, "ppt/presentation.xml", budget)
    targets = _relationships(archive, "ppt", "presentation.xml", "slide", r"slides/slide[0-9]+\.xml", budget)
    slides = [target for node in presentation.xpath("//*[local-name()='sldIdLst']/*[local-name()='sldId']")
              if (target := targets.get(_relationship_id(node)))]
    sections = []
    for number, name in enumerate(slides[:MAX_SLIDES], 1):
        contents = _xml(archive, name, budget)
        sections.append({"label": f"第 {number} 页", "text": _paragraphs(contents, "//*[local-name()='p']", "")})
    return sections, len(slides) > MAX_SLIDES


def _relationship_id(node) -> str:
    return next((value for key, value in node.attrib.items() if key.endswith("}id")), "")


def _relationships(
    archive: ZipFile, folder: str, manifest: str, kind: str, target_pattern: str, budget: list[int],
) -> dict[str, str]:
    relationships = _xml(archive, f"{folder}/_rels/{manifest}.rels", budget)
    targets = {}
    for node in relationships:
        target = (node.get("Target") or "").removeprefix("/").removeprefix(folder + "/")
        if (node.get("TargetMode") != "External" and str(node.get("Type", "")).endswith("/" + kind)
                and re.fullmatch(target_pattern, target)):
            targets[node.get("Id")] = f"{folder}/{target}"
    return targets


def _worksheet_list(archive: ZipFile, budget: list[int]) -> list[tuple[str, str]]:
    workbook = _xml(archive, "xl/workbook.xml", budget)
    targets = _relationships(archive, "xl", "workbook.xml", "worksheet", r"worksheets/sheet[0-9]+\.xml", budget)
    sheets = []
    for node in workbook.xpath("//*[local-name()='sheets']/*[local-name()='sheet']"):
        identifier = _relationship_id(node)
        if identifier in targets and node.get("state", "visible") == "visible":
            sheets.append((node.get("name") or "工作表", targets[identifier]))
    return sheets


def _sheet_sections(archive: ZipFile, budget: list[int]) -> tuple[list[dict], bool]:
    shared = []
    if "xl/sharedStrings.xml" in archive.namelist():
        table = _xml(archive, "xl/sharedStrings.xml", budget)
        shared = ["".join(node.xpath(".//*[local-name()='t']/text()")) for node in table]
    sheets = _worksheet_list(archive, budget)
    truncated = len(sheets) > MAX_SHEETS
    sections = []
    for name, target in sheets[:MAX_SHEETS]:
        rows = []
        width = 0
        contents = _xml(archive, target, budget)
        for row in contents.xpath("//*[local-name()='sheetData']/*[local-name()='row']"):
            if len(rows) >= MAX_ROWS:
                truncated = True
                break
            cells: dict[int, str] = {}
            for cell in row:
                match = re.fullmatch(r"([A-Z]{1,3})[0-9]+", cell.get("r") or "")
                if not match:
                    continue
                column = 0
                for letter in match.group(1):
                    column = column * 26 + ord(letter) - ord("A") + 1
                if column > MAX_COLUMNS:
                    truncated = True
                    continue
                values = cell.xpath("./*[local-name()='v']/text()")
                value = values[0] if values else ""
                cell_type = cell.get("t")
                if cell_type == "inlineStr":
                    value = "".join(cell.xpath("./*[local-name()='is']//*[local-name()='t']/text()"))
                elif cell_type == "s":
                    index = int(value) if value.isascii() and value.isdigit() and len(value) < 8 else -1
                    value = shared[index] if 0 <= index < len(shared) else ""
                if len(value) > MAX_CELL_CHARS:
                    value = value[:MAX_CELL_CHARS - 1] + "…"
                if value:
                    cells[column] = value
                    width = max(width, column)
            if cells:
                rows.append({"number": (row.get("r") or str(len(rows) + 1))[:12], "cells": cells})
        if width:
            for row in rows:
                row["cells"] = [row["cells"].get(column, "") for column in range(1, width + 1)]
        sections.append({"label": name, "rows": rows})
    return sections, truncated


def _office_preview(path: Path, extension: str) -> dict:
    budget = [MAX_XML_BYTES]
    try:
        if path.stat().st_size > MAX_ARCHIVE_BYTES:
            return {"state": "too_large"}
        with ZipFile(path) as archive:
            if len(archive.infolist()) > 5000:
                return {"state": "too_large"}
            if extension == ".docx":
                document = _xml(archive, "word/document.xml", budget)
                sections = [{"text": _paragraphs(document, "//*[local-name()='p']", "")}]
                truncated = False
            elif extension == ".pptx":
                sections, truncated = _slide_sections(archive, budget)
            else:
                sections, truncated = _sheet_sections(archive, budget)
    except (BadZipFile, KeyError, ValueError, OSError, RuntimeError, etree.XMLSyntaxError):
        return {"state": "unavailable"}
    limit = MAX_TEXT_BYTES
    for section in sections:
        if "text" in section:
            value = section["text"]
            section["text"] = value[:limit]
            truncated |= len(value) > limit
            limit -= len(section["text"])
        else:
            kept = []
            for row in section["rows"]:
                limit -= sum(len(cell) + 1 for cell in row["cells"])
                if limit < 0:
                    truncated = True
                    break
                kept.append(row)
            section["rows"] = kept
            limit = max(0, limit)
    return {"state": "ready", "format": extension[1:], "sections": sections, "truncated": truncated}


def document_preview(path: Path) -> dict:
    extension = path.suffix.lower()
    if extension in DESIGN_DOCUMENT_EXTENSIONS:
        return {"state": "unavailable"}
    if extension in OFFICE_EXTENSIONS:
        return _office_preview(path, extension)
    try:
        with path.open("rb") as file:
            data = file.read(MAX_TEXT_BYTES + 1)
    except OSError:
        return {"state": "unavailable"}
    clipped = data[:MAX_TEXT_BYTES]
    truncated = len(data) > MAX_TEXT_BYTES
    encoding = "utf-16" if clipped.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else "utf-8-sig"
    try:
        text = codecs.getincrementaldecoder(encoding)().decode(clipped, final=not truncated)
    except UnicodeDecodeError:
        fallback = "gb18030" if encoding == "utf-8-sig" else encoding
        text = codecs.getincrementaldecoder(fallback)(errors="replace").decode(clipped, final=not truncated)
    return {"state": "ready", "format": "text", "sections": [{"text": text}], "truncated": truncated}
