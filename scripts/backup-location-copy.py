"""Copy completed restore points between two private directories while the app is stopped."""
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile

if '__file__' in globals():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def checksum(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.digest()


def copy_points(source, target):
    # Use the app's UID, including for installations with owner-only directories.
    if not source.is_dir():
        raise ValueError('原备份位置不可用，请先重新连接原存储空间')
    target.mkdir(mode=0o700, exist_ok=True)
    original = destination_store = None
    virtual_target = set()
    if any((directory / 'incremental.sqlite3').exists() for directory in (source, target)):
        try:
            from app.services.backup_store import BackupStore
        except ImportError as error:
            raise ValueError('此备份目录包含增量恢复点，请使用支持增量备份的版本迁移') from error
        original, destination_store = BackupStore(source), BackupStore(target)
        virtual_target = {p['name'] for p in destination_store.list()}
    skip_virtual = set()
    for point in original.list() if original else ():
        name = point['name']
        dest = (target / 'recovery' if name.endswith('.tar') else target) / name
        if dest.is_symlink() or dest.parent.is_symlink():
            raise ValueError('目标备份不能是符号链接：' + name)
        if dest.exists():
            original.verify_file(name, dest)
            if name not in virtual_target:
                skip_virtual.add(name)
    files = []
    for subdir, suffix in [('', '.db'), ('recovery', '.tar')]:
        folder = source / subdir
        destination = target / subdir
        if folder.is_symlink() or destination.is_symlink():
            raise ValueError('备份子目录不能是符号链接')
        if not folder.exists():
            continue
        destination.mkdir(mode=0o700, exist_ok=True)
        for src in sorted(folder.glob('*' + suffix)):
            if src.name.startswith('.'):
                continue
            marker = src.with_suffix('.db.verified' if suffix == '.db' else '.json')
            if src.name in virtual_target and not (destination / src.name).exists():
                if src.is_symlink() or not src.is_file():
                    raise ValueError('备份条目必须是普通文件：' + src.name)
                destination_store.verify_file(src.name, src)
                continue
            for path in (src, marker):
                if path.is_symlink() or (path.exists() and not path.is_file()):
                    raise ValueError('备份条目必须是普通文件：' + path.name)
                if path.is_file():
                    files.append((path, destination / path.name))

    pending = []
    for src, dest in files:
        if dest.is_symlink():
            raise ValueError('目标包含同名符号链接：' + dest.name)
        if dest.exists():
            if not dest.is_file() or checksum(src) != checksum(dest):
                raise ValueError('目标已有同名不同内容的备份：' + dest.name)
        else:
            pending.append((src, dest))
    if shutil.disk_usage(target).free < sum(src.stat().st_size for src, _ in pending):
        raise ValueError('目标位置可用空间不足以保留现有恢复点')
    for src, dest in pending:
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix='.copy-', delete=False) as tmp:
            temporary = Path(tmp.name)
        try:
            shutil.copyfile(src, temporary)
            if checksum(src) != checksum(temporary):
                raise ValueError('复制后的备份校验失败：' + src.name)
            stamp = src.stat()
            os.utime(temporary, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            temporary.replace(dest)
        finally:
            temporary.unlink(missing_ok=True)
    if original and original.path.exists():
        original.merge_into(destination_store, exclude=skip_virtual)
    print(f'已核对 {len(files)} 个备份文件和校验记录，其中 {len(pending)} 个复制到新位置。', flush=True)


if __name__ == '__main__':
    copy_points(Path(sys.argv[1]), Path(sys.argv[2]))
