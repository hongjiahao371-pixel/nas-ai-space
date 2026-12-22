#!/usr/bin/env python3
"""Temporary, token-protected LAN installation and maintenance wizard."""
import argparse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sqlite3
import sys
import threading
import time
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location('nas_manage', ROOT / 'scripts/manage.py')
manage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manage)
from scripts import media_cache


def disk_space(path, *, use_parent_if_missing=False):
    try:
        usage = shutil.disk_usage(path)
    except FileNotFoundError:
        # A new installation can still display its data volume before the first backup.
        return disk_space(Path(path).parent) if use_parent_if_missing else None
    except OSError:
        return None
    return {'free': usage.free, 'total': usage.total}


def recommendation():
    try:
        result = subprocess.run(['bash', str(ROOT / 'scripts/nas-ai'), 'hardware'], cwd=ROOT,
                                timeout=6, capture_output=True, text=True, check=True)
        arch, memory, profile = result.stdout.strip().split()
        size = int(memory)
        if not size or arch not in ('arm64', 'amd64'):
            return None
        return {'arch': arch, 'memory': size, 'profile': profile,
                'mode': 'media' if size >= 12288 else 'text'}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class Wizard:
    def __init__(self, roots):
        self.recommendation = recommendation() if not manage.configuration() else None
        self.token = secrets.token_urlsafe(32)
        self.roots = [p.resolve() for p in roots if p.is_dir()]
        self.lock = threading.Lock()
        self.log = deque(maxlen=200)
        self.busy = False
        self.result = ''
        self.updated = time.monotonic()

    def folder(self, value):
        path = Path(value).expanduser().resolve()
        if not path.is_dir() or not any(path == r or r in path.parents for r in self.roots):
            raise ValueError('请选择可用资料目录中的文件夹')
        if path == ROOT or ROOT in path.parents:
            raise ValueError('程序目录不能作为资料目录')
        if any(part.startswith('.') for part in path.parts):
            raise ValueError('不显示隐藏目录')
        return path

    def folders(self, value, *, query='', offset=None):
        if offset is not None and not 0 <= offset <= 100000:
            raise ValueError('分页位置无效')
        if not value:
            return {'path': '', 'parent': None, 'folders': [{'name': p.name or str(p), 'path': str(p)} for p in self.roots]}
        path = self.folder(value)
        folders = []
        term = query.strip().casefold()
        for child in path.iterdir():
            if term and term not in child.name.casefold():
                continue
            if child.name.startswith('.') or child.is_symlink():
                continue
            try:
                resolved = self.folder(str(child))
                folders.append({'name': child.name, 'path': str(resolved)})
            except (ValueError, OSError):
                continue
        if offset is None and len(folders) > 1000:
            raise ValueError('子目录超过1000个，请在路径栏填写更具体的资料目录')
        folders.sort(key=lambda v: (v['name'].casefold(), v['name']))
        result = {'path': str(path), 'parent': '' if path in self.roots else str(path.parent),
                  'folders': folders}
        if offset is not None:
            result.update(total=len(folders), folders=folders[offset:offset + 100],
                          next_offset=offset + 100 if offset + 100 < len(folders) else None,
                          selectable=path not in ROOT.parents and os.access(path, os.R_OK | os.X_OK))
        return result

    def backup_folders(self, value):
        result = self.folders(value)
        if result['path']:
            result['space'] = disk_space(result['path'])
        else:
            for item in result['folders']:
                item['space'] = disk_space(item['path'])
        return result

    def status(self):
        config = manage.configuration()
        directory_root = manage.backup_directory(config)
        backup_notice = ''
        backups = []
        catalogs = [(directory_root / 'recovery', 'recovery-*.tar')]
        if config.get('NAS_AI_SEARCH_MODE') != 'media':
            catalogs.append((directory_root, 'nas-ai-space-*.db'))
        try:
            if config.get('NAS_AI_BACKUP_PATH'):
                try:
                    directory_root.stat()
                except FileNotFoundError:
                    backup_notice = '备份位置不可用，请检查相应存储空间是否已挂载。'
            for directory, pattern in catalogs:
                try:
                    backups.extend(sorted((p.name for p in directory.iterdir() if p.match(pattern)
                                           and not p.is_symlink() and p.is_file()), reverse=True))
                except FileNotFoundError:
                    continue
            if (directory_root / 'incremental.sqlite3').is_file():
                from app.services.backup_store import BackupStore
                store = BackupStore(directory_root)
                incremental = store.list('recovery') if len(catalogs) == 1 else store.list()
                backups = sorted(set(backups).union(p['name'] for p in incremental), reverse=True)
        except ValueError as error:
            backup_notice = str(error)
        except (PermissionError, sqlite3.Error):
            try:
                catalog = manage.request('/api/operations/backups', timeout=2)
                backups = catalog['recovery'] + (catalog['database'] if len(catalogs) == 2 else [])
            except (OSError, ValueError, KeyError):
                backups = []
                backup_notice = '当前账号无法读取备份目录，应用也未能提供列表。请检查应用是否启动以及部署账号的目录权限。'
        current_space = disk_space(directory_root, use_parent_if_missing=not config.get('NAS_AI_BACKUP_PATH'))
        return {'recommendation': self.recommendation, 'configured': (ROOT / '.env').is_file(), 'backup_space': current_space, 'busy': self.busy, 'result': self.result,
                'logs': list(self.log), 'port': config.get('NAS_AI_PORT', '8766'),
                'mode': config.get('NAS_AI_SEARCH_MODE', 'text'), 'backups': backups, 'backup_notice': backup_notice,
                'backup_path': str(directory_root), 'external_backup': bool(config.get('NAS_AI_BACKUP_PATH'))}

    def model_import(self, value):
        if not isinstance(value, str) or not value or not Path(value).is_absolute():
            raise ValueError('请选择 NAS 上存放模型的文件夹')
        path = Path(value)
        if path.suffix.lower() == '.zip' and not path.is_dir():
            folder = self.folder(str(path.parent)) / path.name
            if path.name.startswith('.'):
                raise ValueError('请勿选择隐藏文件')
        else:
            folder = self.folder(value)
        media_cache.inventory(folder)
        return ['import-models', str(folder)]

    def start(self, payload):
        if not isinstance(payload, dict):
            raise ValueError('请求格式无效')
        action = payload.get('action')
        config = manage.configuration()
        if action == 'install':
            if config:
                raise ValueError('已经有安装配置，请使用继续启动；原配置不会被覆盖')
            value = payload.get('library')
            if not isinstance(value, str) or not Path(value).is_absolute():
                raise ValueError('请先选择资料文件夹或填写完整路径')
            library = self.folder(value)
            if not os.access(library, os.R_OK | os.X_OK):
                raise ValueError('无法读取所选文件夹，请检查权限')
            if library in ROOT.parents:
                raise ValueError('资料目录不能包含程序安装目录')
            mode = payload.get('mode', 'media')
            if mode not in {'media', 'text'}:
                raise ValueError('请选择检索方案')
            try:
                port = int(payload.get('port', 8766))
            except (ValueError, TypeError):
                raise ValueError('请填写有效的访问端口') from None
            if not 1024 <= port <= 65535:
                raise ValueError('请选择1024至65535之间的端口')
            try:
                with socket.socket() as probe:
                    probe.bind(('0.0.0.0', port))
            except OSError:
                raise ValueError(f'端口 {port} 暂不可用，请在安装选项中更换端口后重试') from None
            commands = [['setup', '--non-interactive', '--library', str(library), '--search', mode, '--port', str(port)], ['start']]
            proxy = manage.validate_proxy(str(payload.get('proxy', '')))
            if proxy:
                commands[0] += ['--download-proxy', proxy]
            if mode == 'media' and payload.get('model_folder'):
                commands.insert(1, self.model_import(payload['model_folder']))
        elif action == 'import-models' and config.get('NAS_AI_SEARCH_MODE') == 'media':
            commands = [self.model_import(payload.get('model_folder'))]
        elif action in {'start', 'update', 'backup', 'rollback'} and config:
            commands = [[action]]
        elif action == 'mode' and config and payload.get('mode') in {'text', 'media'}:
            commands = [['mode', payload['mode']]]
        elif action == 'network' and config:
            commands = [['download-proxy', manage.validate_proxy(str(payload.get('proxy', '')))]]
        elif action == 'backup-location' and config:
            if payload.get('default') is True:
                commands = [['backup-location', '--default']]
            else:
                value = payload.get('folder')
                if not isinstance(value, str) or not value or not Path(value).is_absolute():
                    raise ValueError('请选择用于备份的存储空间或文件夹')
                commands = [['backup-location', str(self.folder(value))]]
        elif action == 'restore' and config:
            name = str(payload.get('name', ''))
            if name not in self.status()['backups'] or payload.get('confirm') != '恢复':
                raise ValueError('请选择已有备份，并输入“恢复”确认')
            commands = [['restore', name, '--yes']]
        else:
            raise ValueError('当前操作不可用')
        with self.lock:
            if self.busy:
                raise ValueError('上一项操作还在运行')
            self.busy, self.result = True, ''
            self.log.clear()
        threading.Thread(target=self.execute, args=(commands,), daemon=True).start()

    def execute(self, commands):
        try:
            for command in commands:
                with subprocess.Popen(['bash', str(ROOT / 'scripts/nas-ai'), *command], cwd=ROOT,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      text=True, errors='replace') as process:
                    for line in process.stdout:
                        token = manage.configuration().get('NAS_AI_API_TOKEN', '')
                        clean = line.replace(token, '[已隐藏]') if token else line
                        with self.lock:
                            self.log.append(clean.rstrip()[-2000:])
                    if process.wait() != 0:
                        raise RuntimeError('操作未完成，请查看下方原因；修复后可以重试')
            self.result = '操作完成'
        except Exception as error:
            self.result = str(error)
        finally:
            self.busy = False


