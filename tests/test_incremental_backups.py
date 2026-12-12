import hashlib
import os
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from app.services.backup_store import BackupStore


class IncrementalBackupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = BackupStore(self.root / 'store')
        self.blocks = [os.urandom(16384) for _ in range(20)]

    def save(self, number, blocks, retain=2):
        return self.store.save(f'nas-ai-space-{number}.db', {'verified': True}, iter(blocks), retain)

    def exported(self, store, name):
        destination = self.root / 'exported.db'
        store.export(name, destination)
        return destination.read_bytes()

    def test_expired_base_and_copy_back_to_existing_store(self):
        a = self.save(1, self.blocks)
        destination = BackupStore(self.root/'second disk')
        self.store.merge_into(destination)
        change = [os.urandom(16384), *self.blocks[1:]]
        b = self.save(2, change)
        c = self.save(3, [*change[:-1], os.urandom(16384)])
        self.assertEqual(b['added_bytes'], 16384)
        self.assertEqual(c['reused_bytes'], 19 * 16384)
        self.assertEqual(len(self.store.list()), 2)
        self.assertEqual(self.exported(self.store, b['name']), b''.join(change))
        empty_disk = BackupStore(self.root / 'empty disk')
        self.store.merge_into(empty_disk)
        for copied, source in zip(empty_disk.list(), self.store.list(), strict=True):
            self.assertEqual((copied['name'], copied['added_bytes']), (source['name'], source['added_bytes']))
        self.store.merge_into(destination)
        destination.merge_into(self.store)
        self.assertEqual(self.exported(self.store, a['name']), b''.join(self.blocks))
        self.assertEqual(len(destination.list()), 3)

    def test_failed_or_concurrent_captures_publish_only_complete_points(self):
        first = self.save(0, self.blocks, 6)
        def interrupted():
            yield os.urandom(8192)
            raise OSError('test interrupted')
        with self.assertRaises(OSError):
            self.save(1, interrupted())
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda i: self.save(i, self.blocks, 6), range(2, 6)))
        self.assertEqual(len(self.store.list()), 5)
        self.assertTrue(all(p['added_bytes'] == 0 for p in results))
        self.assertEqual(self.exported(self.store, first['name']), b''.join(self.blocks))
        with sqlite3.connect(self.store.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM blocks').fetchone()[0], 20)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_corrupt_shared_block_preserves_existing_export_and_stops_capture(self):
        first = self.save(1, self.blocks)
        with sqlite3.connect(self.store.path) as db:
            db.execute('UPDATE blocks SET body=? WHERE hash=?', (b'broken', hashlib.sha256(self.blocks[0]).digest()))
        destination = self.root/'existing.db'
        destination.write_bytes(b'previously exported')
        with self.assertRaisesRegex(ValueError, '损坏'):
            self.store.export(first['name'], destination)
        self.assertEqual(destination.read_bytes(), b'previously exported')
        with self.assertRaises(ValueError):
            self.save(2, self.blocks, 1)
        self.assertEqual([p['name'] for p in self.store.list()], [first['name']])


    def test_concurrent_first_captures(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda i: self.save(i, self.blocks, 4), range(4)))
        self.assertEqual(sum(p['added_bytes'] for p in results), sum(map(len, self.blocks)))
        self.assertEqual(len(self.store.list()), 4)

    def test_move_between_plain_and_incremental_points(self):
        copy = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/backup-location-copy.py'))['copy_points']
        name = self.save(1, self.blocks)['name']
        plain = self.root/'plain'
        plain.mkdir()
        target = plain/name
        target.write_bytes(b''.join(self.blocks))
        copy(plain, self.store.path.parent)
        self.assertFalse((self.store.path.parent/name).exists())
        copy(self.store.path.parent, plain)
        self.assertFalse(BackupStore(plain).list())
        target.write_bytes(b'different backup')
        for source, dest in [(plain, self.store.path.parent), (self.store.path.parent, plain)]:
            with self.assertRaisesRegex(ValueError, '同名不同内容'):
                copy(source, dest)
        self.assertEqual(target.read_bytes(), b'different backup')
