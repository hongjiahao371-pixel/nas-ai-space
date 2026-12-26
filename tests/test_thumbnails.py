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

    def test_compact_cards_preserve_full_size_and_reuse_existing_cache(self):
        def render(compact):
            return thumbnails.cached(self.settings, self.file, 640, "image", self.render, compact=compact)
        small = render(True)
        with Image.open(small) as im:
            self.assertEqual(im.size, (256, 512))
        small.write_bytes(small.read_bytes()[:100])
        self.assertEqual(render(True), small)
        with Image.open(small) as im:
            im.verify()
        full = render(False)
        self.assertNotEqual(full, small)
        with Image.open(full) as im:
            self.assertEqual(im.size, (320, 640))
        self.assertEqual(render(True), full)
        self.assertEqual(self.render.call_count, 3)
        # A configured edge below the card maximum is never enlarged.
        configured = thumbnails.cached(self.settings, self.file, 320, "image", self.render, compact=True)
        self.assertEqual(self.get(), configured)
        self.assertEqual(self.render.call_count, 4)

    def test_card_covers_physical_pixels_even_before_indexing_orientation(self):
        def render(width, height):
            return thumbnails.cached(self.settings, self.file, 640, "image", self.render,
                                     compact=True, box=(width, height))
        # The 2:1 JPEG becomes 1:2 after EXIF. The card needs 274px across.
        with Image.open(render(200, 145)) as im:
            self.assertEqual(im.size, (256, 512))
        with Image.open(render(274, 145)) as im:
            self.assertEqual(im.size, (320, 640))
        self.assertEqual(self.render.call_count, 2)

    def test_odd_jpegs_reduce_by_long_edge_without_distorting_panoramas(self):
        dest = self.settings.cache_dir / "output.jpg"
        for w, h, expected in [(4097, 593, (512, 74)), (591, 4097, (74, 512)),
                               (2173, 1217, (512, 287)), (390, 237, (390, 237))]:
            Image.new("RGB", (w, h), "orange").save(self.source)
            with Image.open(self.source) as im:
                thumbnails.reduce_image(im, dest, 512)
                if max(w, h) == 4097:
                    self.assertLessEqual(max(im.size), 513)
            with Image.open(dest) as out:
                self.assertEqual(out.size, expected)
                self.assertGreater(out.getpixel((0, 0))[0], 245)

    def test_rebuild_truncated_cache_and_never_publish_partial_output(self):
        path = self.get()
        complete = path.read_bytes()
        for payload in (b"", complete[:80], b"broken" * 90):
            path.write_bytes(payload)
            self.assertEqual(self.get().read_bytes(), complete)
        self.assertEqual(self.render.call_count, 4)
        path.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "不完整"):
            self.get(lambda src, dest, *args: dest.write_bytes(b"partial"))
        self.assertEqual(path.read_bytes(), b"")
        self.assertEqual(self.get().read_bytes(), complete)

    def test_big_png_orientation_and_transparent_edge(self):
        source = self.settings.cache_dir / "frame.png"
        image = Image.new("RGBA", (1920, 960), (255, 0, 0, 0))
        image.paste((0, 0, 255, 255), (0, 0, 961, 960))
        exif = Image.Exif()
        exif[274] = 6
        image.save(source, exif=exif)
        out = source.with_suffix(".jpg")
        create_thumbnail(source, out, "image", 320)
        with Image.open(out) as result:
            self.assertEqual(result.size, (160, 320))
            self.assertGreater(result.getpixel((80, 60))[2], 230)
            self.assertLess(result.getpixel((80, 270))[0], 24)

    def test_fast_video_probe_short_clip_timeout_and_dark_fallback(self):
        import subprocess
        source = self.settings.cache_dir / "frame.mp4"
        source.touch()
        out = source.with_suffix(".jpg")
        for failure in ("black", "timeout", "empty", "ok"):
            calls = []
            def render(cmd, **kwargs):
                calls.append(cmd)
                if len(calls) == 1 and failure == "timeout":
                    raise subprocess.TimeoutExpired(cmd, 10)
                if len(calls) != 1 or failure != "empty":
                    color = "black" if len(calls) == 1 and failure == "black" else "white"
                    Image.new("RGB", (160, 90), color).save(cmd[-1])
                return subprocess.CompletedProcess(cmd, 0)
            with patch("app.services.extractors.ffmpeg_input_args", return_value=[]), \
                    patch("app.services.extractors.shutil.which", return_value="ffmpeg"), \
                    patch("app.services.extractors.subprocess.run", side_effect=render):
                create_thumbnail(source, out, "video", 320)
            self.assertEqual(len(calls), 1 if failure == "ok" else 2)
            self.assertNotIn("-ss", calls[0])
            if len(calls) > 1:
                self.assertIn("-ss", calls[1])
            with Image.open(out) as result:
                self.assertGreater(result.getpixel((80, 45))[0], 240)
