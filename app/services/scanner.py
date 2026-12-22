from __future__ import annotations

import codecs
import mimetypes
import os
import uuid
from pathlib import Path
from typing import Any, Callable

from app.config import Settings, mount_path
from app.database import Database


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".avif", ".raw", ".dng", ".cr2", ".cr3", ".nef", ".arw", ".psd", ".psb", ".ai", ".eps", ".ttf", ".otf", ".ttc"}
SVG_EXTENSIONS = {".svg", ".svgz"}
RAW_IMAGE_EXTENSIONS = {
    ".raw", ".dng", ".crw", ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".orf",
    ".raf", ".rw2", ".pef", ".ptx", ".x3f", ".dcr", ".k25", ".kdc", ".mef", ".mos", ".3fr",
    ".fff", ".erf", ".cap", ".iiq", ".eip", ".gpr", ".j6i", ".pxn", ".qtk", ".mdc", ".dc2",
    ".dcs", ".kc2", ".mrw", ".rwl", ".srw",
}
IMAGE_EXTENSIONS.update(SVG_EXTENSIONS | RAW_IMAGE_EXTENSIONS | {".jpe", ".apng", ".hif", ".jp2", ".jpx", ".jxl", ".ico", ".icns"})
VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts", ".mts", ".m2ts", ".flv", ".wmv",
    ".mxf", ".crm", ".nev", ".braw", ".r3d", ".xocn", ".dnxhd", ".dnxhr", ".f4v", ".asf", ".3gp", ".3g2",
    ".mpg", ".mpeg", ".tod", ".vob", ".hevc", ".h265", ".av1", ".lrv", ".divx", ".xvid",
}
AUDIO_EXTENSIONS = {".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".ape", ".oga", ".aiff", ".aif", ".aifc", ".amr", ".ac3", ".dts", ".mka", ".wv", ".tta"}
TEXT_DOCUMENT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".yaml", ".yml", ".xml", ".html", ".htm",
    ".log", ".toml", ".ini", ".css", ".js", ".jsx", ".tsx", ".vue", ".py", ".java", ".cpp", ".c",
    ".go", ".rs", ".php", ".sh", ".sql", ".srt", ".ass", ".vtt",
}
DOCUMENT_EXTENSIONS = TEXT_DOCUMENT_EXTENSIONS | {".pdf", ".docx", ".pptx", ".xlsx", ".epub", ".cdr", ".idml", ".indd"}
ARCHIVE_EXTENSIONS = {".eaglepack", ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"}
# 3D 模型归 other：不生成缩略图、不抽取文本，预览由前端审阅页按扩展名处理
MODEL_EXTENSIONS = {".obj", ".ply", ".glb", ".gltf", ".stl", ".3ds", ".3mf", ".fbx", ".pcd", ".xyz", ".vtk", ".vtp", ".amf", ".dae", ".mtl", ".usd", ".usda", ".usdc", ".usdz", ".step", ".stp", ".iges", ".igs", ".brep", ".brp", ".3dm", ".ifc", ".dxf", ".dwg", ".blend"}
IGNORED_NAMES = {"@eaDir", ".snapshot", ".recycle", "#recycle", "$RECYCLE.BIN", ".Trash", ".Trashes", ".AppleDouble", ".nasAIProxy", ".seekProxy"}


def indexed_source_path(settings: Settings, file: dict) -> Path:
    path = mount_path(Path(file["path"]))
    roots = (*settings.scan_roots, settings.upload_root)
    if path.resolve() != path or not any(path.is_relative_to(mount_path(root)) for root in roots):
        raise ValueError("素材路径不在允许的资料目录内")
    stat = path.stat()
    if not path.is_file() or stat.st_mtime_ns != int(file["mtime_ns"]) or stat.st_size != int(file["size"]):
        raise ValueError("素材已变化，等待目录重新扫描")
    return path


def _is_video_dat(path: Path) -> bool:
    # DAT is also used for arbitrary data. Only inspect a bounded MPEG/VCD header.
    try:
        with path.open("rb") as source:
            header = source.read(12)
            cdxa = header[:4] == b"RIFF" and header[8:] == b"CDXA"
            if not cdxa and not header.startswith(b"\x00\x00\x01\xba"):
                return False
            sample = header + source.read(128 * 1024 - len(header))
    except OSError:
        return False
    pack = sample.find(b"\x00\x00\x01\xba")
    sequence = sample.find(b"\x00\x00\x01\xb3", max(pack, 0))
    if pack < 0 or sequence < 0 or sequence + 8 > len(sample):
        return False
    dimensions = int.from_bytes(sample[sequence + 4:sequence + 7], "big")
    rate_code = sample[sequence + 7] & 0x0f
    return bool(dimensions >> 12 and dimensions & 0xfff and 1 <= rate_code <= 8)


def _ts_is_text(path: Path) -> bool:
    # TypeScript and MPEG transport streams share an extension. Keep unknown
    # binary inputs on the existing video path without probing the whole file.
    try:
        with path.open("rb") as source:
            sample = source.read(8193)
    except OSError:
        return False
    encoding = "utf-16" if sample.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else "utf-8-sig"
    try:
        text = codecs.getincrementaldecoder(encoding)().decode(sample[:8192], final=len(sample) <= 8192)
    except UnicodeDecodeError:
        return False
    return all(ch in "\t\n\r\f" or ord(ch) >= 32 and not 127 <= ord(ch) <= 159 for ch in text)


def is_text_source(extension: str, kind: str) -> bool:
    return extension in TEXT_DOCUMENT_EXTENSIONS or (extension == ".ts" and kind == "document")


def file_kind(extension: str, path: Path | None = None) -> str:
    if extension == ".ts" and path is not None and _ts_is_text(path):
        return "document"
    if extension == ".dat" and path is not None and _is_video_dat(path):
        return "video"
    if extension in IMAGE_EXTENSIONS:
        return "image"
    if extension in VIDEO_EXTENSIONS:
        return "video"
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    if extension in DOCUMENT_EXTENSIONS:
        return "document"
    if extension in ARCHIVE_EXTENSIONS:
        return "archive"
    if extension in MODEL_EXTENSIONS:
        return "other"
    return "other"


def file_mime(path: Path, kind: str) -> str:
    if path.suffix.lower() == ".ts":
        return "text/plain" if kind == "document" else "video/mp2t"
    if path.suffix.lower() == ".dat" and kind == "video":
        return "video/mpeg"
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def is_ignored(path: Path) -> bool:
    return (
        path.name in IGNORED_NAMES
        or path.name.startswith(("._", ".nas-ai-import-"))
        or path.name == ".DS_Store"
    )


def readable_library_root(path: Path) -> bool:
    try:
        return path.is_dir() and path.resolve() == path and os.access(path, os.R_OK | os.X_OK)
    except (OSError, RuntimeError):
        return False


def scan_library(
    database: Database,
    library: dict,
    progress: Callable[[float, str], None],
    cancelled: Callable[[], bool],
) -> dict[str, Any]:
    root = mount_path(Path(library["path"]))
    if not readable_library_root(root):
        raise FileNotFoundError("目录不存在或不可访问，请检查 NAS 挂载和目录权限")

    # Files created after the scanner passed a directory belong to the next scan.
    # AUTOINCREMENT guarantees a stable boundary even if existing rows are deleted.
    cutoff = database.fetchone("SELECT COALESCE(MAX(id), 0) AS last_id FROM files")["last_id"]
    scan_token = uuid.uuid4().hex
    values_batch: list[dict[str, Any]] = []
    changed = 0
    changed_file_ids: list[int] = []
    unchanged = 0
    errors = 0
    scanned = 0
    stack = [root]

    def flush_batch(finalize: bool = False) -> None:
        nonlocal changed, unchanged, scanned
        results = database.upsert_files(values_batch, finalize=finalize, scan_root=root)
        changed += sum(int(was_changed) for _, was_changed in results)
        changed_file_ids.extend(int(file_id) for file_id, was_changed in results if was_changed)
        unchanged += sum(int(not was_changed) for _, was_changed in results)
        scanned += len(results)
        values_batch.clear()
        if scanned and scanned % 500 == 0:
            progress(0.05, f"已扫描 {scanned:,} 个文件")

    while stack:
        if cancelled():
            raise InterruptedError("任务已取消")
        directory = stack.pop()
        try:
            if directory.resolve() != directory:
                raise OSError("扫描中的文件夹已发生变化")
            iterator = os.scandir(directory)
        except OSError:
            if directory == root:
                raise
            errors += 1
            continue
        with iterator:
            for entry in iterator:
                path = Path(entry.path)
                if is_ignored(path):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(path)
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    stat = entry.stat(follow_symlinks=False)
                except (PermissionError, FileNotFoundError, OSError):
                    errors += 1
                    continue
                if path.resolve() != path:
                    errors += 1
                    continue
                absolute = str(path)
                extension = path.suffix.lower()
                kind = file_kind(extension, path)
                values_batch.append({
                    "library_id": library["id"],
                    "path": absolute,
                    "relative_path": str(path.relative_to(root)),
                    "name": path.name,
                    "extension": extension,
                    "kind": kind,
                    "mime_type": file_mime(path, kind),
                    "size": stat.st_size,
                    "mtime_ns": stat.st_mtime_ns,
                    "inode": getattr(stat, "st_ino", 0),
                    "scan_token": scan_token,
                })
                if len(values_batch) >= 500:
                    flush_batch()

    # 最后一次 flush 传 finalize=True：即使本批为空也会触发 similarity_groups 的一次性重算
    flush_batch(finalize=True)
    # A temporarily unreadable subtree must not erase its previous index or
    # detach assets from existing projects. Only complete scans can prune.
    removed_ids = [] if errors else database.mark_missing_files(int(library["id"]), scan_token, cutoff)
    database.update_library_stats(int(library["id"]))
    progress(0.1, f"扫描完成，新增或变化 {changed:,} 个文件")
    return {
        "scanned": scanned,
        "changed": changed,
        "changed_file_ids": changed_file_ids,
        "unchanged": unchanged,
        "removed": len(removed_ids),
        "removed_file_ids": removed_ids,
        "errors": errors,
    }
