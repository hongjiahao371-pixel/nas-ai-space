"""Admin cache inventory against an isolated database and an offline S3 client."""
import io
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient


PATH = "/api/settings/cloud-cache/objects"
PREFIX = "nas-ai-space/video-cache/"
PAST = "2001-01-01T00:00:00Z"
FUTURE = "2099-01-01T00:00:00Z"


class CloudInventoryTests(unittest.TestCase):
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
        self.source = library / "Footage.mp4"
        self.source.write_bytes(b"camera-original")
        self.db = Database(root / "test.db")
        self.db.initialize()
        self.addCleanup(self.db.close)
        scan_library(self.db, self.db.create_library("Test", str(library)), lambda *_: None, lambda: False)
        self.file = self.db.fetchone("SELECT * FROM files WHERE name='Footage.mp4'")
        self.owner = self.db.create_user("owner", "Owner", "fixture", "owner", [])["id"]
        self.ws = WorkspaceService(self.db)
        self.project = self.ws.create_project("Café", "", "#123456", self.owner)["id"]
        self.cache = ShareCloudCache(self.db, replace(
            settings, share_cache_endpoint="http://127.0.0.1:1", share_cache_bucket="private",
            share_cache_access_key="fixture", share_cache_secret_key="fixture",
        ))
        self.cache.client = Mock()
        self.actor = {"role": "owner", "user_id": self.owner}
        state = SimpleNamespace(database=self.db, tasks=SimpleNamespace(share_cloud_cache=self.cache))
        self.enterContext(patch.object(main, "state", state))
        self.enterContext(patch.dict(main.app.dependency_overrides, {main.require_auth: lambda: self.actor}))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def test_probe_requires_admin_and_configuration_and_no_overlap(self):
        path = "/api/settings/cloud-cache/probe"
        with patch.dict(self.actor, role="member"):
            self.assertEqual(self.client.post(path).status_code, 403)
        with self.cache._testing:
            self.assertEqual(self.client.post(path).status_code, 409)
        self.cache.settings = replace(self.cache.settings, share_cache_access_key="")
        self.assertEqual(self.client.post(path).status_code, 409)
        self.assertIn("访问凭据", self.client.get("/api/settings/cloud-cache").json()["setup_hint"])
        self.cache.client.put_object.assert_not_called()

    def test_probe_reads_exact_bytes_removes_only_temporary_version_and_protects_data(self):
        path = "/api/settings/cloud-cache/probe"
        old = self.register()
        store = self.cache.client
        store.put_object.return_value = {"VersionId": "own-test-version"}
        store.get_object.side_effect = lambda **kw: {"Body": io.BytesIO(store.put_object.call_args.kwargs["Body"])}
        with patch.object(self.cache, "_anonymous_denied", return_value=True):
            report = self.client.post(path).json()
        self.assertTrue(report["ok"])
        params = store.put_object.call_args.kwargs
        self.assertEqual(len(params["Body"]), 32)
        self.assertEqual(params["IfNoneMatch"], "*")
        self.assertTrue(params["Key"].startswith(PREFIX + "access-check-"))
        self.assertNotEqual(params["Key"], old)
        self.assertNotIn(params["Key"], str(report))
        store.delete_object.assert_called_once_with(Bucket="private", Key=params["Key"], VersionId="own-test-version")
        self.assertEqual(self.cache.summary()["objects"], 1)

    def test_failed_probe_reports_sanitized_stage_and_never_deletes_unconfirmed_writes(self):
        path = "/api/settings/cloud-cache/probe"
        store = self.cache.client
        store.put_object.side_effect = RuntimeError("secret-url")
        response = self.client.post(path)
        self.assertNotIn("secret-url", response.text)
        self.assertEqual(response.json()["stage"], "write")
        store.delete_object.assert_not_called()
        store.put_object.side_effect = None
        store.get_object.return_value = {"Body": io.BytesIO(b"wrong")}
        self.assertEqual(self.client.post(path).json()["stage"], "read")
        store.delete_object.assert_called_once()
        store.get_object.side_effect = lambda **kw: {"Body": io.BytesIO(store.put_object.call_args.kwargs["Body"])}
        with patch.object(self.cache, "_anonymous_denied", return_value=False):
            self.assertEqual(self.client.post(path).json()["stage"], "privacy")
        store.delete_object.side_effect = RuntimeError("secret-url")
        with patch.object(self.cache, "_anonymous_denied", return_value=True):
            response = self.client.post(path)
        self.assertNotIn("secret-url", response.text)
        self.assertEqual(response.json()["stage"], "cleanup")
        self.assertEqual(store.delete_object.call_count, 3)

    def test_limits_require_admin_and_apply_without_purging_existing_objects(self):
        url = "/api/settings/cloud-cache"
        path = url + "/limits"
        mib = 1024 * 1024
        self.register()
        limits = {"max_assets": 3, "max_object_bytes": 50*mib, "max_share_bytes": 80*mib}
        self.assertEqual(self.client.get(url).json()["limits"], {
            "max_assets": 20, "max_object_bytes": 512*mib, "max_share_bytes": 4096*mib,
        })
        with patch.dict(self.actor, role="member"):
            self.assertEqual(self.client.put(path, json=limits).status_code, 403)
        for update in ({"max_assets": True}, {"max_assets": 101}, {"max_object_bytes": 0},
                       {"max_share_bytes": 49*mib}, {"max_object_bytes": 51*mib+1}, {"max_share_bytes": 65536*mib}):
            self.assertEqual(self.client.put(path, json=limits | update).status_code, 422)
        self.assertEqual(self.client.put(path, json=limits).json(), limits)
        report = self.client.get(url).json()
        self.assertEqual(report["limits"], limits)
        self.assertEqual(report["objects"], 1)
        self.cache.client.delete_object.assert_not_called()

    def register(self, name="Camera", *, size=100, ready=1, backend=None, key=None):
        asset = self.ws.create_asset(self.project, self.file, None, name, self.owner)
        version = asset["cover_version_id"]
        key = key or f"{PREFIX}PRIVATE-{version}.mp4"
        self.db.execute(
            """INSERT INTO cloud_cache_objects(object_key,backend,version_id,quality,fingerprint,size,ready,idle_at)
               VALUES (?,?,?,'480p','fingerprint',?,?,?)""",
            (key, backend or self.cache.backend, version, size, ready, PAST),
        )
        return key

    def link(self, key, *, expiry=FUTURE, enabled=True, share_expiry=None, quality="480p"):
        share, _ = self.ws.create_share(
            self.project, None, "Client", "", share_expiry, False, False, False, "", "", self.owner,
            {"cloud_quality": quality},
        )
        if not enabled:
            self.db.execute("UPDATE share_links SET enabled=0 WHERE id=?", (share["id"],))
        self.db.execute("INSERT INTO cloud_cache_links(share_id,object_key,expires_at) VALUES (?,?,?)",
                        (share["id"], key, expiry))
        return share["id"]

    def inventory(self, **params):
        response = self.client.get(PATH, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        for private in ("PRIVATE-", "private", "fixture", PREFIX, "fingerprint", str(self.source)):
            self.assertNotIn(private, response.text)
        return response.json()

    def item_path(self):
        return PATH + "/" + self.inventory()["items"][0]["id"]

    def test_admin_only_configuration_and_parameters(self):
        self.register()
        self.actor["role"] = "admin"
        path = self.item_path()
        self.actor["role"] = "member"
        self.assertEqual(self.client.get(PATH).status_code, 403)
        self.assertEqual(self.client.delete(path).status_code, 403)
        self.actor["role"] = "owner"
        for params in ({"state": "bogus"}, {"limit": 0}, {"limit": 101}, {"offset": -1}, {"q": "x" * 201}):
            self.assertEqual(self.client.get(PATH, params=params).status_code, 422)
        self.cache.settings = replace(self.cache.settings, share_cache_access_key="")
        self.assertEqual(self.client.get(PATH).status_code, 409)
        self.assertEqual(self.client.delete(path).status_code, 409)
        self.assertFalse(self.cache.client.mock_calls)

    def test_search_page_counts_and_backend_isolation(self):
        self.assertEqual(self.inventory()["items"], [])
        self.register("Other", backend="another-service")
        self.register("100%_Test", size=123)
        self.link(self.register("Camera", size=42))
        self.register("Movie", ready=0, size=1)
        counts = {"objects": 3, "bytes": 166, "active": 1, "idle": 1, "pending": 1, "idle_bytes": 123}
        result = self.inventory(q="cafe\u0301", limit=1, offset=1)
        self.assertEqual((result["total"], result["limit"], result["offset"]), (3, 1, 1))
        self.assertEqual(result["counts"], counts)
        item, = result["items"]
        self.assertEqual(item["title"], "Camera")
        self.assertEqual(item["version_number"], 1)
        self.assertEqual(item["quality"], "480p")
        self.assertEqual(item["references"], 1)
        self.assertEqual(self.inventory(state="active")["items"], [item])
        self.assertEqual(self.inventory(q="fOoTaGe.MP4")["total"], 3)
        self.assertEqual(self.inventory(q="%_")["total"], 1)
        self.assertEqual(self.inventory(state="idle", q="test")["counts"], counts)
        self.assertEqual(self.inventory(state="pending")["items"][0]["title"], "Movie")
        self.assertEqual(self.inventory(offset=3)["items"], [])
        self.assertEqual(self.client.delete(PATH + "/unknown").status_code, 404)
        self.assertFalse(self.cache.client.mock_calls)

    def test_live_references_rechecked_before_delete(self):
        key = self.register()
        path = self.item_path()
        self.link(key, expiry=PAST)
        self.link(key, enabled=False)
        self.link(key, share_expiry=PAST)
        self.link(key, quality="720p")
        self.link(key, quality="")
        self.assertEqual(self.inventory()["items"][0]["state"], "idle")
        first = self.link(key, share_expiry="2097-01-01T00:00:00Z")
        second = self.link(key, expiry="2098-01-01T00:00:00Z")
        item, = self.inventory()["items"]
        self.assertEqual(item["references"], 2)
        self.assertEqual(item["expires_at"], "2098-01-01T00:00:00Z")
        self.assertIsNone(item["idle_at"])
        self.db.execute("DELETE FROM share_links WHERE id=?", (first,))
        self.assertEqual(self.client.delete(path).status_code, 409)
        self.cache.client.delete_object.assert_not_called()
        self.db.execute("UPDATE share_links SET enabled=0 WHERE id=?", (second,))
        self.assertEqual(self.client.delete(path).json(), {"ok": True})
        self.cache.client.delete_object.assert_called_once_with(Bucket="private", Key=key)
        self.assertEqual(self.client.delete(path).status_code, 404)
        self.assertEqual(self.db.fetchall("SELECT * FROM cloud_cache_links"), [])
        self.assertEqual(self.db.fetchall("PRAGMA foreign_key_check"), [])
        self.assertEqual(self.source.read_bytes(), b"camera-original")
        self.assertEqual(self.db.fetchone("SELECT count(*) n FROM asset_versions")["n"], 1)
        self.assertNotIn(key, str(self.db.fetchall("SELECT * FROM audit_log")))

    def test_pending_and_unmanaged_keys_are_protected(self):
        self.register(ready=0)
        self.register(key="outside/file.mp4")
        self.register(key=PREFIX + "../unrelated.mp4")
        self.register(key=PREFIX + "unrelated.txt")
        items = self.inventory(state="pending")["items"]
        self.assertEqual(len(items), 4)
        for item in items:
            self.assertEqual(self.client.delete(PATH + "/" + item["id"]).status_code, 409)
        self.cache.client.delete_object.assert_not_called()

    def test_failure_is_retryable_after_project_removal(self):
        key = self.register()
        self.link(key)
        self.db.execute("DELETE FROM projects WHERE id=?", (self.project,))
        path = self.item_path()
        self.cache.client.delete_object.side_effect = [Exception("PRIVATE-" + key), {}]
        response = self.client.delete(path)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn(key, response.text)
        self.assertIn("重试", response.text)
        self.assertEqual(self.db.fetchone("SELECT ready FROM cloud_cache_objects")["ready"], -1)
        self.assertEqual(self.item_path(), path)
        self.assertEqual(self.client.delete(path).json(), {"ok": True})
        self.assertEqual(self.inventory()["total"], 0)
        self.assertEqual(self.cache.client.delete_object.call_count, 2)

    def test_legacy_link_protects_shared_object(self):
        key = self.register()
        share = self.link(key)
        self.db.execute(
            """INSERT INTO share_video_cache
               SELECT object_key,backend,?,version_id,quality,fingerprint,?,1 FROM cloud_cache_objects""",
            (share, FUTURE),
        )
        self.assertEqual(self.inventory()["items"][0]["references"], 1)
        self.db.execute("DELETE FROM cloud_cache_links")
        self.assertEqual(self.client.delete(self.item_path()).status_code, 409)
        self.cache.purge()
        self.cache.client.delete_object.assert_not_called()
        self.db.execute("UPDATE share_links SET enabled=0 WHERE id=?", (share,))
        self.assertEqual(self.client.delete(self.item_path()).status_code, 200)
        self.assertEqual(self.db.fetchall("SELECT * FROM share_video_cache"), [])

    def test_maintenance_retries_only_reserved_private_objects(self):
        key = self.register()
        path = self.item_path()
        self.assertFalse(self.cache.remove_claimed(key))
        self.register(key=PREFIX + "../foreign.mp4")
        self.register(backend="foreign")
        active = self.register()
        self.link(active)
        self.link(active, expiry=PAST)
        self.cache.client.delete_object.side_effect = [TimeoutError, {}]
        self.assertEqual(self.client.delete(path).status_code, 502)
        self.assertEqual(self.cache.purge(), 1)
        self.assertEqual(self.cache.client.delete_object.call_count, 2)
        self.assertTrue(all(c.kwargs["Key"] == key for c in self.cache.client.delete_object.call_args_list))
        self.assertEqual(self.db.fetchone("SELECT count(*) n FROM cloud_cache_objects")["n"], 3)
        self.assertEqual(self.inventory(state="active")["items"][0]["references"], 1)

    def test_concurrent_removals_reserve_once_without_holding_database_write_lock(self):
        self.register()
        path = self.item_path()
        started, finish = Event(), Event()

        def hold_storage(**kwargs):
            started.set()
            if not finish.wait(5):
                raise TimeoutError

        self.cache.client.delete_object.side_effect = hold_storage
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.client.delete, path)
            try:
                self.assertTrue(started.wait(5))
                second = pool.submit(self.client.delete, path)
                with self.db.transaction() as conn:
                    self.assertEqual(conn.execute("SELECT ready FROM cloud_cache_objects").fetchone()[0], -1)
            finally:
                finish.set()
            self.assertEqual(first.result().status_code, 200)
            self.assertEqual(second.result().status_code, 404)
        self.cache.client.delete_object.assert_called_once()
