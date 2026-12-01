import stat
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo, ZIP_STORED

from app.services.eip_preview import render_eip, unpack_raw


class EipPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'sample.eip'
        self.stage = self.root / 'stage'
        self.stage.mkdir()

    def package(self, items):
        with ZipFile(self.source, 'w', ZIP_STORED) as archive:
            for name, data in items:
                archive.writestr(name, data)

    def test_only_raw_member_is_copied_and_original_remains_unchanged(self):
        self.package([('0.NEF', b'original-raw'), ('CaptureOne/Settings/Image.cos', b'not interpreted'),
                      ('profile.icc', b'not interpreted')])
        original = self.source.read_bytes()
        target = unpack_raw(self.source, self.stage)
        self.assertEqual(target.name, 'source.nef')
        self.assertEqual(target.read_bytes(), b'original-raw')
        self.assertEqual(list(self.stage.iterdir()), [target])
        self.assertEqual(original, self.source.read_bytes())

    def test_ambiguous_or_missing_raw_is_rejected(self):
        for items in [[('0.nef', b'a'), ('1.cr2', b'b')], [('nested.eip', b'zip')], [('thumb.jpg', b'jpg')]]:
            self.package(items)
            with self.subTest(items=items), self.assertRaisesRegex(ValueError, '仅包含一张'):
                unpack_raw(self.source, self.stage)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_unsafe_paths_links_and_duplicate_members_are_rejected(self):
        link = ZipInfo('linked.nef')
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for member in ['../outside.nef', '/absolute.nef', 'C:/host.nef', 'dir\\file.nef', link]:
            self.package([(member, b'raw')])
            with self.subTest(member=member), self.assertRaisesRegex(ValueError, '结构无效'):
                unpack_raw(self.source, self.stage)
        self.package([('0.NEF', b'a'), ('0.nef', b'b')])
        with self.assertRaisesRegex(ValueError, '结构无效'):
            unpack_raw(self.source, self.stage)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_size_and_member_limits(self):
        self.package([('0.nef', b'raw'), ('settings.cos', b'settings')])
        for name, value in [('MAX_PACKAGE_BYTES', 1), ('MAX_UNPACKED_BYTES', 5), ('MAX_MEMBERS', 1)]:
            with self.subTest(limit=name), patch('app.services.eip_preview.' + name, value):
                with self.assertRaisesRegex(ValueError, '超过'):
                    unpack_raw(self.source, self.stage)

    def test_corruption_and_invalid_raw_fail_without_replacing_previous_preview(self):
        self.package([('0.nef', b'invalid-raw')])
        preview = self.root / 'preview.jpg'
        preview.write_bytes(b'previous-preview')
        with self.assertRaisesRegex(ValueError, '不支持或已损坏'):
            render_eip(self.source, preview, 320)
        self.assertEqual(preview.read_bytes(), b'previous-preview')
        self.assertEqual(list(self.root.glob('.eip-*')), [])
        data = self.source.read_bytes().replace(b'invalid-raw', b'corrupt-raw')
        self.source.write_bytes(data)
        with self.assertRaisesRegex(ValueError, '无法读取'):
            unpack_raw(self.source, self.stage)

    def test_worker_timeout_does_not_replace_preview_or_leave_staging_files(self):
        self.package([('0.nef', b'raw')])
        preview = self.root / 'preview.jpg'
        preview.write_bytes(b'previous-preview')
        with patch('app.services.eip_preview.subprocess.run', side_effect=subprocess.TimeoutExpired('worker', 65)):
            with self.assertRaisesRegex(ValueError, '超时'):
                render_eip(self.source, preview, 320)
        self.assertEqual(preview.read_bytes(), b'previous-preview')
        self.assertEqual(list(self.root.glob('.eip-*')), [])

    def test_parallel_requests_share_one_decoder_slot(self):
        active = 0
        peak = 0
        lock = threading.Lock()

        def decode(*args):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(.03)
            with lock:
                active -= 1

        with patch('app.services.eip_preview._render_eip', side_effect=decode), ThreadPoolExecutor(4) as pool:
            jobs = [pool.submit(render_eip, self.source, self.root / f'{i}.jpg', 320) for i in range(4)]
            for job in jobs:
                job.result(timeout=3)
        self.assertEqual(peak, 1)


if __name__ == '__main__':
    unittest.main()
