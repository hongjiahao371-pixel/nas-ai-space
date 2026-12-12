"""Manager-only cloud delivery progress over isolated storage and task records."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient


class CloudProgressTests(unittest.TestCase):
    def setUp(self):
        from app import main
        from app.config import settings
        from app.database import Database
        from app.services.scanner import scan_library
        from app.services.share_cloud_cache import ShareCloudCache
        from app.services.workspaces import WorkspaceService

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        library = root / "library"
        library.mkdir()
        (library / "source.mp4").write_bytes(b"source")
        (library / "notes.txt").write_text("notes")
        self.settings = replace(
            settings, data_dir=root, cache_dir=root / "cache", scan_root=library, scan_roots=(library,),
            upload_root=root / "uploads", share_cache_endpoint="http://127.0.0.1:1", share_cache_bucket="private",
            share_cache_access_key="fixture", share_cache_secret_key="fixture",
        )
        self.db = Database(root / "test.db")
        self.db.initialize()
        lib = self.db.create_library("Test", str(library))
        scan_library(self.db, lib, lambda *_: None, lambda: False)
        self.video = self.db.fetchone("SELECT * FROM files WHERE name='source.mp4'")
        self.notes = self.db.fetchone("SELECT * FROM files WHERE name='notes.txt'")
        self.owner = self.db.create_user("owner", "Owner", "fixture", "owner", [])["id"]
        self.member = self.db.create_user("member", "Member", "fixture", "member", [])["id"]
        self.ws = WorkspaceService(self.db)
        self.project = self.ws.create_project("Delivery", "", "#123456", self.owner)["id"]
        self.asset = self.ws.create_asset(self.project, self.video, None, "Camera", self.owner)
        self.version = self.asset["cover_version_id"]
        self.cache = ShareCloudCache(self.db, self.settings)
        self.actor = {"role": "owner", "user_id": self.owner}
        state = SimpleNamespace(database=self.db, workspaces=self.ws, tasks=SimpleNamespace(share_cloud_cache=self.cache))
        self.enterContext(patch.object(main, "state", state))
        self.enterContext(patch.dict(main.app.dependency_overrides, {main.require_auth: lambda: self.actor}))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def share(self, asset_id=None, **options):
        link, _ = self.ws.create_share(
            self.project, asset_id, "Review", "", None, False, False, False, "PRIVATE", "", self.owner,
            {"cloud_quality": "480p", "cloud_revision": "current", **options},
        )
        self.path = f"/api/shares/{link['id']}/cloud-cache"
        return link["id"]

    def report(self):
        response = self.client.get(self.path)
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()
        self.assertEqual(set(item), {"quality", "total", "ready", "active", "status", "progress"})
        self.assertLessEqual(0, item["progress"])
        self.assertLessEqual(item["progress"], 1)
        return item

    def cached(self, share_id, version_id, *, quality="480p", protected=False):
        from app.services.proxy import low_bitrate_path
        from app.services.share_watermarks import watermark_copy

        key = f"nas-ai-space/video-cache/PRIVATE-{share_id}-{version_id}-{quality}.mp4"
        if protected:
            copy = watermark_copy(self.db, self.settings, self.cache._share(share_id), self.ws.version(version_id))
            base = copy.destination
        else:
            base = self.settings.cache_dir / str(version_id) / "proxy.mp4"
            self.db.execute("UPDATE asset_versions SET proxy_path=? WHERE id=?", (str(base), version_id))
        base.parent.mkdir(parents=True, exist_ok=True)
        base.write_bytes(b"prepared")
        low = low_bitrate_path(base, quality)
        low.write_bytes(b"rendition")
        size, fingerprint = self.cache._fingerprint(low)
        self.db.execute(
            """INSERT INTO cloud_cache_objects(object_key,backend,version_id,quality,fingerprint,size,ready)
               VALUES (?,?,?,?,?,?,1)""",
            (key, self.cache.backend, version_id, quality, copy.key if protected else fingerprint, size),
        )
        self.db.execute("INSERT INTO cloud_cache_links VALUES (?,?,?)", (share_id, key, "2099-01-01T00:00:00Z"))
        return low

    def test_only_managers_can_read_an_enabled_configured_unexpired_share(self):
        share = self.share()
        self.actor.update(user_id=self.member, role="member")
        self.assertEqual(self.client.get(self.path).status_code, 404)
        self.ws.set_member(self.project, self.member, "editor")
        self.assertEqual(self.client.get(self.path).status_code, 403)
        self.ws.set_member(self.project, self.member, "manager")
        self.assertEqual(self.report()["total"], 1)
        with patch.object(self.cache, "origin", ""):
            self.assertEqual(self.client.get(self.path).status_code, 409)
        self.ws.set_share_enabled(share, False)
        self.assertEqual(self.client.get(self.path).status_code, 409)
        self.ws.set_share_enabled(share, True)
        self.db.execute("UPDATE share_links SET expires_at='2000-01-01T00:00:00Z' WHERE id=?", (share,))
        self.assertEqual(self.client.get(self.path).status_code, 409)
        self.share(cloud_quality="")
        self.assertEqual(self.client.get(self.path).status_code, 409)
        self.assertEqual(self.client.get("/api/shares/99999/cloud-cache").status_code, 404)

    def test_task_state_is_private_indexed_and_scoped_to_the_current_revision(self):
        share = self.share()
        # Re-open an older history containing a malformed payload and unrelated active jobs.
        self.db.execute("DROP INDEX idx_tasks_cloud_share_revision")
        self.db.execute("INSERT INTO tasks(type,payload_json,created_at) VALUES ('share_cloud_cache','{','2026')")
        for sid, revision in ((share, "old"), (share + 1, "current")):
            self.db.create_task("share_cloud_cache", {"share_id": sid, "revision": revision})
        self.db.initialize()
        with patch.object(self.db, "fetchone", wraps=self.db.fetchone) as queries:
            self.assertEqual(self.report(), {"quality": "480p", "total": 1, "ready": 0,
                                             "active": False, "status": "idle", "progress": 0})
        query = next(c for c in queries.call_args_list if "FROM tasks" in c.args[0])
        plan = self.db.fetchall("EXPLAIN QUERY PLAN " + query.args[0], query.args[1])
        self.assertTrue(any("idx_tasks_cloud_share_revision" in row["detail"] for row in plan), plan)
        payload = {"share_id": share, "revision": "current"}
        task = self.db.create_task("share_cloud_cache", payload)
        self.assertEqual(self.report()["status"], "queued")
        self.db.start_task(task)
        self.db.update_task(task, .45, "PRIVATE /internal/video.mp4")
        self.assertEqual(self.report(), {"quality": "480p", "total": 1, "ready": 0,
                                         "active": True, "status": "running", "progress": .45})
        self.db.fail_task(task, "PRIVATE https://example.invalid/?key=fixture")
        self.assertEqual(self.report()["status"], "failed")
        later = self.db.create_task("share_cloud_cache", payload)
        self.db.cancel_task(later)
        self.assertEqual(self.report()["status"], "cancelled")
        self.db.reset_task(task)
        self.assertEqual(self.report()["status"], "queued")
        self.db.execute("UPDATE tasks SET finished_at='2000-01-01' WHERE id=?", (later,))
        self.db.finish_task(task)
        self.assertEqual(self.report()["status"], "completed")
        legacy = self.share(cloud_revision="")
        self.db.create_task("share_cloud_cache", {"share_id": legacy})
        self.assertEqual(self.report()["status"], "queued")

    def test_live_folder_counts_only_deliverable_videos_and_limits_asset_scope(self):
        folder = self.ws.create_folder(self.project, "Public", None)["id"]
        nested = self.ws.create_folder(self.project, "Nested", folder)["id"]
        share = self.share(scope="folder", folder_id=folder)
        self.assertEqual(self.report()["total"], 0)
        self.ws.create_asset(self.project, self.notes, nested, "Notes", self.owner)
        self.ws.update_asset(self.asset["id"], {"folder_id": nested}, partial=True)
        self.cached(share, self.version)
        task = self.db.create_task("share_cloud_cache", {"share_id": share, "revision": "current"})
        self.db.finish_task(task)
        self.assertEqual(self.report(), {"quality": "480p", "total": 1, "ready": 1,
                                         "active": False, "status": "completed", "progress": 1})
        self.ws.update_asset(self.asset["id"], {"folder_id": None}, partial=True)
        self.assertEqual(self.report(), {"quality": "480p", "total": 0, "ready": 0,
                                         "active": False, "status": "completed", "progress": 0})
        for i in range(20):
            self.ws.create_asset(self.project, self.video, nested, str(i), self.owner)
        response = self.client.get(self.path)
        self.assertEqual(response.status_code, 409)
        self.assertIn("20", response.json()["detail"])

    def test_version_quality_expiry_and_rendition_identity_must_match(self):
        share = self.share(self.asset["id"])
        self.cached(share, self.version, quality="720p")
        self.assertEqual(self.report()["ready"], 0)
        low = self.cached(share, self.version)
        self.assertEqual(self.report()["ready"], 1)
        self.ws.add_version(self.asset["id"], self.video, "New cover", "", self.owner)
        self.assertEqual(self.report()["ready"], 0)
        pinned = self.share(self.asset["id"], version_id=self.version)
        self.assertEqual(self.report()["ready"], 0)
        self.db.execute(
            """INSERT INTO cloud_cache_links(share_id,object_key,expires_at)
               SELECT ?,object_key,'2099-01-01T00:00:00Z' FROM cloud_cache_objects
               WHERE version_id=? AND quality='480p'""", (pinned, self.version),
        )
        self.assertEqual(self.report()["ready"], 1)
        self.db.execute("UPDATE cloud_cache_links SET expires_at='2000-01-01T00:00:00Z' WHERE share_id=?", (pinned,))
        self.assertEqual(self.report()["ready"], 0)
        self.db.execute("UPDATE cloud_cache_links SET expires_at='2099-01-01T00:00:00Z' WHERE share_id=?", (pinned,))
        low.write_bytes(b"new rendition")
        self.assertEqual(self.report()["ready"], 0)

    def test_protected_status_matches_the_watermark_recipe_without_opening_media(self):
        share = self.share(file_watermark=True)
        self.cached(share, self.version, protected=True)
        with patch.object(Path, "open", side_effect=AssertionError("unexpected file content read")), \
                patch.object(self.cache, "signed_url", side_effect=AssertionError("unexpected URL")):
            self.assertEqual(self.report()["ready"], 1)
        self.db.execute("UPDATE share_links SET watermark_text='Different' WHERE id=?", (share,))
        self.assertEqual(self.report()["ready"], 0)
