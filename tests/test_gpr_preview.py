import hashlib
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from app.services import extractors, gpr_preview


class GprPreviewTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.photo = self.root / ' GoPro 原片.gpr'
        self.photo.write_bytes(b'incomplete photo')
        self.preview = self.root / 'preview.jpg'

    def test_original_and_alias_never_overwritten(self):
        self.preview.symlink_to(self.photo)
        for target in (self.photo, self.preview):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, '覆盖原片'):
                gpr_preview.render_gpr(self.photo, target, 300)
        self.assertEqual(self.photo.read_bytes(), b'incomplete photo')

    def test_limits_fail_before_spawning_worker(self):
        with patch.object(gpr_preview.subprocess, 'Popen') as worker:
            for size in (0, 4097):
                with self.assertRaises(ValueError):
                    gpr_preview.render_gpr(self.photo, self.preview, size)
            with patch.object(gpr_preview, '_MAX_SOURCE_BYTES', 2), self.assertRaisesRegex(ValueError, '预览限制'):
                gpr_preview.render_gpr(self.photo, self.preview, 300)
            worker.assert_not_called()

    def test_coordinate_accepts_both_hemispheres_and_rejects_invalid_fields(self):
        convert = gpr_preview._coordinate
        self.assertEqual(convert((2, 30, 0), "S", "N", "S", 90), -2.5)
        self.assertEqual(convert((2, 30, 0), "W", "E", "W", 180), -2.5)
        self.assertEqual(convert((0, 0, 0), "N", "N", "S", 90), 0.0)
        for parts, ref in (((1, 0, 0), "?"), ((91, 0, 0), "N"), ((90, 0, 1), "N"),
                           ((1, 60, 0), "N"), ((float("nan"), 0, 0), "S"), ((1,), "N")):
            self.assertIsNone(convert(parts, ref, "N", "S", 90))

    def test_unreadable_optional_metadata_returns_no_location(self):
        self.assertEqual(gpr_preview._source_metadata(self.photo), {})

    def test_failed_decoder_preserves_previous_preview(self):
        self.preview.write_bytes(b'old preview')
        with patch.object(gpr_preview.shutil, 'which', return_value=shutil.which('false') or '/bin/false'):
            with self.assertRaisesRegex(ValueError, '无法解码'):
                gpr_preview.render_gpr(self.photo, self.preview, 300)
        self.assertEqual(self.preview.read_bytes(), b'old preview')
        self.assertFalse(list(self.root.glob('.gpr-*')))

    def test_thumbnail_dispatch_uses_final_destination(self):
        with patch.object(extractors.shutil, 'which', return_value='/test/gpr_tools'), patch.object(extractors, 'render_gpr') as render:
            extractors.create_thumbnail(self.photo, self.preview, 'image', 640)
            render.assert_called_once_with(self.photo, self.preview, 640)

    @unittest.skipUnless(os.environ.get('NAS_AI_TEST_GPR_SAMPLE') and shutil.which('gpr_tools'), 'needs an external original .GPR and the built decoder')
    def test_external_photo_to_jpeg_preserves_original_and_dimensions(self):
        self.photo.write_bytes(Path(os.environ['NAS_AI_TEST_GPR_SAMPLE']).read_bytes())
        original = hashlib.sha256(self.photo.read_bytes()).digest()
        width, height = gpr_preview.render_gpr(self.photo, self.preview, 640)
        with Image.open(self.preview) as im:
            im.load()
            self.assertEqual(im.format, 'JPEG')
            self.assertEqual(max(im.size), 640)
            self.assertGreater(max(width, height), 640)
            self.assertAlmostEqual(width / height, im.width / im.height, places=2)
            self.assertGreater(max(hi-lo for lo, hi in im.getextrema()), 20)
        self.assertEqual(hashlib.sha256(self.photo.read_bytes()).digest(), original)