def handler_for(wizard):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Never log tokens or filesystem selections.

        def respond(self, status, value, content_type='application/json'):
            body = value.encode() if isinstance(value, str) else json.dumps(value, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', content_type + '; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authorized(self):
            origin = self.headers.get('Origin')
            if origin and origin != 'http://' + self.headers.get('Host', ''):
                return False
            return secrets.compare_digest(self.headers.get('X-Setup-Token', ''), wizard.token)

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == '/':
                return self.respond(200, (ROOT / 'scripts/setup.html').read_text(), 'text/html')
            if not self.authorized():
                return self.respond(403, {'error': '请使用终端显示的完整安装链接'})
            wizard.updated = time.monotonic()
            try:
                if parsed.path == '/status':
                    return self.respond(200, wizard.status())
                if parsed.path == '/model-files':
                    return self.respond(200, {'items': media_cache.assets()})
                if parsed.path == '/folders':
                    query = parse_qs(parsed.query)
                    browse = wizard.backup_folders if query.get('purpose') == ['backup'] else wizard.folders
                    path = query.get('path', [''])[0]
                    if query.get('purpose') == ['library']:
                        result = wizard.folders(path, query=query.get('q', [''])[0],
                                                offset=int(query.get('offset', ['0'])[0]))
                    else:
                        result = browse(path)
                    if query.get('purpose') == ['models'] and result['path']:
                        directory = Path(result['path'])
                        result['packages'] = sorted(p.name for p in directory.iterdir()
                            if p.suffix.lower() == '.zip' and not p.name.startswith('.')
                            and not p.is_symlink() and p.is_file())[:100]
                    return self.respond(200, result)
                if parsed.path == '/backup-space':
                    path = parse_qs(parsed.query).get('path', [''])[0]
                    if not path:
                        raise ValueError('请选择目标位置')
                    return self.respond(200, {'space': disk_space(wizard.folder(path))})
                self.respond(404, {'error': '未找到'})
            except (ValueError, OSError) as error:
                self.respond(400, {'error': str(error)})

        def do_POST(self):
            if not self.authorized():
                return self.respond(403, {'error': '安装链接失效，请重新打开终端提供的链接'})
            if self.path != '/action':
                return self.respond(404, {'error': '未找到'})
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 8192:
                    raise ValueError('请求大小无效')
                wizard.start(json.loads(self.rfile.read(length)))
                self.respond(202, {'started': True})
            except (ValueError, OSError, TypeError) as error:
                self.respond(400, {'error': str(error)})
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18765)
    parser.add_argument('--bind', default='0.0.0.0')
    parser.add_argument('--browse-root', action='append', type=Path)
    args = parser.parse_args()
    if (ROOT / '.env').exists() and not (ROOT / '.nas-ai-profile').is_file():
        raise SystemExit('当前目录是手工部署实例。请使用原部署流程；新安装请选择空目录。')
    # Authenticate Docker once in the terminal. The browser never collects a NAS password.
    subprocess.run(['bash', str(ROOT / 'scripts/nas-ai'), 'compose-exec', 'version'], check=True)
    roots = args.browse_root or [*Path('/').glob('volume*'), Path('/mnt'), Path('/media'), Path('/srv'), Path.home()]
    wizard = Wizard(roots)
    server = ThreadingHTTPServer((args.bind, args.port), handler_for(wizard))
    server.timeout = 1
    address = '127.0.0.1'
    if args.bind != '127.0.0.1':
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect(('1.1.1.1', 80))
                address = probe.getsockname()[0]
        except OSError:
            address = socket.gethostname()
    print(f'请在浏览器打开：http://{address}:{args.port}/#{wizard.token}', flush=True)
    print('仅在可信局域网使用。保留此终端；Ctrl+C退出。空闲1小时后自动关闭。', flush=True)
    started = time.monotonic()
    try:
        while wizard.busy or (time.monotonic() - wizard.updated < 3600 and time.monotonic() - started < 14400):
            server.handle_request()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
