from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Callable

from app.config import Settings
from app.database import Database
from app.services.eagle_import import read_eagle_export
from app.services.scanner import indexed_source_path, scan_library
from app.services.workspaces import EDIT_ROLES, WorkspaceService


def project_inbox(settings: Settings, project_id: int) -> Path:
    root = (settings.ingest_root / f"project-{project_id}").resolve()
    try:
        root.relative_to(settings.upload_root)
    except ValueError as exc:
        raise ValueError("入库箱必须位于上传空间内") from exc
    root.mkdir(parents=True, exist_ok=True)
    return root


def _extract_package(package: Path, destination: Path, maximum_bytes: int, cancelled: Callable[[], bool]) -> None:
    temporary = Path(tempfile.mkdtemp(prefix=".nas-ai-import-", dir=destination.parent))
    try:
        initial = package.stat()
        with zipfile.ZipFile(package) as archive:
            members = [item for item in archive.infolist() if not item.is_dir()]
            if len(members) > 10000:
                raise ValueError(f"{package.name} 内文件数量超过 10,000")
            total = sum(max(0, int(item.file_size)) for item in members)
            if total > maximum_bytes:
                raise ValueError(f"{package.name} 解压后超过入库大小限制")
            for member in members:
                if cancelled():
                    raise InterruptedError
                if member.flag_bits & 0x1:
                    raise ValueError(f"{package.name} 包含加密文件")
                mode = member.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise ValueError(f"{package.name} 包含不允许的符号链接")
                target = (temporary / member.filename).resolve()
                try:
                    target.relative_to(temporary)
                except ValueError as exc:
                    raise ValueError(f"{package.name} 包含不安全路径") from exc
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
        current = package.stat()
        if (initial.st_ino, initial.st_mtime_ns, initial.st_size) != (current.st_ino, current.st_mtime_ns, current.st_size):
            raise ValueError("读取期间原文件已变化，请重新选择")
        temporary.replace(destination)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def project_eagle_source(database: Database, settings: Settings, version_id: int, user_id: int | None) -> tuple[dict, Path, str]:
    version = database.fetchone(
        """SELECT av.file_id, a.project_id, a.folder_id FROM asset_versions av
           JOIN assets a ON a.id = av.asset_id WHERE av.id = ? AND av.archived_at IS NULL""",
        (version_id,),
    )
    if not version:
        raise ValueError("项目素材版本已移除")
    if user_id is not None:
        user = database.get_user(user_id)
        if not user or not user["enabled"]:
            raise PermissionError("账号已停用")
        role = WorkspaceService(database).access_role(version["project_id"], user_id, user["role"] in {"owner", "admin"})
        if role not in EDIT_ROLES:
            raise PermissionError("需要项目编辑权限")
    file = database.get_file(version["file_id"]) if version["file_id"] else None
    if not file or Path(file["path"]).suffix.lower() != ".eaglepack":
        raise ValueError("请选择项目中的 Eaglepack 原文件")
    source = indexed_source_path(settings, file)
    if not 0 < file["size"] <= settings.max_upload_bytes:
        raise ValueError("素材包为空或超过入库大小限制")
    revision = hashlib.sha256(f"{file['id']}:{file['size']}:{file['mtime_ns']}".encode()).hexdigest()
    return version, source, revision


def _extract_packages(inbox: Path, maximum_bytes: int, cancelled: Callable[[], bool]) -> set[Path]:
    extracted: set[Path] = set()
    for parent, directories, filenames in os.walk(inbox):
        # An archive stored as an Eagle item is itself an original. Do not collect its contents.
        eagle_outputs = {f"{Path(name).stem}-import" for name in filenames if name.lower().endswith(".eaglepack")}
        directories[:] = [name for name in directories if name not in eagle_outputs]
        for name in filenames:
            package = Path(parent) / name
            if package.suffix.lower() not in {".zip", ".eaglepack"} or not zipfile.is_zipfile(package):
                continue
            destination = package.with_name(f"{package.stem}-import")
            if not destination.is_dir():
                _extract_package(package, destination, maximum_bytes, cancelled)
                if package.suffix.lower() == ".zip" and destination.name not in eagle_outputs:
                    directories.append(destination.name)
            extracted.add(package.resolve())
    return extracted


