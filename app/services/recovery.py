"""Coordinated metadata/vector recovery sets. Original media remain NAS backup responsibility."""
from __future__ import annotations
import hashlib
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
import httpx
from app.database import Database
from app.services.backup_store import BackupStore
from app.services.multimodal import MultimodalService
from app.services.vectors import VectorStore


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda:source.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def verify_sqlite(path):
    with sqlite3.connect('file:'+str(Path(path).resolve())+'?mode=ro',uri=True) as db:
        if db.execute('PRAGMA quick_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('备份数据库完整性校验失败')


def database_points(directory):
    items = {p['name']: p for p in BackupStore(directory).list('database')}
    for path in directory.glob('nas-ai-space-*.db'):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            stat = path.stat()
            marker = path.with_suffix('.db.verified')
            verified = marker.is_file() and marker.stat().st_mtime >= stat.st_mtime
        except FileNotFoundError:
            continue
        items[path.name] = {'name': path.name, 'bytes': stat.st_size, 'mtime': stat.st_mtime,
                            'verified': verified, 'storage': 'full'}
    return sorted(items.values(), key=lambda point: (point['mtime'], point['name']), reverse=True)


def prune_points(directory, store, expired, sidecar_suffix):
    store.remove([p['name'] for p in expired])
    for p in expired:
        path = directory / p['name']
        path.unlink(missing_ok=True)
        path.with_suffix(sidecar_suffix).unlink(missing_ok=True)


def create_database_backup(database, settings):
    root = settings.data_dir / 'backups'
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    store = BackupStore(root)
    name = Database.backup_filename()
    retain = settings.automatic_backup_retention
    if database.get_setting('incremental_backups', False) is True:
        with tempfile.TemporaryDirectory(dir=settings.data_dir, prefix='.capture-') as temporary:
            path = Path(temporary) / name
            database.backup(path)
            info = store.save(name, {'verified': True}, store.file_blocks(path), retain)
    else:
        path = root / name
        database.backup(path)
        info = {'name': name, 'bytes': path.stat().st_size, 'verified': True, 'storage': 'full'}
    prune_points(root, store, database_points(root)[retain:], '.db.verified')
    return info


class RecoveryService:
    def __init__(self,database,settings,vectors=None,multimodal=None):
        self.database=database;self.settings=settings
        self.vectors=vectors or VectorStore(settings)
        self.multimodal=multimodal or MultimodalService(settings)
        self.directory=settings.data_dir/'backups'/'recovery'
        self.store = BackupStore(self.directory.parent)

    def list(self):
        items = {p['name']: p for p in self.store.list('recovery')}
        for p in self.directory.glob('recovery-*.tar'):
            if p.is_symlink() or not p.is_file():
                continue
            try:
                stat = p.stat()
            except FileNotFoundError:
                continue
            manifest_path=p.with_suffix('.json')
            try:
                manifest=json.loads(manifest_path.read_text())
                details = {'created_at': manifest['created_at'], 'collections': list(manifest['collections']),
                           'multimodal': bool(manifest.get('multimodal')), 'verified': bool(manifest.get('verified_at'))}
            except (OSError, ValueError, KeyError):
                details = {'verified': False}
            items[p.name] = {**details, 'name': p.name, 'storage': 'full', 'mtime': stat.st_mtime,
                             'bytes': stat.st_size, 'age_seconds': round(time.time() - stat.st_mtime)}
        return sorted(items.values(), key=lambda item: (item['mtime'], item['name']), reverse=True)

    def create(self):
        self.directory.mkdir(parents=True,exist_ok=True);self.directory.chmod(0o700)
        name='recovery-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+os.urandom(3).hex()+'.tar'
        target=self.directory/name;partial=target.with_suffix('.part')
        # Existing indexes still need recovery when their model endpoint is unconfigured.
        incremental = self.database.get_setting('incremental_backups', False) is True
        include_media = self.settings.multimodal_enabled
        manifest={'schema':1,'created_at':datetime.now(timezone.utc).isoformat(timespec='seconds'),
                  'multimodal':include_media,'collections':{},'files':{},
                  'scope':'application metadata and both vector indexes; excludes original media, uploads, models and runtime'}
        try:
            with self.multimodal.maintenance_lock() if include_media else nullcontext():
                with tempfile.TemporaryDirectory(dir=self.settings.data_dir if incremental else self.directory,prefix='.staging-') as tmp:
                    staging=Path(tmp)
                    self.database.backup(staging/'main.db')
                    if include_media and self.multimodal.state_path.exists():
                        with sqlite3.connect('file:'+str(self.multimodal.state_path)+'?mode=ro',uri=True) as source:
                            with sqlite3.connect(staging/'multimodal.db') as dest:source.backup(dest)
                        verify_sqlite(staging/'multimodal.db')
                    stores=[self.vectors]+([self.multimodal.vectors] if include_media else [])
                    for index,store in enumerate(stores):
                        collection=store.settings.qdrant_collection
                        response=store._http().get(f'{store.settings.qdrant_url}/collections/{collection}',timeout=30)
                        if response.status_code==404:
                            manifest['collections'][collection]={'absent':True};continue
                        response.raise_for_status();info=response.json()['result']
                        snapshot_dir = staging/'snapshots'/str(index) if incremental else store.settings.vector_backup_dir
                        if incremental:
                            snapshot = store.create_snapshot(1, directory=snapshot_dir)
                        else:
                            snapshot = store.create_snapshot(self.settings.automatic_backup_retention)
                        file_name=f'vectors-{index}.snapshot'
                        source_snapshot=snapshot_dir/snapshot['name']
                        # Snapshots are immutable. A same-filesystem hard link
                        # avoids copying the whole index before archiving it.
                        try:os.link(source_snapshot,staging/file_name)
                        except OSError:shutil.copyfile(source_snapshot,staging/file_name)
                        manifest['collections'][collection]={'file':file_name,'points':info['points_count'],
                            'vectors':info['config']['params']['vectors']}
                    for p in staging.iterdir():
                        if p.suffix in {'.db','.snapshot'}:
                            manifest['files'][p.name]={'bytes':p.stat().st_size,'sha256':digest(p)}
                    manifest['verified_at']=datetime.now(timezone.utc).isoformat(timespec='seconds')
                    (staging/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False))
                    members = ['manifest.json', *manifest['files']]
                    if incremental:
                        metadata = {'created_at': manifest['created_at'], 'verified': True,
                                    'collections': list(manifest['collections']), 'multimodal': include_media,
                                    'captured_collections': [key for key, spec in manifest['collections'].items()
                                                             if not spec.get('absent')]}
                        self.store.save(name, metadata, self.store.archive_blocks(staging, members),
                                        self.settings.automatic_backup_retention)
                    else:
                        with tarfile.open(partial, 'w') as archive:
                            for file_name in members:
                                archive.add(staging/file_name, arcname=file_name, recursive=False)
                        partial.chmod(0o600)
                        partial.replace(target)
                        sidecar=target.with_suffix('.json');sidecar.write_text(json.dumps(manifest,ensure_ascii=False));sidecar.chmod(0o600)
            points = self.list()
            prune_points(self.directory, self.store, points[self.settings.automatic_backup_retention:], '.json')
            return next(point for point in points if point['name'] == name)
        except Exception:
            partial.unlink(missing_ok=True)
            raise

    def _bundle(self,name):
        if Path(name).name!=name or not name.startswith('recovery-') or not name.endswith('.tar'):
            raise ValueError('恢复包名称无效')
        p=self.directory/name
        if not p.is_file():raise FileNotFoundError('恢复包不存在')
        return p

    @contextmanager
    def open_bundle(self, name, scratch=None):
        try:
            path = self._bundle(name)
        except FileNotFoundError:
            if not self.store.path.is_file():
                raise
            with tempfile.TemporaryDirectory(dir=scratch or self.settings.data_dir, prefix='.export-') as tmp:
                path = Path(tmp) / name
                self.store.export(name, path)
                yield path
        else:
            yield path

    @staticmethod
    def _manifest(archive):
        members=archive.getmembers()
        if (len(members)>10 or len({m.name for m in members})!=len(members)
                or any(not m.isfile() or Path(m.name).name!=m.name or m.size>4*1024**3 for m in members)):
            raise ValueError('恢复包包含不安全条目')
        raw=archive.extractfile('manifest.json')
        if raw is None:raise ValueError('缺少恢复清单')
        manifest=json.loads(raw.read(1024*1024))
        if manifest.get('schema')!=1 or set(m.name for m in members)!={'manifest.json',*manifest['files']}:
            raise ValueError('恢复清单与文件不一致')
        if 'main.db' not in manifest['files']:raise ValueError('恢复包缺少主数据库')
        for spec in manifest['collections'].values():
            if not spec.get('absent') and spec.get('file') not in manifest['files']:
                raise ValueError('恢复清单缺少向量文件')
        return manifest,members

    def unpack_verified(self,name,directory):
        with self.open_bundle(name, directory) as path, tarfile.open(path,'r') as archive:
            manifest,members=self._manifest(archive)
            for m in members:
                if m.name=='manifest.json':continue
                with archive.extractfile(m) as source,(directory/m.name).open('wb') as dest:
                    shutil.copyfileobj(source,dest)
                p=directory/m.name;p.chmod(0o600)
                spec=manifest['files'][m.name]
                if p.stat().st_size!=spec['bytes'] or digest(p)!=spec['sha256']:raise ValueError('恢复包校验不匹配')
                if p.suffix=='.db':verify_sqlite(p)
            for collection,spec in manifest['collections'].items():
                if not spec.get('absent') and spec.get('file') not in manifest['files']:
                    raise ValueError('恢复清单缺少向量文件')
            return manifest

    def verify(self,name):
        # The container's /tmp can be a 256 MiB tmpfs, smaller than a recovery
        # bundle. Stream snapshot hashes; only SQLite files require disk copies.
        self.directory.mkdir(parents=True,exist_ok=True)
        with self.open_bundle(name) as path, tarfile.open(path,'r') as archive, tempfile.TemporaryDirectory(
                dir=self.directory,prefix='.verify-') as tmp:
            manifest,members=self._manifest(archive)
            for member in members:
                if member.name=='manifest.json':continue
                spec=manifest['files'][member.name]
                if member.size!=spec['bytes']:raise ValueError('恢复包校验不匹配')
                database=Path(tmp)/member.name if member.name.endswith('.db') else None
                with archive.extractfile(member) as source, (database.open('wb') if database else nullcontext()) as dest:
                    h=hashlib.sha256();size=0
                    for block in iter(lambda:source.read(1024*1024),b''):
                        h.update(block);size+=len(block)
                        if dest is not None:dest.write(block)
                if size!=spec['bytes'] or h.hexdigest()!=spec['sha256']:raise ValueError('恢复包校验不匹配')
                if database:
                    database.chmod(0o600);verify_sqlite(database);database.unlink()
        return {'name':name,'verified':True,'collections':manifest['collections'],'created_at':manifest['created_at']}

    def restore_to(self,name,target:Path,qdrant_url:str,prefix:str=''):
        # Deliberately require a fresh target. Production services must be stopped and
        # restored into a fresh directory before the operator switches the data mount.
        target=target.resolve()
        if target==self.settings.data_dir.resolve() or (target.exists() and any(target.iterdir())):
            raise ValueError('恢复目标必须是独立空目录，不能覆盖正在运行的应用')
        if not re_safe_prefix(prefix):raise ValueError('隔离集合前缀无效')
        target.mkdir(parents=True,exist_ok=True);target.chmod(0o700)
        with tempfile.TemporaryDirectory(dir=target,prefix='.restore-') as tmp:
            staging=Path(tmp);manifest=self.unpack_verified(name,staging)
            import re
            if any(not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',prefix+name) for name in manifest['collections']):
                raise ValueError('恢复集合名称无效')
            results={}
            with httpx.Client(timeout=900,follow_redirects=False) as client:
                for original,spec in manifest['collections'].items():
                    collection=prefix+original
                    base=qdrant_url.rstrip('/')+'/collections/'+collection
                    if client.get(base,timeout=30).status_code!=404:
                        raise ValueError('恢复目标集合已经存在，请使用独立 Qdrant 或新的前缀')
                    if spec.get('absent'):continue
                    response=client.put(base,json={'vectors':spec['vectors']},timeout=30);response.raise_for_status()
                    with (staging/spec['file']).open('rb') as handle:
                        response=client.post(base+'/snapshots/upload',params={'priority':'snapshot'},
                                             files={'snapshot':(spec['file'],handle,'application/octet-stream')})
                        response.raise_for_status()
                    response=client.get(base,timeout=30);response.raise_for_status();actual=response.json()['result']['points_count']
                    if actual!=spec['points']:raise ValueError('恢复后的向量数量不一致')
                    results[collection]=actual
            shutil.copyfile(staging/'main.db',target/'nas-ai-space.db')
            (target/'nas-ai-space.db').chmod(0o600)
            if (staging/'multimodal.db').exists():
                # Expired interactive leases and old heartbeat are not a running worker.
                with sqlite3.connect(staging/'multimodal.db') as db:
                    db.execute('DELETE FROM worker_status')
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='interactive_requests'").fetchone():db.execute('DELETE FROM interactive_requests')
                shutil.copyfile(staging/'multimodal.db',target/'multimodal-index.db');(target/'multimodal-index.db').chmod(0o600)
            verify_sqlite(target/'nas-ai-space.db')
            return {'restored':True,'collections':results,'database':'ok','target':str(target)}


def re_safe_prefix(prefix):
    import re
    return not prefix or bool(re.fullmatch(r'[A-Za-z0-9_-]{1,60}',prefix))
