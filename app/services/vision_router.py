"""Bounded local recognition. Pixel data goes to Tesseract via stdin only.

Text read from an image is evidence, never part of a model instruction. Use a
single local OCR pass for routine work, plus at most one targeted resampling
pass. On ambiguity retain the original frame for the vision model.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from statistics import mean

from PIL import Image, ImageOps

_OCR_LANE = threading.BoundedSemaphore(1)
_CODE = re.compile(r"编号|单号|型号|序列号|货号|编码|条码|料号|产品代码|\b(?:sku|serial|code|model)\b", re.I)
_TIME = re.compile(r"时间|时刻|几点|\btime\b", re.I)
_PRICE = re.compile(r"价格|金额|价钱|多少钱|单价|总价|\b(?:amount|price|total)\b", re.I)
_TEXT = re.compile(r"抄录|转写|提取(?:图中|所有|全部)?(?:文字|文本)|识别文字|逐字|文字内容|\b(?:ocr|transcribe)\b", re.I)
_COMPLEX = re.compile(r"比较|哪[个些]|是否|翻译|转换|解释|总结|分析|为什么|分别|计算|相加|相差|大写金额|日期和|日期及|JSON|Markdown", re.I)
_NOT_TRANSCRIPTION = re.compile(
    r"什么色|颜色|色彩|字体|字号|印刷|材质|位置|在哪里|在哪儿|有没有|能否|怎么|为何|"
    r"\b(?:colou?r|font|where|why|how many|compare|translate)\b", re.I)
_COLOR = re.compile(r"主色|主要(?:是什么|的)?颜色|背景(?:是)?什么颜色|底色|主体颜色|背景色|纯色|dominant colou?r", re.I)
_SCREEN_NAME = re.compile(r"^(?:screenshot|screen[-_ ]|截屏|截图|屏幕快照)", re.I)
_DOCUMENT_NAME = re.compile(r"^(?:scan|document|receipt|invoice|发票|扫描|票据)", re.I)
_CJK = r"\u3400-\u9fff"
_Box = tuple[int, int, int, int]


@dataclass
class Plan:
    kind: str
    engine: str = "vision"
    answer: str = ""
    crop: Image.Image | None = None
    second_pass: bool = False
    focused: bool = False
    ocr_text: str = ""

    def info(self) -> dict:
        return {"kind": self.kind, "engine": self.engine,
                "second_pass": self.second_pass, "focused": self.focused}


@dataclass
class _Cell:
    box: _Box
    text: str = ""
    confidence: float = 0


def _plain_color(image: Image.Image) -> str:
    # Only truly uniform frames; a dominant background is not a subject.
    ranges = image.getextrema()
    if len(ranges) != 3 or any(hi - lo > 2 for lo, hi in ranges):
        return ""
    rgb = tuple(lo for lo, _ in ranges)
    palette = {
        "红色": (255, 0, 0), "绿色": (0, 255, 0), "蓝色": (0, 0, 255),
        "黄色": (255, 255, 0), "青色": (0, 255, 255), "洋红色": (255, 0, 255),
        "橙色": (255, 165, 0), "紫色": (128, 0, 128), "粉色": (255, 192, 203),
        "白色": (255, 255, 255), "黑色": (0, 0, 0), "灰色": (128, 128, 128),
    }
    for color, sample in palette.items():
        if max(abs(a - b) for a, b in zip(rgb, sample)) <= 24:
            return color
    strongest = max(rgb)
    if strongest > 90 and sum(rgb) - strongest < strongest * .25:
        return ("红色", "绿色", "蓝色")[rgb.index(strongest)]
    return ""


def _profile(image: Image.Image, name: str) -> str:
    if _SCREEN_NAME.match(name):
        return "screenshot"
    if _DOCUMENT_NAME.match(name):
        return "document"
    if re.match(r"^(?:product|sku|商品|产品)", name, re.I):
        return "product"
    sample = image.resize((96, 96), Image.Resampling.BOX).convert("L")
    counts = sample.histogram()
    pale = sum(counts[235:]) / (96 * 96)
    if .35 < pale < .91:
        corners = [sample.getpixel((x, y)) for x in (2, 93) for y in (2, 93)]
        if min(corners) > 235 and sum(counts[:200]) > 1100:
            return "product"
    if pale > .84 and image.height > image.width:
        return "document"
    if max(sum(counts[i:i + 12]) for i in range(0, 256, 8)) > 96 * 96 * .46:
        return "screenshot"
    return "photo"


def _regions(gray: Image.Image) -> list[list[_Cell]]:
    # Group neighboring strokes, remove grid lines, and join cells by their
    # vertical centers, never by a fixed row count or screen coordinates.
    import cv2
    import numpy as np
    pixels = np.asarray(gray)
    mask = cv2.adaptiveThreshold(pixels, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                 cv2.THRESH_BINARY_INV, 25, 17)
    for kernel in ((60, 1), (1, 36)):
        lines = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones(kernel, np.uint8))
        mask = cv2.subtract(mask, lines)
    merged = cv2.dilate(mask, np.ones((3, 13), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(merged)
    if len(stats) > 1600:
        return []
    boxes = []
    for x, y, w, h, _ in stats[1:]:
        if not (6 <= h <= 140 and 16 <= w and w >= h * .6):
            continue
        dx, dy, cw, ch = cv2.boundingRect(mask[y:y+h, x:x+w])
        # Faint corners left by rounded table borders can be misread as
        # characters and change adjacent OCR line segmentation.
        if max(cw, ch) <= 10 and pixels[y:y+h, x:x+w].min() >= 160:
            continue
        if ch >= 4 and cw >= 3:
            boxes.append((int(x + dx), int(y + dy), int(x + dx + cw), int(y + dy + ch)))
    if len(boxes) > 160:
        return []
    rows: list[list[_Cell]] = []
    for box in sorted(boxes, key=lambda b: b[1] + b[3]):
        # Labels and values may have different type sizes. The taller cell
        # need not have its center inside the shorter one.
        previous = rows[-1][0].box if rows else box
        overlap = min(box[3], previous[3]) - max(box[1], previous[1])
        if not rows or overlap < .35 * min(previous[3] - previous[1], box[3] - box[1]):
            rows.append([])
        rows[-1].append(_Cell(box))
    for row in rows:
        row.sort(key=lambda cell: cell.box[0])
    return rows


def _run_ocr(image: Image.Image, *, single: bool, english: bool) -> list[tuple[int, str, float]]:
    buf = io.BytesIO()
    image.save(buf, "PPM")
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "eng" if english else "eng+chi_sim",
         "--psm", "7" if single else "6", "-c", "tessedit_create_tsv=1"],
        input=buf.getvalue(), capture_output=True, check=True, timeout=6,
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
    )
    words = []
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split("\t", 11)
        if len(parts) == 12 and parts[0] == "5" and parts[11].strip():
            words.append((int(parts[7]) + int(parts[9]) // 2, parts[11].strip(), float(parts[10])))
    return words


def _read(gray: Image.Image, cells: list[_Cell], height: int, english: bool = False) -> None:
    # Normalize each text region, so neighboring large labels don't cause a
    # tiny serial number to disappear. One invocation handles the whole page.
    strips = []
    bottom = 0
    width = 0
    for cell in cells:
        x, y, r, b = cell.box
        pad = min(6, max(2, (b-y) // 4))
        crop = gray.crop((max(0, x-pad), max(0, y-pad), min(gray.width, r+pad), min(gray.height, b+pad)))
        scale = min(4, height / (b-y), 1600 / crop.width)
        strip = ImageOps.autocontrast(crop.resize(
            (max(1, round(crop.width * scale)), max(1, round(crop.height * scale))), Image.Resampling.LANCZOS))
        bottom += strip.height + 16
        width = max(width, strip.width + 32)
        if bottom * width > 4_000_000 or bottom > 8000:
            raise ValueError("OCR work budget exceeded")
        strips.append((strip, bottom))
    sheet = Image.new("L", (width, bottom), 255)
    for strip, edge in strips:
        sheet.paste(strip, (16, edge - strip.height - 8))
    words = _run_ocr(sheet, single=len(cells) == 1, english=english)
    start = 0
    for cell, (_, edge) in zip(cells, strips):
        found = [(word, score) for y, word, score in words if start <= y < edge]
        if found:
            text = " ".join(word for word, _ in found)
            cell.text = re.sub(rf"(?<=[{_CJK}]) +(?=[{_CJK}])", "", text)
            cell.confidence = min(score for _, score in found)
        start = edge


def _field(question: str) -> str:
    if _COMPLEX.search(question) or _NOT_TRANSCRIPTION.search(question):
        return ""
    kinds = [kind for kind, pattern in (("code", _CODE), ("price", _PRICE), ("time", _TIME))
             if pattern.search(question)]
    if len(kinds) == 1:
        return kinds[0]
    return "text" if _TEXT.search(question) and not kinds else ""


def _value(text: str, field: str) -> str:
    text = text.strip()
    if field == "price":
        if re.fullmatch(r"[+-]?\d+(,\d{3})*", text):
            return text
        matches = re.findall(r"(?<![\d.:])(?:[¥￥$€£]\s*)?[+-]?\d[\d,]*\.\d{1,2}(?!\d)|[¥￥$€£]\s*\d[\d,]*(?![.\d])", text)
    elif field == "time":
        matches = re.findall(r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s*[ap]m)?(?!\d)", text, re.I)
    else:
        # A tight run of digits in a printed identifier can acquire an
        # artificial space on enlargement. Never invent punctuation.
        text = re.sub(r"([A-Za-z0-9]+[-_/]\d+)\s+(\d+)(?=$|\s)", r"\1\2", text)
        matches = re.findall(r"(?<![\w-])[a-zA-Z0-9][a-zA-Z0-9_./-]{2,}(?![\w-])", text, re.ASCII)
        matches = [s for s in matches if s.isdigit() or (re.search(r"[a-z]", s, re.I) and re.search(r"\d", s))]
    return matches[0] if len(matches) == 1 else ""


def _target(rows: list[list[_Cell]], question: str, field: str) -> _Cell | None:
    """Resolve only an unambiguous label/value pair or a sole matching field."""
    query = question.casefold()
    labeled = []
    for row in rows:
        for i, cell in enumerate(row[:-1]):
            label = cell.text.strip("：: ").casefold()
            pattern = r"\s*".join(re.escape(token) for token in label.split())
            if (2 <= len(label) <= 80 and cell.confidence >= 75
                    and re.search(r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])", query)):
                labeled.append(row[i+1:])
    if len(labeled) > 1:
        return None
    if labeled and len(labeled[0]) == 1:
        return labeled[0][0]
    if labeled:
        candidates = [cell for cell in labeled[0] if _value(cell.text, field)]
        return candidates[0] if len(candidates) == 1 else None
    if (re.search(r"[a-zA-Z]+\s*\d|第.+行|对应|不存在", question)
            or re.search(r"[A-Z]{2,}\s*(?:的|对应|这一|这行)", question)):
        return None
    # A unique number is not necessarily the requested field. For instance,
    # never answer an amount question with the only SKU on a product sheet.
    # Retain the shortcut for isolated values, including a label and value
    # detected in the same region. A table needs an actual label match.
    if len(rows) != 1 or len(rows[0]) != 1:
        return None
    cell = rows[0][0]
    value = _value(cell.text, field)
    if not value:
        return None
    text = re.sub(r"\s+", "", cell.text).casefold()
    token = re.sub(r"\s+", "", value).casefold()
    if not text.endswith(token):
        return None
    prefix = text[:-len(token)].strip("：:")
    if prefix and (len(prefix) < 2 or prefix not in re.sub(r"\s+", "", query)):
        return None
    return cell


def _focus(gray: Image.Image, cell: _Cell) -> Image.Image:
    x, y, r, b = cell.box
    pad = max(8, b-y)
    crop = gray.crop((max(0, x-pad), max(0, y-pad), min(gray.width, r+pad), min(gray.height, b+pad)))
    scale = min(10, 1280 / crop.width, 200 / crop.height)
    return crop.resize((round(crop.width*scale), round(crop.height*scale)), Image.Resampling.LANCZOS).convert("RGB")


def _answer_field(plan: Plan, gray: Image.Image, rows: list[list[_Cell]], question: str, field: str) -> Plan:
    cell = _target(rows, question, field)
    if not cell:
        uncertain = [c for row in rows for c in row[:-1] if c.confidence < 75]
        if uncertain and len(uncertain) <= 20:
            plan.second_pass = True
            _read(gray, uncertain, 30)
            cell = _target(rows, question, field)
    if not cell:
        return plan
    plan.focused = True
    value = _value(cell.text, field)
    reliable = value and cell.confidence >= 80 and cell.box[3] - cell.box[1] >= 8
    if plan.second_pass and not reliable:
        plan.crop = _focus(gray, cell)
        return plan
    if not reliable:
        plan.second_pass = True
        retry = _Cell(cell.box)
        _read(gray, [retry], 15 if cell.box[3] - cell.box[1] < 8 else 28, english=field == "code")
        candidate = _value(retry.text, field)
        agreed = candidate and candidate == value and max(retry.confidence, cell.confidence) >= 30
        if not agreed and not (not value and candidate and retry.confidence >= 88):
            plan.crop = _focus(gray, cell)
            return plan
        value = candidate
    if field == "price" and re.search(r"只[要回返输].*数字|不[带含要].*(?:符号|单位)|去掉货币", question):
        value = re.sub(r"[¥￥$€£,\s]", "", value)
    plan.engine = "tesseract"
    plan.answer = value
    return plan


def recognize(image: Image.Image, *, question: str = "", name: str = "", page: bool = False) -> Plan:
    """Return an exact local answer, a focused crop, or a normal vision plan."""
    if not page and (not question or (_COLOR.search(question) and not _COMPLEX.search(question) and not _field(question)
                                      and not re.search(r"RGB|HEX|色值|色号|英文|代码|对象|人物", question, re.I))):
        color = _plain_color(image)
        if color:
            return Plan("solid", "pixels", color if question else f"纯{color}画面。")
    kind = "document" if page else _profile(image, name)
    plan = Plan(kind)
    field = _field(question) if question else ""
    if (question and not field) or (not question and kind == "photo") or min(image.size) < 20:
        return plan
    if not shutil.which("tesseract") or not _OCR_LANE.acquire(timeout=1):
        return plan
    try:
        gray = image.convert("L")
        gray.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
        if gray.resize((1, 1)).getpixel((0, 0)) < 110:
            gray = ImageOps.invert(gray)
        rows = _regions(gray)
        if not rows:
            if ((kind == "screenshot" and not _SCREEN_NAME.match(name))
                    or (kind == "document" and not page and not _DOCUMENT_NAME.match(name))):
                plan.kind = "photo"
            return plan
        cells = [cell for row in rows for cell in row]
        _read(gray, cells, 22 if field == "code" else 23)
        if field in {"code", "price", "time"}:
            return _answer_field(plan, gray, rows, question, field)
        doubtful = [c for c in cells if c.confidence < 70 or c.box[3] - c.box[1] < 8]
        if doubtful and len(doubtful) <= 24:
            plan.second_pass = True
            rerun = [_Cell(c.box) for c in doubtful]
            _read(gray, rerun, 18)
            for a, b in zip(doubtful, rerun):
                if b.confidence > a.confidence:
                    a.text, a.confidence = b.text, b.confidence
        readable = [cell for cell in cells if cell.confidence >= 65 and cell.text]
        if not readable:
            return plan
        text = "\n".join("  ".join(c.text for c in row if c.confidence >= 65) for row in rows).strip()
        if not text:
            return plan
        plan.ocr_text = text[:4000]
        confident = len(readable) == len(cells) and mean(c.confidence for c in readable) >= 83
        if confident and not (page or question):
            # A screenshot may contain a photo or a diagram. If much of the
            # frame is still occupied after removing text, keep the visual
            # description and append OCR separately.
            residual = gray.copy()
            for c in cells:
                residual.paste(255, c.box)
            confident = sum(residual.histogram()[:205]) < .08 * gray.width * gray.height
        if confident and (field == "text" or page or (kind in {"document", "screenshot"} and len(rows) >= 3)):
            plan.engine = "tesseract"
            if page or question:
                plan.answer = text[:16000 if page else 4000]
            else:
                plan.answer = ("文档" if kind == "document" else "屏幕截图") + "，可见文字：" + text[:340]
        elif kind == "photo" and len(rows) >= 3:
            plan.kind = "screenshot"
        return plan
    except (OSError, ImportError, subprocess.SubprocessError, ValueError, OverflowError):
        # OCR may be unavailable in a legacy or offline image.
        return plan
    finally:
        _OCR_LANE.release()
