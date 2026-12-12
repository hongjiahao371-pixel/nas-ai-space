"""Cleanup is bound to a single, permanently deleted delivery, including late writers."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from app.config import settings
from app.database import Database, utc_now
from app.services import share_watermarks as wm
from app.services.share_cloud_cache import ShareCloudCache
from app.services.workspaces import WorkspaceService


class DeletedWatermarkCacheTests(unittest.TestCase):
    def setUp(self):
        from app import main

        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.settings = replace(settings, data_dir=self.root, cache_dir=self.root / "cache",
                                share_cache_endpoint="", share_cache_bucket="")
        self.cache = self.settings.cache_dir / "share-watermarks"
        self.source = self.root / "original.png"
        Image.new("RGB", (240, 160), "white").save(self.source)
        self.original = self.source.read_bytes()
        self.db = Database(self.root / "test.db")
        self.db.initialize()
        self.addCleanup(self.db.close)
        self.ws = WorkspaceService(self.db)
        self.owner = self.db.create_user("owner", "Owner", "fixture", "owner", [])["id"]
        self.project = self.ws.create_project("Review", "", "#123456", self.owner)["id"]
        library = self.db.create_library("library", str(self.root))["id"]
        file_id = self.db.execute(
            """INSERT INTO files(library_id,path,relative_path,name,extension,kind,size,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (library, str(self.source), self.source.name, self.source.name, ".png", "image",
             len(self.original), utc_now(), utc_now()),
        )
        self.file = self.db.get_file(file_id)
        self.asset = self.ws.create_asset(self.project, self.file, None, "Proof", self.owner)
        self.version = self.ws.version(self.asset["cover_version_id"])
        self.cloud = ShareCloudCache(self.db, self.settings)
        tasks = SimpleNamespace(share_cloud_cache=self.cloud)
        state = SimpleNamespace(database=self.db, workspaces=self.ws, tasks=tasks)
        self.enterContext(patch.object(main, "state", state))
        self.enterContext(patch.object(main, "settings", self.settings))
        self.enterContext(patch.dict(main.app.dependency_overrides, {
            main.require_auth: lambda: {"role": "owner", "user_id": self.owner},
        }))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def link(self):
        share, _ = self.ws.create_share(
            self.project, self.asset["id"], "Proof", "", None, False, False, False, "REVIEW", "", self.owner,
            {"file_watermark": True},
        )
        sid = share["id"]
        return sid, wm.watermark_copy(self.db, self.settings, self.ws.share(sid, with_options=True), self.version)

    def delete(self, sid):
        self.ws.set_share_enabled(sid, False)
        path = f"/api/shares/{sid}"
        revision = self.client.get(path + "/settings").json()["revision"]
        result = self.client.request("DELETE", path, json={"confirm": True, "revision": revision})
        self.assertEqual(result.status_code, 200, result.text)

    def test_delete_removes_only_target_after_commit(self):
        sid, copy = self.link()
        other, sibling = self.link()
        for share, item in ((sid, copy), (other, sibling)):
            wm.prepare_share_watermark(self.db, self.settings, share, self.version["id"], item.key)
            self.assertTrue(wm.watermark_ready(item))
        self.assertFalse(wm.cleanup_deleted_watermarks(self.db, self.settings, sid))
        self.ws.set_share_enabled(sid, False)
        self.assertFalse(wm.cleanup_deleted_watermarks(self.db, self.settings, sid))
        self.assertTrue(wm.watermark_ready(copy))
        old = copy.destination.parent / "previous.720p.mp4"
        old.write_bytes(b"obsolete")
        (copy.destination.parent / "external").symlink_to(sibling.destination.parent, target_is_directory=True)
        (copy.destination.parent / "original").symlink_to(self.source)
        self.delete(sid)
        self.assertFalse((self.cache / str(sid)).exists())
        self.assertTrue(wm.cleanup_deleted_watermarks(self.db, self.settings, sid))
        self.assertTrue(wm.watermark_ready(sibling))
        self.assertEqual(self.original, self.source.read_bytes())

    def test_busy_local_writer_finishes_then_removes_its_outputs(self):
        sid, copy = self.link()
        started, release = Event(), Event()
        render = wm._render_watermark

        def paused(*args):
            started.set()
            self.assertTrue(release.wait(10))
            render(*args)

        with patch.object(wm, "_render_watermark", side_effect=paused), ThreadPoolExecutor(1) as workers:
            job = workers.submit(wm.prepare_share_watermark, self.db, self.settings, sid, self.version["id"], copy.key)
            try:
                self.assertTrue(started.wait(10))
                self.delete(sid)
                self.assertTrue(copy.destination.parent.is_dir())
            finally:
                release.set()
            job.result(timeout=10)
        self.assertFalse((self.cache / str(sid)).exists())
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_late_cloud_failure_and_stale_task_cannot_recreate_directory(self):
        sid, copy = self.link()
        share = self.ws.share(sid, with_options=True)

        def fail_after_delete(item, *args, **kwargs):
            self.assertEqual(kwargs["ensure_quality"], "480p")
            self.delete(sid)
            item.destination.parent.mkdir(parents=True, exist_ok=True)
            item.destination.write_bytes(b"partial")
            raise InterruptedError

        with patch("app.services.share_cloud_cache.indexed_source_path"), \
                patch.object(wm, "render_watermark", side_effect=fail_after_delete) as render:
            with self.assertRaises(InterruptedError):
                self.cloud._rendition(share, self.version, self.file, "480p", lambda *_: None, lambda: False)
            self.assertFalse((self.cache / str(sid)).exists())
            with self.assertRaises(ValueError):
                self.cloud._rendition(share, self.version, self.file, "480p", lambda *_: None, lambda: False)
            render.assert_called_once()
        wm.prepare_share_watermark(self.db, self.settings, sid, self.version["id"], copy.key)
        self.assertFalse((self.cache / str(sid)).exists())

    def test_symlink_at_share_root_or_cache_boundary_is_not_followed(self):
        sid, _ = self.link()
        self.delete(sid)
        outside = self.root / "outside"
        for anchor in (self.settings.cache_dir, self.cache, self.cache / str(sid)):
            with self.subTest(anchor=anchor):
                anchor.parent.mkdir(parents=True, exist_ok=True)
                target = outside / anchor.name
                sentinel = target / (self.cache / str(sid)).relative_to(anchor) / "sentinel"
                sentinel.parent.mkdir(parents=True, exist_ok=True)
                sentinel.write_bytes(self.original)
                anchor.symlink_to(target, target_is_directory=True)
                with self.assertLogs(wm.__name__, level="WARNING"):
                    self.assertFalse(wm.cleanup_deleted_watermarks(self.db, self.settings, sid))
                self.assertEqual(sentinel.read_bytes(), self.original)
                anchor.unlink()

    def test_malformed_ids_never_select_a_path(self):
        for invalid in ("..", "1/../2", 0, -1, True):
            with self.subTest(invalid=invalid):
                self.assertFalse(wm.cleanup_deleted_watermarks(self.db, self.settings, invalid))
