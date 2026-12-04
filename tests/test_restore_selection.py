import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.database import Database

spec = importlib.util.spec_from_file_location('restore_input', Path(__file__).resolve().parents[1] / 'scripts/restore-input.py')
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


class RestoreSelectionTests(unittest.TestCase):
    def test_rotation_and_same_name_replacement_allow_retry(self):
        for name in ('nas-ai-space-20260101-000000.db', 'recovery-original.tar'):
            for replaced in (False, True):
                with self.subTest(name=name, replaced=replaced), tempfile.TemporaryDirectory() as folder:
                    data = Path(folder)
                    directory = data / 'backups'
                    if name.endswith('.tar'):
                        directory /= 'recovery'
                    directory.mkdir(parents=True)
                    old = directory / name
                    old.write_bytes(b'selected')
                    marker = old.with_suffix('.json' if name.endswith('.tar') else '.db.verified')
                    marker.write_bytes(b'checked')
                    helper.restore_input('hold', data, 'test-old', name)
                    old.unlink()
                    marker.unlink()
                    if replaced:
                        old.write_bytes(b'new safety copy')
                    helper.restore_input('failure', data, 'test-old', name)
                    self.assertEqual(old.read_bytes(), b'new safety copy' if replaced else b'selected')
                    retry = old.with_name(old.stem+'-retry-test-old'+old.suffix) if replaced else old
                    self.assertEqual(retry.read_bytes(), b'selected')
                    self.assertEqual(retry.with_suffix(marker.suffix if name.endswith('.tar') else '.db.verified').read_bytes(), b'checked')
                    self.assertFalse(list((data / 'backups').glob('.restore-input-*')))

    def test_copy_only_volume_releases_input_after_success(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(helper.os, 'link', side_effect=OSError('no hard links')):
            data = Path(folder)
            (data/'backups').mkdir()
            source = data/'backups/nas-ai-space-test.db'
            source.write_bytes(b'original')
            helper.restore_input('hold', data, 'test-copy', source.name)
            source.unlink()
            held = data/'backups/.restore-input-test-copy/backups'/source.name
            self.assertEqual(held.read_bytes(), b'original')
            helper.restore_input('success', data, 'test-copy', source.name)
            self.assertFalse(held.exists())
            self.assertFalse(source.exists())

    def test_same_instant_backup_names_are_independent(self):
        with patch('app.database.datetime') as clock:
            clock.now.return_value.strftime.return_value = '20260101-123456-000000'
            self.assertEqual(len({Database.backup_filename() for _ in range(10)}), 10)
