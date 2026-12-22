"""Opt-in project imports through the configured NAS maintenance mount."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from app.services.scanner import is_ignored


@dataclass(frozen=True)
class Destination:
    directory: Path
    physical: Path
    parts: tuple[str, ...]
    library: dict
    revision: str
    chain: tuple[tuple[int, int], ...]

    @property
    def path(self):
        return self.directory.joinpath(*self.parts)


def validate_name(name):
    if (not name or name != name.strip() or name.startswith(".") or "/" in name or "\\" in name
            or any(ord(c) < 32 for c in name) or len(name.encode()) > 255 or is_ignored(Path(name))):
        raise HTTPException(400, "文件或文件夹名称无效，请避开隐藏文件和路径分隔符")


def destination(settings, workspace, project_id, folder_id):
    binding = workspace.nas_settings(project_id)
    root = Path(binding["directory"])
    library = workspace.database.fetchone("SELECT * FROM libraries WHERE id=? AND enabled=1", (binding["library_id"],))
    if (not library or not root.is_absolute() or not root.is_relative_to(Path(library["path"]))
            or not any(root.is_relative_to(p) for p in settings.scan_roots)
            or not root.is_dir() or root.resolve() != root):
        raise HTTPException(409, "项目未关联可用的 NAS 文件夹")
    physical = None
    for logical, writable in settings.mutation_roots:
        if root.is_relative_to(logical):
            mapped = writable / root.relative_to(logical)
            if mapped.is_dir() and mapped.resolve() == mapped and mapped.samefile(root):
                physical = mapped
                break
    if physical is None:
        raise HTTPException(409, "该目录仅允许读取，请先配置对应的可写维护挂载")
    folders = {r["id"]: r for r in workspace.list_folders(project_id)}
    parts, seen = [], set()
    current = folder_id
    while current is not None:
        if current not in folders or current in seen or len(seen) >= 64:
            raise HTTPException(409, "项目文件夹已更改，请重新选择")
        seen.add(current)
        row = folders[current]
        validate_name(row["name"])
        parts.insert(0, row["name"])
        current = row["parent_id"]
    nearest = physical
    info = root.stat()
    chain = [(info.st_dev, info.st_ino)]
    for name in parts:
        child = nearest / name
        if child.is_symlink():
            raise HTTPException(409, "不能通过符号链接写入项目文件夹")
        try:
            info = child.stat()
        except FileNotFoundError:
            break
        if not child.is_dir():
            raise HTTPException(409, "项目目录与现有文件重名")
        chain.append((info.st_dev, info.st_ino))
        nearest = child
    if not os.access(nearest, os.W_OK | os.X_OK):
        raise HTTPException(409, "NAS 项目目录不可写，请检查目录权限")
    signature = [project_id, library["id"], folder_id, str(root), parts, chain]
    revision = hashlib.sha256(json.dumps(signature).encode()).hexdigest()
    return Destination(root, physical, tuple(parts), library, revision, tuple(chain))


def _open_folder(target):
    flags = getattr(os, 'O_PATH', os.O_RDONLY) | os.O_NOFOLLOW | os.O_DIRECTORY
    fd = os.open(target.physical.anchor, flags)
    try:
        # A check on the last component alone would still follow a replaced ancestor.
        for name in target.physical.parts[1:]:
            child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != target.chain[0]:
            raise HTTPException(409, "NAS 项目位置已变化，请刷新")
        for depth, name in enumerate(target.parts, 1):
            if depth >= len(target.chain):
                os.mkdir(name, mode=0o755, dir_fd=fd)
            child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            opened = os.fstat(fd)
            if depth < len(target.chain) and (opened.st_dev, opened.st_ino) != target.chain[depth]:
                raise HTTPException(409, "NAS 子目录已被替换，请重新确认位置")
        return fd
    except BaseException:
        os.close(fd)
        raise


async def receive(request, target, filename, max_bytes, authorize):
    """Stage an ignored file. Link it once, without replacing existing NAS media."""
    validate_name(filename)
    try:
        expected = int(request.headers.get("content-length", 0))
    except ValueError:
        raise HTTPException(400, "文件长度无效") from None
    if expected < 0:
        raise HTTPException(400, "文件长度无效")
    if expected > max_bytes:
        raise HTTPException(413, "文件超过上传大小限制")
    fd = _open_folder(target)
    temporary = ".nas-ai-import-" + secrets.token_hex(16)
    created = False
    try:
        def reserve(extra):
            stat = os.fstatvfs(fd)
            if stat.f_bavail * stat.f_frsize < extra + 256 * 1024 ** 2:
                raise HTTPException(507, "NAS 项目目录可用空间不足")

        try:
            os.stat(filename, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise HTTPException(409, "NAS 中已有同名文件，请改名后重试。原件未覆盖")
        reserve(expected)
        written = checkpoint = 0
        with os.fdopen(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                               0o644, dir_fd=fd), "wb") as handle:
            created = True
            async for chunk in request.stream():
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(413, "文件超过上传大小限制")
                if written - checkpoint >= 64 * 1024 ** 2:
                    reserve(len(chunk))
                    checkpoint = written
                await run_in_threadpool(handle.write, chunk)
            if not written or (expected and written != expected):
                raise HTTPException(400, "上传为空或不完整")
            handle.flush()
            await run_in_threadpool(os.fsync, handle.fileno())
            current = authorize()
            if (current.path != target.path or current.library["id"] != target.library["id"]
                    or current.chain[:len(target.chain)] != target.chain
                    or not os.path.samestat(os.fstat(fd), current.path.stat())
                    or not os.path.samestat(os.fstat(handle.fileno()), os.stat(temporary, dir_fd=fd, follow_symlinks=False))):
                raise HTTPException(409, "项目位置已改变，未发布上传文件")
            try:
                os.link(temporary, filename, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            except FileExistsError:
                raise HTTPException(409, "NAS 中已有同名文件，请改名后重试。原件未覆盖") from None
            return current.path / filename, current.revision
    finally:
        try:
            if created:
                os.unlink(temporary, dir_fd=fd)
        finally:
            os.close(fd)
