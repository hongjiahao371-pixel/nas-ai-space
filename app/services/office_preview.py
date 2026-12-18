"""Render original Office layouts into a cached PDF using an isolated LibreOffice profile."""
from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from app.config import Settings
from app.services.document_preview import MAX_ARCHIVE_BYTES, OFFICE_EXTENSIONS, LAYOUT_EXTENSIONS, PAGE_SIZE_LIMITS


def office_pdf_path(settings: Settings, source: Path) -> Path:
    info = source.stat()
    renderer = "office-pdf-v1" if source.suffix.lower() in OFFICE_EXTENSIONS else "design-pdf-v1"
    identity = f"{renderer}:{source.resolve()}:{info.st_size}:{info.st_mtime_ns}"
    digest = hashlib.sha256(identity.encode()).hexdigest()
    return settings.cache_dir / "office-previews" / digest[:2] / (digest + ".pdf")


def render_office_pdf(settings: Settings, source: Path, cancelled=lambda: False) -> Path:
    if source.suffix.lower() not in LAYOUT_EXTENSIONS or source.stat().st_size > PAGE_SIZE_LIMITS[source.suffix.lower()]:
        raise ValueError("此文件不适合在线转换")
    target = office_pdf_path(settings, source)
    if target.is_file():
        return target
    # A share may start preparing its file while a teammate opens the
    # original. Only one worker should run the converter for that revision.
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.with_suffix(".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if cancelled():
            raise InterruptedError
        if target.is_file():
            return target
        return _render_layout(settings, source, target, cancelled)


def _render_layout(settings: Settings, source: Path, target: Path, cancelled) -> Path:
    if source.suffix.lower() not in OFFICE_EXTENSIONS:
        from app.services.design_documents import render_design_pdf
        return render_design_pdf(source, target, cancelled)
    executable = shutil.which("libreoffice") or shutil.which("soffice")
    if not executable:
        raise RuntimeError("Office 排版预览组件未安装")
    try:
        with ZipFile(source) as archive:
            if len(archive.infolist()) > 5000 or sum(i.file_size for i in archive.infolist()) > 128 * 1024 * 1024:
                raise ValueError("Office 解压内容超过预览限制")
    except BadZipFile as exc:
        raise ValueError("无法读取 Office 文件") from exc
    with tempfile.TemporaryDirectory(prefix=".render-", dir=target.parent) as directory:
        stage = Path(directory)
        profile = stage / "profile"
        user = profile / "user"
        user.mkdir(parents=True)
        (user / "registrymodifications.xcu").write_text(
            '<?xml version="1.0" encoding="UTF-8"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
            '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
            '<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>'
            '<item oor:path="/org.openoffice.Office.Calc/Content/Update">'
            '<prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item>'
            '<item oor:path="/org.openoffice.Office.Writer/Content/Update">'
            '<prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item></oor:items>',
            encoding="utf-8",
        )
        local = stage / ("document" + source.suffix.lower())
        shutil.copyfile(source, local)
        if cancelled():
            raise InterruptedError
        filters = {".docx": "writer_pdf_Export", ".xlsx": "calc_pdf_Export", ".pptx": "impress_pdf_Export"}
        command = [executable, "-env:UserInstallation=" + profile.resolve().as_uri(),
                   "--headless", "--nologo", "--nodefault", "--norestore",
                   "--convert-to", "pdf:" + filters[source.suffix.lower()], "--outdir", str(stage), str(local)]
        with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              env={**os.environ, "SAL_USE_VCLPLUGIN": "svp"}) as process:
            deadline = time.monotonic() + 120
            try:
                while process.poll() is None:
                    if cancelled():
                        raise InterruptedError
                    if time.monotonic() > deadline:
                        raise TimeoutError("Office 排版预览生成超时")
                    time.sleep(.1)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
        output = stage / "document.pdf"
        if process.returncode or not output.is_file() or output.stat().st_size > MAX_ARCHIVE_BYTES:
            raise RuntimeError("无法生成 Office 排版预览，请检查原文件")
        with output.open("rb") as file:
            if file.read(5) != b"%PDF-":
                raise RuntimeError("Office 预览格式无效")
        if cancelled():
            raise InterruptedError
        if office_pdf_path(settings, source) != target:
            raise ValueError("生成预览期间源文件发生变化，请重新打开")
        output.replace(target)
    return target
