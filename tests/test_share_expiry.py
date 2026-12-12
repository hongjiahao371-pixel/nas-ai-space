"""Consistent UTC delivery status across managers, guests, media and queues."""
import asyncio
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient


NOW = datetime(2050, 1, 1, tzinfo=timezone.utc)
EXPIRED = "2050-01-01T08:00:00+08:00"
FUTURE = "2050-01-01T08:00:30+08:00"
AMBIGUOUS = "2099-01-01T12:00:00"


class ShareExpiryTests(unittest.TestCase):
    def setUp(self):
        from app import main
        from app.config import settings
        from app.database import Database
        from app.services import share_cloud_cache, workspaces
        from app.services.scanner import scan_library

        class Clock(datetime):
            instant = NOW

            @classmethod
            def now(cls, tz=None):
                return cls.instant.astimezone(tz)

        self.clock = Clock
        for module in (main, workspaces, share_cloud_cache):
            self.enterContext(patch.object(module, "datetime", Clock))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        library = root / "library"
        library.mkdir()
        (library / "source.mp4").write_bytes(b"source")
        self.settings = replace(
            settings, data_dir=root, cache_dir=root / "cache", scan_root=library, scan_roots=(library,),
            share_cache_endpoint="http://127.0.0.1:1", share_cache_bucket="private",
            share_cache_access_key="fixture", share_cache_secret_key="fixture",
        )
        self.db = Database(root / "test.db")
        self.db.initialize()
        self.addCleanup(self.db.close)
        scan_library(self.db, self.db.create_library("Test", str(library)), lambda *_: None, lambda: False)
        self.video = self.db.fetchone("SELECT * FROM files WHERE name='source.mp4'")
        self.owner = self.db.create_user("owner", "Owner", "fixture", "owner", [])["id"]
        self.ws = workspaces.WorkspaceService(self.db)
        self.project = self.ws.create_project("Delivery", "", "#123456", self.owner)["id"]
        self.asset = self.ws.create_asset(self.project, self.video, None, "Camera", self.owner)
        self.version = self.asset["cover_version_id"]
        self.cache = share_cloud_cache.ShareCloudCache(self.db, self.settings)
        self.cache.client = Mock()
        self.cache.purge = Mock()
        self.tasks = SimpleNamespace(share_cloud_cache=self.cache, quiescing=False,
                                     submit_unique=AsyncMock(return_value=(1, False)), retry=AsyncMock())
        self.actor = {"role": "owner", "user_id": self.owner}
        state = SimpleNamespace(database=self.db, workspaces=self.ws, tasks=self.tasks, workspace_tickets={})
        self.enterContext(patch.object(main, "state", state))
        self.enterContext(patch.object(main, "settings", self.settings))
        self.enterContext(patch.dict(main.app.dependency_overrides, {main.require_auth: lambda: self.actor}))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def link(self, expiry=None, enabled=True):
        share, token = self.ws.create_share(
            self.project, self.asset["id"], "Review", "", expiry, True, True, False, "Review", "", self.owner,
            {"version_id": self.version, "cloud_quality": "480p", "cloud_revision": "v1", "file_watermark": True},
        )
        if not enabled:
            self.ws.set_share_enabled(share["id"], False)
        return share["id"], token

    def update_expiry(self, sid, value):
        self.db.execute("UPDATE share_links SET expires_at=? WHERE id=?", (value, sid))

    def toggle(self, sid, value):
        return self.client.put(f"/api/shares/{sid}/enabled", params={"enabled": value})

    def test_server_clock_status_and_enabled_preference_are_distinct(self):
        cases = [
            (None, True, None), ("", True, None), (None, False, None),
            (FUTURE, True, 30000), (FUTURE, False, 30000), ("2049-12-31T19:00:30-05:00", True, 30000),
            ("2050-01-01T00:00:00.000001Z", True, 1), (EXPIRED, True, 0), (EXPIRED, False, 0),
            ("2049-12-31T23:59:59.999999Z", True, 0), (AMBIGUOUS, True, 0), ("damaged", True, 0),
        ]
        expected = {self.link(stamp, enabled)[0]: (enabled, left) for stamp, enabled, left in cases}
        response = self.client.get(f"/api/projects/{self.project}")
        self.assertEqual(response.status_code, 200, response.text)
        items = response.json()["shares"]
        self.assertEqual(len(items), len(expected))
        for item in items:
            enabled, left = expected[item["id"]]
            self.assertEqual(item["enabled"], int(enabled))
            self.assertIs(item["expired"], left == 0)
            self.assertIs(item["active"], enabled and left != 0)
            self.assertEqual(item["expires_in_ms"], left)
            self.assertNotIn("token_hash", item)
        self.clock.instant += timedelta(seconds=30)
        self.assertFalse(any(x["active"] and x["expires_in_ms"] is not None for x in self.ws.list_shares(self.project)))

    def test_creation_rejects_invalid_naive_and_elapsed_preserves_subseconds(self):
        path = f"/api/projects/{self.project}/shares"
        for expiry in (EXPIRED, AMBIGUOUS, " ", "2099-01-01", "2099-02-30T00:00:00Z",
                       "2099-01-01T00:00:00+08:60", "9999-12-31T23:59:59-02:00", "0001-01-01T00:00:00+02:00"):
            with self.subTest(expiry=expiry):
                result = self.client.post(path, json={"name": "Guest", "expires_at": expiry})
                self.assertEqual(result.status_code, 400, result.text)
        self.assertEqual(self.ws.list_shares(self.project), [])
        result = self.client.post(path, json={"name": "Guest", "expires_at": "2050-01-01T08:00:00.150+08:00"})
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json()["expires_at"], "2050-01-01T00:00:00.150000+00:00")
        self.assertEqual(self.ws.list_shares(self.project)[0]["expires_in_ms"], 150)

    def test_enabling_rechecks_database_under_write_lock_and_closing_remains_allowed(self):
        sid, _ = self.link(FUTURE, False)
        stale = self.ws.share(sid)
        self.update_expiry(sid, EXPIRED)
        with patch.object(self.ws, "share", return_value=stale):
            result = self.toggle(sid, True)
        self.assertEqual(result.status_code, 409)
        self.assertEqual(self.ws.share(sid)["enabled"], 0)
        self.assertEqual(self.db.fetchall("SELECT * FROM audit_log WHERE action='share.enabled'"), [])
        self.assertEqual(self.toggle(sid, False).status_code, 200)
        self.cache.purge.assert_called_once_with(sid)
        self.update_expiry(sid, "")
        self.assertEqual(self.toggle(sid, True).status_code, 200)
        self.assertTrue(self.ws.list_shares(self.project)[0]["active"])

    def test_pinned_version_preserves_unlimited_link_and_archive_guard(self):
        self.ws.add_version(self.asset["id"], self.video, "New", "", self.owner)
        self.link(EXPIRED)
        sid, _ = self.link("")
        with self.assertRaisesRegex(ValueError, "生效"):
            self.ws.update_version(self.version, {"archived": True})
        self.ws.set_share_enabled(sid, False)
        self.ws.update_version(self.version, {"archived": True})
        result = self.toggle(sid, True)
        self.assertEqual(result.status_code, 409)
        self.assertIn("恢复", result.text)
        self.ws.update_version(self.version, {"archived": False})
        self.assertEqual(self.toggle(sid, True).status_code, 200)

    def test_expired_disabled_and_invalid_links_block_guest_background_and_retry(self):
        from app.services.watermark_delivery import plan_batch

        for expiry, enabled in ((EXPIRED, True), (AMBIGUOUS, True), ("bad", True), (FUTURE, False)):
            sid, token = self.link(expiry, enabled)
            url = f"/api/shares/{sid}"
            self.assertEqual(self.client.post(f"/api/public/shares/{token}", json={}).status_code, 404)
            self.assertIsNone(self.ws.share(sid)["last_access_at"])
            for endpoint in ("/watermarks", "/cloud-cache"):
                self.assertEqual(self.client.get(url + endpoint).status_code, 409)
                self.assertEqual(self.client.post(url + endpoint).status_code, 409)
            self.assertEqual(self.client.post(url + f"/cloud-cache/versions/{self.version}").status_code, 409)
            self.assertEqual(self.client.put(url + "/cloud-cache", json={"quality": "720p"}).status_code, 409)
            self.assertEqual(self.ws.share_options(sid)["cloud_quality"], "480p")
            self.assertEqual(plan_batch(self.db, self.settings, {"share_id": sid}), ([], None))
            with self.assertRaises(ValueError):
                self.cache._share(sid)
            with self.db.connect() as conn, self.assertRaises(ValueError):
                self.cache._check_link_revision(conn, sid, "v1", "480p")
            self.assertEqual(self.client.put(url + "/cloud-cache", json={"quality": ""}).status_code, 200)
        self.tasks.submit_unique.assert_not_awaited()
        self.assertFalse(self.cache.client.mock_calls)

    def test_task_center_and_deferred_watermarks_stop_on_expiry(self):
        from app import main

        sid, _ = self.link(FUTURE)
        stale = self.ws.share(sid)
        self.update_expiry(sid, EXPIRED)
        asyncio.run(main._queue_watermarks(stale, [(self.version, "key")]))
        self.tasks.submit_unique.assert_not_awaited()
        for kind in ("share_watermark", "share_watermark_batch", "share_cloud_cache"):
            tid = self.db.create_task(kind, {"share_id": sid}, user_id=self.owner)
            self.db.fail_task(tid, "failed")
            self.assertEqual(self.client.post(f"/api/tasks/{tid}/retry").status_code, 409)
            self.assertEqual(self.db.get_task(tid)["status"], "failed")
        self.tasks.retry.assert_not_awaited()
        self.update_expiry(sid, None)
        self.assertEqual(self.client.post(f"/api/tasks/{tid}/retry").status_code, 202)
        self.tasks.retry.assert_awaited_once_with(tid)

    def test_expiry_during_cloud_checks_does_not_schedule_or_modify_configuration(self):
        from app import main

        sid, _ = self.link(FUTURE)
        path = f"/api/shares/{sid}/cloud-cache"

        def expire(*args, **kwargs):
            self.update_expiry(sid, EXPIRED)
            return {"videos": [{"version_id": self.version}]}

        with patch.object(main, "_validate_share_cache_config", side_effect=expire):
            self.assertEqual(self.client.put(path, json={"quality": "720p"}).status_code, 409)
        self.assertEqual(self.ws.share_options(sid)["cloud_quality"], "480p")
        self.update_expiry(sid, FUTURE)
        with patch.object(self.cache, "progress", side_effect=expire):
            self.assertEqual(self.client.post(path + f"/versions/{self.version}").status_code, 409)
        self.tasks.submit_unique.assert_not_awaited()

    def test_shared_media_ticket_and_cached_url_never_outlive_share(self):
        from app import main

        sid, token = self.link(FUTURE)
        url = main._workspace_ticket(self.video["path"], "video/mp4", "source.mp4", share_token=token,
                                     share_asset_id=self.asset["id"], share_version_id=self.version)
        key = "nas-ai-space/video-cache/test.mp4"
        self.db.execute("""INSERT INTO cloud_cache_objects(object_key,backend,version_id,quality,fingerprint,size,ready)
                         VALUES (?,?,?,'480p','object',6,1)""", (key, self.cache.backend, self.version))
        self.db.execute("INSERT INTO cloud_cache_links VALUES (?,?,'2099-01-01T00:00:00Z')", (sid, key))
        self.cache.client.generate_presigned_url.return_value = "signed"
        self.assertEqual(self.cache.signed_url(sid, key), "signed")
        self.assertEqual(self.cache.client.generate_presigned_url.call_args.kwargs["ExpiresIn"], 30)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.clock.instant += timedelta(seconds=25)
        self.assertEqual(self.cache.signed_url(sid, key), "")
        self.clock.instant += timedelta(seconds=5)
        self.assertEqual(self.cache.signed_url(sid, key), "")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.cache.client.generate_presigned_url.assert_called_once()
