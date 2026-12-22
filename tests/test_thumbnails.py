"""Exercise the shared indexer and grid thumbnail cache with real image decodes."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from app.services import thumbnails
from app.services.extractors import create_thumbnail
from app.services.multimodal import MultimodalService


class ThumbnailTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = SimpleNamespace(cache_dir=Path(tmp.name), thumbnail_size=320)
        self.source = Path(tmp.name) / "first.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (2400, 1200), "red").save(self.source, exif=exif)
        stat = self.source.stat()
        self.file = dict(path=str(self.source), mtime_ns=stat.st_mtime_ns, size=stat.st_size, kind="image")
        self.render = Mock(wraps=create_thumbnail)

    def get(self, renderer=None):
        return thumbnails.cached(self.settings, self.file, 320, "image", renderer or self.render)

    def test_parallel_exif_and_revision(self):
        barrier = Barrier(5)

        def load(_):
            barrier.wait(timeout=10)
            return self.get()

        with ThreadPoolExecutor(max_workers=5) as pool:
            paths = list(pool.map(load, range(5)))
        self.assertEqual(len(set(paths)), 1)
        self.render.assert_called_once()
        with Image.open(paths[0]) as im:
            self.assertEqual(im.size, (160, 320))
            self.assertNotIn(274, im.getexif())
        Image.new("RGB", (600, 600)).save(self.source)
        self.assertNotEqual(self.get(), paths[0])
        self.assertEqual(self.render.call_count, 2)

    def test_no_partial_image_when_renderer_fails_or_source_changes(self):
        def fail(source, dest, *_):
            dest.write_bytes(b"partial")
            raise OSError("temporary failure")

        with self.assertRaises(OSError):
            self.get(fail)

        def stale(source, dest, *_):
            dest.write_bytes(b"partial")
            Image.new("RGB", (200, 100)).save(source)

        with self.assertRaisesRegex(ValueError, "变动"):
            self.get(stale)
        self.assertFalse(list(self.settings.cache_dir.rglob("preview.jpg")))
        self.assertFalse(list(self.settings.cache_dir.rglob(".thumbnail-*")))
        with Image.open(self.get()) as im:
            self.assertEqual(im.size, (200, 100))

    def test_multimodal_prefill_reuses_rotated_thumbnail_and_skips_low_disk(self):
        service = object.__new__(MultimodalService)
        service.settings = self.settings
        with patch("app.services.thumbnails.shutil.disk_usage", return_value=SimpleNamespace(free=100)):
            next(service.media_inputs(self.file, self.source, self.source.parent))
        self.assertFalse((self.settings.cache_dir / "thumbnails").exists())
        with patch("app.services.thumbnails.shutil.disk_usage", return_value=SimpleNamespace(free=2**31)):
            next(service.media_inputs(self.file, self.source, self.source.parent))
        with Image.open(self.get()) as im:
            self.assertEqual(im.size, (160, 320))
        self.render.assert_not_called()

    def test_stale_index_metadata_cannot_poison_browser(self):
        thumbnails.prefill(self.settings, {**self.file, "size": 0}, Image.new("RGB", (600, 300)))
        self.get()
        self.render.assert_called_once()
