"""Exercise delivery caching with the real encoder and an in-memory object store."""
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import Mock, patch


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and FFprobe required")
class CloudProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "camera.mp4"
            subprocess.run([
                "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=240x136:r=10:d=0.4",
                "-f", "lavfi", "-i", "sine=duration=0.4", "-threads", "2", "-c:v", "libx264",
                "-pix_fmt", "yuv420p", "-c:a", "aac", str(source),
            ], check=True, timeout=30)
            cls.video = source.read_bytes()

    def setUp(self):
        from app.config import settings
        from app.database import Database
        from app.services import proxy
        from app.services.scanner import scan_library
        from app.services.share_cloud_cache import ShareCloudCache
        from app.services.workspaces import WorkspaceService

        self.proxy = proxy
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        library = root / "library"
        library.mkdir()
        self.source = library / "original.mp4"
        self.source.write_bytes(self.video)
        (library / "damaged.mp4").write_bytes(b"invalid MP4")
        self.settings = replace(
            settings, data_dir=root, scan_root=library, scan_roots=(library,), upload_root=root / "uploads",
            cache_dir=root / "cache", share_cache_endpoint="http://127.0.0.1:1", share_cache_bucket="fixture",
            share_cache_access_key="fixture", share_cache_secret_key="fixture",
        )
        self.db = Database(root / "test.db")
        self.db.initialize()
        lib = self.db.create_library("Test", str(library))
        scan_library(self.db, lib, lambda *_: None, lambda: False)
        self.good = self.db.fetchone("SELECT * FROM files WHERE name='original.mp4'")
        self.bad = self.db.fetchone("SELECT * FROM files WHERE name='damaged.mp4'")
        self.ws = WorkspaceService(self.db)
        self.project = self.ws.create_project("Delivery", "", "#123456", None)["id"]
        self.cache = ShareCloudCache(self.db, self.settings)
        self.store = {}
        self.cache.client = Mock()
        self.cache.client.put_object.side_effect = self.put_object
        self.enterContext(patch.object(self.cache, "_anonymous_denied", return_value=True))

    def put_object(self, *, Key, Body, **kwargs):
        if Key.endswith(".mp4"):
            self.assertEqual(kwargs["ContentType"], "video/mp4")
            self.store[Key] = Body.read()

    def share(self, asset_id=None, **options):
        link, _ = self.ws.create_share(
            self.project, asset_id, "Review", "", None, False, False, False, options.pop("watermark_text", ""), "", None,
            {"cloud_quality": "480p", "cloud_revision": "first", **options},
        )
        return link["id"]

    def prepare(self, share_id, cancelled=lambda: False):
        return self.cache.prepare(share_id, lambda *_: None, cancelled, expected_revision="first")

    def generate(self, version_id, revision=None):
        return self.proxy.generate_proxy(self.db, self.settings, version_id, lambda *_: None, lambda: False, revision)

    def test_cold_cache_uses_pinned_version_and_manual_regeneration_still_works(self):
        asset = self.ws.create_asset(self.project, self.good, None, "Sample", None)
        version = asset["cover_version_id"]
        newer = self.ws.add_version(asset["id"], self.bad, "Newer", "", None)
        share_id = self.share(asset["id"], version_id=version)
        self.assertFalse(self.proxy.needs_browser_proxy(self.source))
        self.assertFalse(self.ws.version(version)["proxy_path"])
        self.assertEqual(self.prepare(share_id)["ready"], 1)
        self.assertFalse(self.ws.version(newer["id"])["proxy_path"])
        base = Path(self.ws.version(version)["proxy_path"])
        low = self.proxy.low_bitrate_path(base, "480p")
        key = self.cache.object_for(share_id, version, "480p", low)
        self.assertEqual(self.store, {key: low.read_bytes()})
        self.assertNotEqual(self.store[key], self.video)
        self.assertEqual(self.source.read_bytes(), self.video)
        with patch.object(self.proxy, "_render_project_proxy", wraps=self.proxy._render_project_proxy) as render:
            self.assertEqual(self.prepare(share_id)["uploaded"], 0)
            render.assert_not_called()
            self.generate(version)
            render.assert_called_once()

    def test_automatic_projects_and_library_share_one_render_per_revision(self):
        revision = f"{self.good['size']}:{self.good['mtime_ns']}"
        versions = []
        for name in ("One", "Two"):
            project = self.ws.create_project(name, "", "#123456", None)
            asset = self.ws.create_asset(project["id"], self.good, None, name, None)
            versions.append(asset["cover_version_id"])
        gate = Barrier(3)

        def prepare(version):
            gate.wait(timeout=5)
            if version is None:
                return self.proxy.generate_library_proxy(self.settings, self.good, revision, lambda: False)
            return Path(self.generate(version, revision)["proxy_path"])

        with patch.object(self.proxy, "_render_video_proxy", wraps=self.proxy._render_video_proxy) as render, \
                patch.object(self.proxy, "_render_low_bitrate", wraps=self.proxy._render_low_bitrate) as low, \
                ThreadPoolExecutor(max_workers=3) as pool:
            paths = list(pool.map(prepare, [None, *versions]))
            self.assertEqual(render.call_count, 1)
            self.assertEqual(low.call_count, 2)
            for path in paths[1:]:
                self.assertEqual(path.read_bytes(), paths[0].read_bytes())
                for quality in ("480p", "720p"):
                    self.assertEqual(self.proxy.low_bitrate_path(path, quality).read_bytes(),
                                     self.proxy.low_bitrate_path(paths[0], quality).read_bytes())
            self.generate(versions[0])
            self.assertEqual(render.call_count, 2)
        self.assertEqual(self.source.read_bytes(), self.video)

    def test_direct_video_generates_only_requested_quality_and_rechecks_before_publish(self):
        revision = f"{self.good['size']}:{self.good['mtime_ns']}"
        base = self.proxy.library_proxy_path(self.settings, self.good, revision)

        def generate(quality, cancelled=lambda: False):
            return self.proxy.generate_library_proxy(self.settings, self.good, revision, cancelled, quality=quality)

        with self.assertRaises(InterruptedError):
            generate("720p", lambda: True)
        with self.assertRaises(ValueError):
            generate("../720p")
        path = generate("480p")
        self.assertTrue(self.proxy.usable_proxy(path))
        self.assertFalse(base.exists())
        self.assertFalse(self.proxy.low_bitrate_path(base, "720p").exists())

        def changed(source, output, *args, **kwargs):
            output.write_bytes(b"partial")
            self.source.write_bytes(self.video + b"changed")

        with patch.object(self.proxy, "_render_low_bitrate", side_effect=changed):
            with self.assertRaises(ValueError):
                generate("720p")
        self.assertFalse(self.proxy.low_bitrate_path(base, "720p").exists())
        with self.assertRaises(ValueError):
            generate("480p")

    def test_missing_quality_is_regenerated_without_replacing_main_proxy(self):
        asset = self.ws.create_asset(self.project, self.good, None, "Sample", None)
        version = asset["cover_version_id"]
        base = Path(self.generate(version)["proxy_path"])
        low, high = (self.proxy.low_bitrate_path(base, quality) for quality in ("480p", "720p"))
        retained = [(p.stat().st_mtime_ns, p.read_bytes()) for p in (base, high)]
        low.unlink()
        with patch.object(self.proxy, "_render_project_proxy", wraps=self.proxy._render_project_proxy) as render:
            self.assertEqual(self.prepare(self.share(asset["id"]))["ready"], 1)
            render.assert_not_called()
        self.assertEqual(retained, [(p.stat().st_mtime_ns, p.read_bytes()) for p in (base, high)])
        self.assertEqual(list(self.store.values()), [low.read_bytes()])

    def test_protected_missing_quality_uses_only_the_watermarked_copy(self):
        from app.services.share_watermarks import watermark_copy

        asset = self.ws.create_asset(self.project, self.good, None, "Sample", None)
        version = asset["cover_version_id"]
        plain = Path(self.generate(version)["proxy_path"])
        share_id = self.share(asset["id"], file_watermark=True, watermark_resolution="480p", watermark_text="PROOF")
        self.assertEqual(self.prepare(share_id)["ready"], 1)
        copy = watermark_copy(self.db, self.settings, self.cache._share(share_id), self.ws.version(version))
        low = self.proxy.low_bitrate_path(copy.destination, "480p")
        self.assertEqual(list(self.store.values()), [low.read_bytes()])
        self.assertNotEqual(low.read_bytes(), self.proxy.low_bitrate_path(plain, "480p").read_bytes())
        low.unlink()
        with patch.object(self.proxy, "_render_low_bitrate", wraps=self.proxy._render_low_bitrate) as render:
            self.assertEqual(self.prepare(share_id)["ready"], 1)
            render.assert_called_once()
            self.assertEqual(render.call_args.args[0], copy.destination)
        self.assertEqual(list(self.store.values()), [low.read_bytes()])
        self.assertFalse(self.proxy.low_bitrate_path(copy.destination, "720p").exists())

    def test_concurrent_automatic_preview_and_cloud_cache_share_one_encode(self):
        asset = self.ws.create_asset(self.project, self.good, None, "Sample", None)
        version = asset["cover_version_id"]
        share_id = self.share(asset["id"])
        revision = f"{self.good['size']}:{self.good['mtime_ns']}"
        start = Barrier(2)

        def automatic():
            start.wait(timeout=10)
            return self.generate(version, revision)

        with patch.object(self.proxy, "_render_project_proxy", wraps=self.proxy._render_project_proxy) as render:
            with ThreadPoolExecutor(max_workers=1) as pool:
                preview = pool.submit(automatic)
                start.wait(timeout=10)
                self.assertEqual(self.prepare(share_id)["ready"], 1)
                base = Path(preview.result(timeout=30)["proxy_path"])
            render.assert_called_once()
        self.assertEqual(list(self.store.values()), [self.proxy.low_bitrate_path(base, "480p").read_bytes()])

    def test_cancel_close_or_scope_change_during_encoding_prevents_upload(self):
        original = self.proxy._render_project_proxy
        for action in ("cancel", "close", "move", "replace"):
            with self.subTest(action=action):
                folder = self.ws.create_folder(self.project, action, None)["id"]
                asset = self.ws.create_asset(self.project, self.good, folder, "Sample", None)
                share_id = self.share(scope="folder", folder_id=folder)
                stop = Event()

                def change_during_render(*args, **kwargs):
                    outputs = original(*args, **kwargs)
                    if action == "cancel":
                        stop.set()
                    elif action == "close":
                        self.ws.set_share_enabled(share_id, False)
                    elif action == "move":
                        self.ws.update_asset(asset["id"], {"folder_id": None}, partial=True)
                    else:
                        self.ws.add_version(asset["id"], self.bad, "Changed", "", None)
                    return outputs

                with patch.object(self.proxy, "_render_project_proxy", side_effect=change_during_render) as render:
                    if action == "cancel":
                        with self.assertRaises(InterruptedError):
                            self.prepare(share_id, stop.is_set)
                    else:
                        with self.assertRaises((ValueError, InterruptedError)):
                            self.prepare(share_id)
                    render.assert_called_once()
                self.assertEqual(self.store, {})
                self.assertFalse(self.db.fetchall("SELECT * FROM cloud_cache_links"))

    def test_repair_reuploads_one_protected_object_and_keeps_other_references(self):
        first, second = [
            self.ws.create_asset(self.project, self.good, None, title, None)["cover_version_id"]
            for title in ("Original", "Other")
        ]
        share_id = self.share(file_watermark=True, watermark_text="Preview", watermark_resolution="480p")
        self.assertEqual(self.prepare(share_id)["uploaded"], 2)
        links = self.db.fetchall("SELECT * FROM cloud_cache_links ORDER BY object_key")
        selected = self.db.fetchone("SELECT object_key FROM cloud_cache_objects WHERE version_id=?", (first,))["object_key"]
        original = dict(self.store)
        del self.store[selected]
        self.cache.client.put_object.reset_mock()
        result = self.cache.prepare(share_id, lambda *_: None, lambda: False, "first", repair_version=first)
        self.assertEqual(result, {"uploaded": 1, "ready": 1, "missing": 0})
        writes = [call.kwargs["Key"] for call in self.cache.client.put_object.call_args_list]
        self.assertEqual([key for key in writes if key.endswith(".mp4")], [selected])
        self.assertEqual(self.store, original)
        self.assertEqual(len(self.db.fetchall("SELECT * FROM cloud_cache_objects")), 2)
        self.assertEqual(self.db.fetchone("SELECT * FROM cloud_cache_links WHERE object_key<>?", (selected,)),
                         next(item for item in links if item["object_key"] != selected))
        self.assertEqual(self.cache.progress(share_id)["ready"], 2)
        self.assertEqual(self.source.read_bytes(), self.video)

    def test_repair_rechecks_scope_and_total_quota_before_writing(self):
        folder = self.ws.create_folder(self.project, "Review", None)["id"]
        a, b = [self.ws.create_asset(self.project, self.good, folder, title, None) for title in ("A", "B")]
        share_id = self.share(scope="folder", folder_id=folder)
        self.prepare(share_id)
        quota = self.db.fetchone("SELECT sum(size) AS bytes FROM cloud_cache_objects")["bytes"] - 1
        self.cache.client.put_object.reset_mock()
        with patch("app.services.share_cloud_cache.MAX_SHARE_BYTES", quota), self.assertRaises(ValueError):
            self.cache.prepare(share_id, lambda *_: None, lambda: False, "first", a["cover_version_id"])
        self.db.set_setting("share_cache_limits", {"max_assets": 2, "max_object_bytes": 1048576, "max_share_bytes": 1048576})
        with patch.object(self.cache, "_fingerprint", return_value=(1048576, "file")), self.assertRaisesRegex(ValueError, "单分享"):
            self.cache.prepare(share_id, lambda *_: None, lambda: False, "first", a["cover_version_id"])
        with patch.object(self.cache, "_fingerprint", return_value=(1048577, "file")), self.assertRaisesRegex(ValueError, "单个文件"):
            self.cache.prepare(share_id, lambda *_: None, lambda: False, "first", a["cover_version_id"])
        self.ws.update_asset(a["id"], {"folder_id": None}, partial=True)
        with self.assertRaises(ValueError):
            self.cache.prepare(share_id, lambda *_: None, lambda: False, "first", a["cover_version_id"])
        with self.assertRaises(ValueError):
            self.cache.prepare(share_id, lambda *_: None, lambda: False, "old", b["cover_version_id"])
        self.cache.client.put_object.assert_not_called()

    def test_bad_video_does_not_block_the_other_delivery(self):
        good = self.ws.create_asset(self.project, self.good, None, "Valid", None)
        bad = self.ws.create_asset(self.project, self.bad, None, "Bad", None)
        self.assertEqual(self.ws.list_assets(self.project)["items"][0]["id"], bad["id"])
        share_id = self.share()
        result = self.prepare(share_id)
        self.assertEqual(result["ready"], 1)
        self.assertEqual(result["missing"], 1)
        good_version = good["cover_version_id"]
        proxy_path = Path(self.ws.version(good_version)["proxy_path"])
        low = self.proxy.low_bitrate_path(proxy_path, "480p")
        self.assertEqual(self.store, {self.cache.object_for(share_id, good_version, "480p", low): low.read_bytes()})
        self.assertFalse(self.ws.version(bad["cover_version_id"])["proxy_path"])
