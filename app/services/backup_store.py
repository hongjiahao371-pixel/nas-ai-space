"""Portable incremental restore points. SQLite publishes each manifest and its shared blocks atomically."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tarfile
import tempfile
import time
import zlib


class BackupStore:
    filename = 'incremental.sqlite3'

    def __init__(self, directory):
        self.path = Path(directory) / self.filename

    @contextmanager
    def _connect(self, write=False):
        if self.path.is_symlink():
            raise ValueError('增量备份库不能是符号链接')
        if write:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            os.close(fd)
        db = sqlite3.connect(self.path.absolute().as_uri() + ('?mode=rw' if write else '?mode=ro'),
                             uri=True, timeout=120, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            if write and db.execute('PRAGMA user_version').fetchone()[0] == 0:
                db.execute('PRAGMA auto_vacuum=FULL')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 0 and write and not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                db.execute('CREATE TABLE points (name TEXT PRIMARY KEY, kind TEXT NOT NULL, created REAL NOT NULL, '
                           'size INTEGER NOT NULL, digest BLOB NOT NULL, metadata TEXT NOT NULL, added INTEGER NOT NULL)')
                db.execute('CREATE TABLE blocks (hash BLOB PRIMARY KEY, body BLOB NOT NULL) WITHOUT ROWID')
                db.execute('CREATE TABLE parts (point TEXT REFERENCES points(name) ON DELETE CASCADE, seq INTEGER, '
                           'block BLOB NOT NULL REFERENCES blocks(hash), PRIMARY KEY(point,seq)) WITHOUT ROWID')
                db.execute('CREATE INDEX block_users ON parts(block)')
                db.execute('PRAGMA user_version=1')
            elif version != 1:
                raise ValueError('无法识别增量备份库的版本')
            yield db
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _kind(name):
        if re.fullmatch(r'nas-ai-space-[A-Za-z0-9-]+\.db', name):
            return 'database'
        if re.fullmatch(r'recovery-[A-Za-z0-9-]+\.tar', name):
            return 'recovery'
        raise ValueError('增量恢复点名称无效')

    @staticmethod
    def _info(row):
        return {**json.loads(row['metadata']), 'name': row['name'], 'bytes': row['size'],
                'mtime': row['created'], 'age_seconds': round(time.time() - row['created']),
                'storage': 'incremental', 'added_bytes': row['added'],
                'reused_bytes': row['size'] - row['added']}

    def list(self, kind=None):
        if not self.path.exists():
            return []
        with self._connect() as db:
            rows = db.execute('SELECT * FROM points WHERE (? IS NULL OR kind=?) ORDER BY created DESC,name DESC',
                              (kind, kind))
            return [self._info(row) for row in rows]

    @staticmethod
    def file_blocks(path, block_size=16384):
        with path.open('rb') as source:
            for block in iter(lambda: source.read(block_size), b''):
                yield block

    @classmethod
    def archive_blocks(cls, directory, names):
        # Hash members separately so a growing database cannot shift another member's blocks.
        # The emitted bytes are a portable POSIX tar, without writing a second full index archive.
        for name in names:
            path = directory / name
            stat = path.stat()
            header = tarfile.TarInfo(name)
            header.mode = 0o600
            header.mtime = int(stat.st_mtime)
            header.size = stat.st_size
            yield header.tobuf(format=tarfile.PAX_FORMAT)
            yield from cls.file_blocks(path, 16384 if name.endswith('.db') else 131072)
            padding = -stat.st_size % tarfile.BLOCKSIZE
            if padding:
                yield bytes(padding)
        yield bytes(2 * tarfile.BLOCKSIZE)

    @staticmethod
    def _decode(body, key):
        try:
            decoder = zlib.decompressobj()
            value = decoder.decompress(body, 131073)
            if len(value) > 131072 or not decoder.eof or decoder.unused_data:
                raise ValueError('增量备份数据块长度无效')
        except zlib.error as error:
            raise ValueError('增量备份数据块损坏') from error
        if hashlib.sha256(value).digest() != key:
            raise ValueError('增量备份数据块校验失败')
        return value

    def _insert(self, db, name, created, metadata, blocks, expected=None):
        kind = self._kind(name)
        db.execute('INSERT INTO points VALUES(?,?,?,?,?,?,?)',
                   (name, kind, created, 0, b'', json.dumps(metadata), 0))
        digest = hashlib.sha256()
        size = added = 0
        for seq, block in enumerate(blocks):
            key = hashlib.sha256(block).digest()
            existing = db.execute('SELECT body FROM blocks WHERE hash=?', (key,)).fetchone()
            if existing is None:
                db.execute('INSERT INTO blocks VALUES(?,?)', (key, zlib.compress(block, 1)))
                added += len(block)
            else:
                self._decode(existing[0], key)
            db.execute('INSERT INTO parts VALUES(?,?,?)', (name, seq, key))
            digest.update(block)
            size += len(block)
        if expected and (size, digest.digest()) != expected:
            raise ValueError('增量恢复点的文件校验失败')
        db.execute('UPDATE points SET size=?,digest=?,added=? WHERE name=?', (size, digest.digest(), added, name))
        return self._info(db.execute('SELECT * FROM points WHERE name=?', (name,)).fetchone())

    def save(self, name, metadata, blocks, retain):
        kind = self._kind(name)
        with self._connect(write=True) as db:
            info = self._insert(db, name, time.time(), metadata, blocks)
            expired = db.execute('DELETE FROM points WHERE name IN (SELECT name FROM points WHERE kind=? '
                       'ORDER BY created DESC,name DESC LIMIT -1 OFFSET ?)', (kind, max(1, retain)))
            if expired.rowcount:
                db.execute('DELETE FROM blocks WHERE NOT EXISTS (SELECT 1 FROM parts WHERE block=blocks.hash)')
            return info

    def remove(self, names):
        if not names or not self.path.exists():
            return
        with self._connect(write=True) as db:
            db.executemany('DELETE FROM points WHERE name=?', ((name,) for name in names))
            db.execute('DELETE FROM blocks WHERE NOT EXISTS (SELECT 1 FROM parts WHERE block=blocks.hash)')

    def _read(self, db, point):
        digest = hashlib.sha256()
        size = 0
        for row in db.execute('SELECT block,body FROM parts LEFT JOIN blocks ON hash=block WHERE point=? ORDER BY seq',
                              (point['name'],)):
            if row['body'] is None:
                raise ValueError('增量备份缺少数据块')
            raw = self._decode(row['body'], row['block'])
            digest.update(raw)
            size += len(raw)
            if size > point['size']:
                raise ValueError('增量恢复点的文件长度无效')
            yield raw
        if size != point['size'] or digest.digest() != point['digest']:
            raise ValueError('增量恢复点的文件校验失败')

    def export(self, name, destination):
        self._kind(name)
        if not self.path.exists():
            raise FileNotFoundError('增量恢复点不存在')
        with self._connect() as db:
            row = db.execute('SELECT * FROM points WHERE name=?', (name,)).fetchone()
            if row is None:
                raise FileNotFoundError('增量恢复点不存在')
            with tempfile.NamedTemporaryFile(dir=destination.parent, prefix='.export-', delete=False) as out:
                partial = Path(out.name)
                try:
                    for data in self._read(db, row):
                        out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                    partial.replace(destination)
                finally:
                    partial.unlink(missing_ok=True)
            return self._info(row)

    def verify_file(self, name, path):
        """Compare an ordinary backup with its recovered bytes before merging locations."""
        with self._connect() as db, path.open('rb') as source:
            row = db.execute('SELECT * FROM points WHERE name=?', (name,)).fetchone()
            if row is None:
                raise FileNotFoundError(name)
            for block in self._read(db, row):
                if source.read(len(block)) != block:
                    raise ValueError('目标已有同名不同内容的备份：' + name)
            if source.read(1):
                raise ValueError('目标已有同名不同内容的备份：' + name)

    def merge_into(self, target, exclude=()):
        """Merge immutable restore points while the installer has stopped backup writers."""
        if not self.path.exists():
            return
        with self._connect() as src, target._connect(write=True) as dest:
            for row in src.execute('SELECT * FROM points ORDER BY created,name'):
                name = row['name']
                if name in exclude:
                    continue
                match = dest.execute('SELECT * FROM points WHERE name=?', (name,)).fetchone()
                expected = (row['size'], row['digest'])
                if match:
                    if (match['size'], match['digest']) != expected:
                        raise ValueError('目标已有同名不同内容的增量备份：' + name)
                    for _ in self._read(src, row):
                        pass
                    for _ in target._read(dest, match):
                        pass
                else:
                    target._insert(dest, name, row['created'], json.loads(row['metadata']),
                                   self._read(src, row), expected)
                    # The UI reports bytes added when this backup was created on its original disk.
                    dest.execute('UPDATE points SET added=? WHERE name=?', (row['added'], name))