def collect_project_inbox(
    database: Database,
    settings: Settings,
    project_id: int,
    user_id: int | None,
    progress: Callable[[float, str], None],
    cancelled: Callable[[], bool],
    *,
    eagle_upload: str | None = None,
    folder_id: int | None = None,
    eagle_version_id: int | None = None,
    source_revision: str | None = None,
) -> dict[str, Any]:
    if not database.fetchone("SELECT id FROM projects WHERE id = ?", (project_id,)):
        raise ValueError("项目不存在")
    if folder_id is not None and not database.fetchone(
        "SELECT id FROM project_folders WHERE project_id = ? AND id = ?", (project_id, folder_id),
    ):
        raise ValueError("导入目标文件夹已移除")
    if eagle_version_id is not None:
        version, source, revision = project_eagle_source(database, settings, eagle_version_id, user_id)
        if version["project_id"] != project_id or version["folder_id"] != folder_id or revision != source_revision:
            raise ValueError("素材版本或所在目录已变化，请重新选择解析")
        key = f"version-{eagle_version_id}-{revision}-{folder_id or 0}"
        inbox = (settings.upload_root / "eagle-imports" / f"project-{project_id}" / key).resolve()
        if not inbox.is_relative_to(settings.upload_root):
            raise ValueError("导入目录无效")
        inbox.mkdir(exist_ok=True, parents=True)
        destination = inbox / "contents"
        if not destination.is_dir():
            _extract_package(source, destination, settings.max_upload_bytes, cancelled)
        extracted_packages = {source}
        eagle_packages = {destination: source}
    else:
        if eagle_upload:
            if len(eagle_upload) != 32 or any(char not in "0123456789abcdef" for char in eagle_upload):
                raise ValueError("导入任务标识无效")
            inbox = (settings.upload_root / "eagle-imports" / f"project-{project_id}" / eagle_upload).resolve()
            if not inbox.is_relative_to(settings.upload_root) or not inbox.is_dir():
                raise ValueError("待导入的素材包不存在")
        else:
            inbox = project_inbox(settings, project_id)
        extracted_packages = _extract_packages(inbox, settings.max_upload_bytes, cancelled)
        eagle_packages = {archive.with_name(f"{archive.stem}-import"): archive for archive in extracted_packages
                          if archive.suffix.lower() == ".eaglepack"}
    if eagle_upload and not eagle_packages:
        raise ValueError("待导入的 Eagle 素材包无法读取")
    excluded = set(extracted_packages)
    library = database.fetchone("SELECT * FROM libraries WHERE path = ?", (str(settings.upload_root),))
    if not library:
        raise ValueError("上传空间媒体库不存在")
    progress(0.02, "正在扫描 NAS 入库箱")
    scan_library(
        database,
        library,
        lambda value, message: progress(min(0.25, 0.02 + value * 2), message),
        cancelled,
    )
    if cancelled():
        raise InterruptedError
    if eagle_version_id is not None:
        current, _, current_revision = project_eagle_source(database, settings, eagle_version_id, user_id)
        if current != version or current_revision != source_revision:
            raise ValueError("解析期间素材位置或版本已变化，请重新选择")
    workspaces = WorkspaceService(database)
    added = 0
    package_files = []
    for directory, package in sorted(eagle_packages.items()):
        entries, sidecars, declared = read_eagle_export(directory)
        excluded.update(sidecars)
        excluded.update(path for path, entry in entries.items() if entry is None)
        prefix = str(directory) + "/"
        rows = database.fetchall(
            """SELECT * FROM files WHERE library_id=? AND status<>'missing' AND substr(path, 1, length(?))=?
               ORDER BY relative_path COLLATE NOCASE""", (library["id"], prefix, prefix),
        )
        items = [(file, entries.get(Path(file["path"]))) for file in rows if Path(file["path"]) not in excluded]
        added += workspaces.import_eagle_package(
            project_id, user_id, folder_id, directory.relative_to(settings.upload_root).as_posix(),
            package.stem.strip()[:120] or "Eagle", declared, items, cancelled,
        )
        package_files.extend(rows)
    files = package_files
    if eagle_version_id is None and eagle_upload is None:
        prefix = str(inbox) + "/"
        ordinary = database.fetchall(
            """SELECT * FROM files WHERE library_id=? AND substr(path, 1, length(?))=?
               ORDER BY relative_path COLLATE NOCASE LIMIT 10000""", (library["id"], prefix, prefix),
        )
        handled = {file["id"] for file in package_files}
        existing = {row["file_id"] for row in database.fetchall(
            """SELECT DISTINCT av.file_id FROM asset_versions av JOIN assets a ON a.id=av.asset_id
               WHERE a.project_id=? AND av.file_id IS NOT NULL""", (project_id,),
        )}
        for file in ordinary:
            if cancelled():
                raise InterruptedError
            if file["id"] in handled or Path(file["path"]) in excluded:
                continue
            files.append(file)
            if file["id"] not in existing:
                added += len(workspaces.import_asset(project_id, file, user_id, file["name"], base_folder_id=folder_id))
    pending_ids = [
        int(file["id"])
        for file in files
        if file["status"] in {"pending", "partial", "error"} and not file["terminal_error"]
        and Path(file["path"]).resolve() not in excluded
    ]
    progress(0.4, f"已加入 {added:,} 个项目素材")
    return {
        "project_id": project_id,
        "inbox": str(inbox),
        "files": len(files),
        "assets_added": added,
        "packages_extracted": len(extracted_packages),
        "pending_file_ids": pending_ids,
    }
