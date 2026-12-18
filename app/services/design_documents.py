"""Local, bounded page previews. Original design files are never modified."""
from __future__ import annotations

import io
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path, PurePosixPath
from zipfile import ZipFile, ZIP_DEFLATED

from lxml import etree
from PIL import Image
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from app.services.document_preview import MAX_DESIGN_BYTES

# Bound intermediate XML separately from the size of the original artwork.
MAX_BYTES = 64 * 1024 * 1024
MAX_PAGES = 500


def safe_xml(data: bytes):
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("设计文档 XML 超出预览限制")
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    if root.getroottree().docinfo.doctype:
        raise ValueError("设计文档包含不支持的 XML 声明")
    return root


def _run(command, stage: Path, cancelled, stdout=None, seconds=120, *, max_output_bytes=MAX_BYTES):
    # Do not forward NAS credentials, model keys or user Python startup settings.
    environment = {key: os.environ[key] for key in ("PATH", "LANG", "LD_LIBRARY_PATH") if key in os.environ}
    environment.update(QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=str(stage / "config"),
                       XDG_CACHE_HOME=str(stage / "cache"), XDG_RUNTIME_DIR=str(stage / "runtime"),
                       XDG_DATA_HOME=str(stage / "data"), TMPDIR=str(stage / "tmp"),
                       OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2")
    (stage / "runtime").mkdir(mode=0o700, exist_ok=True)
    (stage / "config").mkdir(mode=0o700, exist_ok=True)
    (stage / "cache").mkdir(mode=0o700, exist_ok=True)
    (stage / "data").mkdir(mode=0o700, exist_ok=True)
    (stage / "tmp").mkdir(mode=0o700, exist_ok=True)
    limiter = shutil.which("prlimit")
    if limiter:
        command = [limiter, "--as=2147483648", "--cpu=120", f"--fsize={max_output_bytes}", "--", *command]
    with subprocess.Popen(command, cwd=stage, env=environment, start_new_session=True,
                          stdin=subprocess.DEVNULL, stdout=stdout or subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as process:
        deadline = time.monotonic() + seconds
        try:
            while process.poll() is None:
                if cancelled():
                    raise InterruptedError("预览任务已取消")
                if time.monotonic() > deadline:
                    raise TimeoutError("设计文档预览超时，请简化文件后重试")
                if any(p.stat().st_size > max_output_bytes for p in stage.glob("preview.*")):
                    raise ValueError("设计文档预览超出大小限制")
                time.sleep(.1)
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    # On macOS the whole group can exit between poll and killpg.
                    # Reap that child without masking an interruption or timeout.
                    if process.poll() is None:
                        process.kill()
                process.wait(timeout=5)
        if process.returncode:
            raise ValueError("设计文档无法转换，请检查文件是否完整")


def _images_pdf(images, output: Path, cancelled):
    canvas = Canvas(str(output), pageCompression=1)
    count = 0
    for raw in images:
        if cancelled():
            raise InterruptedError("预览任务已取消")
        count += 1
        if count > MAX_PAGES:
            raise ValueError("设计文档超过 500 页预览限制")
        with Image.open(io.BytesIO(raw)) as image:
            if image.width * image.height > 20_000_000:
                raise ValueError("设计预览图片过大")
            image.load()
            image.thumbnail((2400, 2400))
            rgb = image.convert("RGB")
            width, height = rgb.size
            canvas.setPageSize((width, height))
            canvas.drawImage(ImageReader(rgb), 0, 0, width, height)
            canvas.showPage()
    if not count:
        raise ValueError("文件中没有保存可显示的页面预览")
    canvas.save()


def _normalize_idml_pages(documents):
    """Scribus expects centered single-page spreads, unlike some IDML writers."""
    spreads = [n for root in documents.values() for n in root.iter()
               if isinstance(n.tag, str) and etree.QName(n).localname in {"Spread", "MasterSpread"}]
    preference = next((n for root in documents.values() for n in root.iter()
                       if isinstance(n.tag, str) and etree.QName(n).localname == "DocumentPreference"), None)
    if preference is not None and preference.get("FacingPages") == "true":
        return
    for spread in spreads:
        pages = spread.findall("Page")
        if len(pages) != 1:
            continue
        page = pages[0]
        bounds = [float(n) for n in page.get("GeometricBounds", "").split()]
        matrix = [float(n) for n in page.get("ItemTransform", "1 0 0 1 0 0").split()]
        if len(bounds) != 4 or len(matrix) != 6 or not all(math.isfinite(n) for n in bounds + matrix):
            raise ValueError("IDML 页面尺寸无效")
        top, left, bottom, right = bounds
        width, height = right - left, bottom - top
        if not 0 < width <= 20000 or not 0 < height <= 20000 or matrix[:4] != [1, 0, 0, 1]:
            raise ValueError("IDML 页面尺寸或变换不适合预览，请使用 PDF")
        if preference is None:
            root = documents.get("Resources/Preferences.xml")
            if root is None:
                raise ValueError("IDML 缺少页面设置")
            preference = etree.SubElement(root, "DocumentPreference", PageWidth=str(width), PageHeight=str(height), FacingPages="false")
        dx, dy = -width / 2 - left - matrix[4], -height / 2 - top - matrix[5]
        for item in spread:
            if item.tag not in {"Rectangle", "Oval", "GraphicLine", "Polygon", "TextFrame", "Group", "Button"}:
                continue
            transform = [float(n) for n in item.get("ItemTransform", "1 0 0 1 0 0").split()]
            if len(transform) != 6 or not all(math.isfinite(n) for n in transform):
                raise ValueError("IDML 对象位置无效")
            transform[4] += dx
            transform[5] += dy
            item.set("ItemTransform", " ".join(map(str, transform)))


def sanitize_idml(source: Path, target: Path, font_names=None):
    """Copy package XML only. Never resolve host files or remote linked graphics."""
    with ZipFile(source) as archive, ZipFile(target, "w", ZIP_DEFLATED) as clean:
        infos = archive.infolist()
        if (len(infos) > 5000 or sum(i.file_size for i in infos) > 2 * MAX_DESIGN_BYTES
                or sum(i.file_size for i in infos if i.filename.lower().endswith(".xml")) > 128 * 1024 * 1024):
            raise ValueError("IDML 解压内容超过预览限制")
        if len({i.filename for i in infos}) != len(infos) or "designmap.xml" not in archive.namelist():
            raise ValueError("IDML 包结构无效")
        pages, masters, documents = 0, 0, {}
        for info in infos:
            path = PurePosixPath(info.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in info.filename:
                raise ValueError("IDML 包包含无效路径")
            if info.filename == "mimetype":
                clean.writestr(info.filename, "application/vnd.adobe.indesign-idml-package")
                continue
            if not info.filename.lower().endswith(".xml"):
                continue
            if info.file_size > 8 * 1024 * 1024:
                raise ValueError("IDML XML 超出预览限制")
            root = safe_xml(archive.read(info))
            for node in list(root.iter()):
                if not isinstance(node.tag, str):
                    continue
                name = etree.QName(node).localname
                if name == "Page":
                    if path.parts[0] == "MasterSpreads":
                        masters += 1
                    else:
                        pages += 1
                    if pages > MAX_PAGES or masters > MAX_PAGES:
                        raise ValueError("IDML 超过 500 页预览限制")
                if name in {"Link", "Movie", "Sound", "HTMLItem", "Script", "ScriptPreference"}:
                    parent = node.getparent()
                    if parent is not None:
                        parent.remove(node)
                    continue
                if name == "Font" and font_names is not None and node.get("PostScriptName") not in font_names:
                    # Prevent Scribus's modal missing-font dialog in headless runs.
                    fallback = next((n for n in ("WenQuanYiZenHei", "DejaVuSans", "NimbusSans-Regular") if n in font_names), None)
                    if fallback:
                        node.set("PostScriptName", fallback)
                    elif node.getparent() is not None:
                        node.getparent().remove(node)
                for key, value in list(node.attrib.items()):
                    local = etree.QName(key).localname.lower()
                    if local == "src":
                        ref = PurePosixPath(value)
                        if ref.is_absolute() or ".." in ref.parts or ":" in value or "\\" in value or value not in archive.namelist():
                            raise ValueError("IDML 包引用无效")
                    elif any(word in local for word in ("uri", "url", "filepath")) or local.startswith("script"):
                        del node.attrib[key]
            documents[info.filename] = root
        _normalize_idml_pages(documents)
        for name, root in documents.items():
            clean.writestr(name, etree.tostring(root, xml_declaration=True, encoding="UTF-8"))


def render_design_pdf(source: Path, target: Path, cancelled=lambda: False) -> Path:
    revision = (source.stat().st_size, source.stat().st_mtime_ns)
    if revision[0] > MAX_DESIGN_BYTES:
        raise ValueError("设计文档超过 256 MB 预览限制")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".design-", dir=target.parent) as directory:
        stage = Path(directory)
        output = stage / "preview.pdf"
        if cancelled():
            raise InterruptedError("预览任务已取消")
        if source.suffix.lower() == ".cdr":
            executable = shutil.which("cdr2xhtml")
            if not executable:
                raise RuntimeError("CorelDRAW 预览组件未安装")
            local = stage / "source.cdr"
            shutil.copyfile(source, local)
            with (stage / "preview.xhtml").open("wb") as file:
                _run([executable, str(local)], stage, cancelled, stdout=file)
            # libcdr emits an XHTML doctype. It is not user XML, but still parse
            # without entity expansion, DTD loading or network access.
            data = (stage / "preview.xhtml").read_bytes()
            if len(data) > MAX_BYTES:
                raise ValueError("CorelDRAW 预览超出限制")
            root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
            svgs = root.findall(".//{http://www.w3.org/2000/svg}svg")
            if not 0 < len(svgs) <= MAX_PAGES:
                raise ValueError("CorelDRAW 文件没有可显示页面，或超过 500 页")
            import resvg_py
            def images():
                for svg in svgs:
                    for node in svg.iter():
                        for key, value in node.attrib.items():
                            if key.rsplit("}", 1)[-1] == "href" and not (value.startswith("#") or re.match(r"data:image/(png|jpeg|webp);base64,", value)):
                                raise ValueError("CorelDRAW 预览不加载外部图片")
                    box = [float(n) for n in re.split(r"[ ,]+", svg.get("viewBox", "").strip())]
                    if len(box) != 4 or not all(math.isfinite(n) for n in box) or not 0 < box[2] <= 100000 or not 0 < box[3] <= 100000:
                        raise ValueError("CorelDRAW 页面尺寸无效")
                    # libcdr uses physical inch units; normalize to the viewBox
                    # before rasterizing, preserving the exact aspect ratio.
                    svg.set("width", str(box[2]))
                    svg.set("height", str(box[3]))
                    markup = etree.tostring(svg).decode()
                    width = max(1, round(2000 * min(1, box[2] / box[3])))
                    yield resvg_py.svg_to_bytes(svg_string=markup, width=width, background="#ffffff")
            _images_pdf(images(), output, cancelled)
        elif source.suffix.lower() in {".idml", ".indd"}:
            executable = shutil.which("scribus")
            if not executable:
                raise RuntimeError("IDML 排版预览组件未安装")
            local = stage / "source.idml"
            idml_source = source
            if source.suffix.lower() == ".indd":
                with source.open("rb") as file:
                    if file.read(16) != bytes.fromhex("0606edf5d81d46e5bd31efe7fe74b71d"):
                        raise ValueError("不是有效的 InDesign 文档")
                converter = shutil.which("nas-ai-indd")
                if not converter:
                    raise RuntimeError("INDD 预览组件未安装，请使用 IDML 或 PDF")
                original = stage / "source.indd"
                shutil.copyfile(source, original)
                idml_source = stage / "preview.idml"
                _run([converter, "convert", str(original), str(idml_source)], stage, cancelled, max_output_bytes=MAX_DESIGN_BYTES)
            fonts_file = stage / "preview.fonts"
            with fonts_file.open("wb") as handle:
                _run(["fc-list", "--format", "%{postscriptname}\\n"], stage, cancelled, stdout=handle, seconds=10)
            fonts = set(fonts_file.read_text().splitlines())
            sanitize_idml(idml_source, local, fonts)
            script = Path(__file__).with_name("scribus_preview.py")
            _run([executable, "-platform", "offscreen", "-g", "-ns", "--prefs", str(stage / "config"),
                  "-py", str(script), str(local), str(output)], stage, cancelled, max_output_bytes=MAX_DESIGN_BYTES)
        else:
            raise ValueError("不支持的设计文档格式")
        if not output.is_file() or output.stat().st_size > MAX_DESIGN_BYTES:
            raise ValueError("设计文档无法生成预览")
        with output.open("rb") as stream:
            pages = len(PdfReader(stream).pages)
        if not 0 < pages <= MAX_PAGES:
            raise ValueError("设计文档预览页数无效")
        if cancelled():
            raise InterruptedError("预览任务已取消")
        if revision != (source.stat().st_size, source.stat().st_mtime_ns):
            raise ValueError("生成预览时原文件发生变化，请重新打开")
        output.replace(target)
    return target
