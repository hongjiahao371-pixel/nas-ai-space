"""Hold the selected backup on its own volume while normal backup rotation runs."""
import filecmp
import json
import tarfile
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import sys


def link_or_copy(source, destination):
    try:
        os.link(source, destination)
    except FileExistsError:
        raise
    except OSError:
        with source.open('rb') as reader:
            fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, 'wb') as writer:
                    shutil.copyfileobj(reader, writer, length=1024 * 1024)
            except BaseException:
                destination.unlink(missing_ok=True)
                raise


def restore_input(action, data, key, name):
    if not re.fullmatch(r'[a-z0-9-]{3,64}', key) or Path(name).name != name:
        raise ValueError('恢复任务标识或文件名无效')
    if name.startswith('recovery-') and name.endswith('.tar'):
        relative = Path('backups', 'recovery', name)
        sidecar = Path('backups', 'recovery', Path(name).with_suffix('.json'))
    elif name.endswith('.db') and not name.startswith('.'):
        relative = Path('backups', name)
        sidecar = Path('backups', name + '.verified')
    else:
        raise ValueError('请选择数据库备份或完整恢复包')
    root = data / 'backups' / ('.restore-input-' + key)
    selected = data / relative
    held = root / relative
    if action == 'hold':
        if selected.is_symlink():
            raise ValueError('选中的备份已经不可用，请重新选择')
        root.mkdir(mode=0o700)
        try:
            held.parent.mkdir(parents=True)
            if selected.is_file():
                link_or_copy(selected, held)
            elif (data / 'backups/incremental.sqlite3').is_file():
                from app.services.backup_store import BackupStore
                info = BackupStore(data / 'backups').export(name, held)
                if info.get('verified'):
                    if name.endswith('.tar'):
                        with tarfile.open(held, 'r:') as bundle:
                            manifest = bundle.extractfile('manifest.json')
                            with manifest:
                                record = json.load(manifest)
                    else:
                        record = {'bytes': held.stat().st_size, 'quick_check': 'ok',
                                  'verified_at': datetime.now(timezone.utc).isoformat()}
                    with (root / sidecar).open('x') as marker:
                        os.fchmod(marker.fileno(), 0o600)
                        json.dump(record, marker)
            else:
                raise ValueError('选中的备份已经不可用，请重新选择')
            if (data / sidecar).is_file() and not (root / sidecar).exists():
                link_or_copy(data / sidecar, root / sidecar)
        except Exception:
            shutil.rmtree(root)
            raise
        return
    if action not in {'success', 'failure'}:
        raise ValueError('恢复任务操作无效')
    if action == 'failure':
        # Allow retry after rotation, without replacing a newer same-named backup.
        destination = selected
        marker = data / sidecar
        if selected.exists() and not os.path.samefile(selected, held) and not filecmp.cmp(selected, held, shallow=False):
            destination = selected.with_name(selected.stem + '-retry-' + key + selected.suffix)
            marker = destination.with_suffix('.json' if name.endswith('.tar') else '.db.verified')
        if not destination.exists() and (data / 'backups/incremental.sqlite3').exists():
            from app.services.backup_store import BackupStore
            if any(p['name'] == name for p in BackupStore(data / 'backups').list()):
                shutil.rmtree(root)
                return
        if not destination.exists():
            link_or_copy(held, destination)
            if (root / sidecar).is_file() and not marker.exists():
                link_or_copy(root / sidecar, marker)
    shutil.rmtree(root)


if __name__ == '__main__':
    restore_input(sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4])
