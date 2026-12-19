"""Authorization and version boundaries for manager-provided camera review copies."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

class CameraReviewTests(unittest.TestCase):
    def setUp(self):
        # Delay application initialization until test discovery has set its isolated data root.
        from app import main
        from app.config import settings
        from app.database import Database
        from app.services import camera_review
        from app.services.scanner import scan_library
        from app.services.workspaces import WorkspaceService
        self.camera = camera_review

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        library = root / "library"
        library.mkdir()
        self.source = library / "clip.xocn"
        self.source.write_bytes(b"indexing fixture only")
        config = replace(settings, cache_dir=root/"cache", scan_root=library, scan_roots=(library,),
                         upload_root=root/"uploads", max_upload_bytes=512)
        self.db = Database(root / "test.db")
        self.db.initialize()
        lib = self.db.create_library("Test", str(library))
        scan_library(self.db, lib, lambda *_: None, lambda: False)
        file = self.db.fetchone("SELECT * FROM files WHERE name='clip.xocn'")
        owner = self.db.create_user("owner", "Owner", "fixture", "owner", [])["id"]
        self.user = self.db.create_user("member", "Member", "fixture", "member", [])["id"]
        self.ws = WorkspaceService(self.db)
        self.project = self.ws.create_project("Review", "", "#123456", owner)["id"]
        asset = self.ws.create_asset(self.project, file, None, "Camera", owner)
        self.version = asset["cover_version_id"]
        self.cache = config.cache_dir / "proxies" / str(asset["id"]) / str(self.version)
        self.ws.set_member(self.project, self.user, "manager")
        tasks = SimpleNamespace(share_cloud_cache=SimpleNamespace(configured=False))
        state = SimpleNamespace(database=self.db, workspaces=self.ws, tasks=tasks)
        self.enterContext(patch.object(main, "state", state))
        self.enterContext(patch.object(main, "settings", config))
        actor = {"role": "member", "user_id": self.user}
        self.enterContext(patch.dict(main.app.dependency_overrides, {main.require_auth: lambda: actor}))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.endpoint = f"/api/asset-versions/{self.version}/camera-review"
        self.url = self.endpoint + "?fps=25&frames=20"

    def test_editor_cannot_attach_or_detach(self):
        self.ws.set_member(self.project, self.user, "editor")
        self.assertEqual(self.client.post(self.url, content=b"x").status_code, 403)
        self.assertEqual(self.client.delete(self.endpoint+"?key="+"a"*24).status_code, 403)
        self.assertFalse(self.cache.exists())

    def test_bounds_before_render(self):
        with patch.object(self.camera, "render") as render:
            self.assertEqual(self.client.post(self.url, content=b"x"*513).status_code, 413)
            self.assertEqual(self.client.post(self.url, content=b"").status_code, 400)
            for value in ("1/0", "251", "0", "1/1000"):
                self.assertEqual(self.client.post(self.url.replace("25", value), content=b"x").status_code, 409)
            render.assert_not_called()
        self.assertFalse(list(self.cache.glob(".pair-*")))

    def test_permissions_rechecked_and_stale_pair_cannot_remove_new_one(self):
        def render(incoming, folder, rate, frames):
            proxy = folder / ("camera-" + "b"*24 + ".mp4")
            poster = proxy.with_suffix(".jpg")
            proxy.write_bytes(b"test")
            poster.write_bytes(b"poster")
            return proxy, poster

        def revoked(*args):
            self.ws.set_member(self.project, self.user, "viewer")
            return render(*args)

        with patch.object(self.camera, "render", side_effect=revoked):
            self.assertEqual(self.client.post(self.url, content=b"x").status_code, 403)
        self.assertFalse(list(self.cache.glob("camera-*")))
        self.ws.set_member(self.project, self.user, "manager")
        with patch.object(self.camera, "render", side_effect=render):
            self.assertEqual(self.client.post(self.url, content=b"x").status_code, 201)
        unrelated = self.cache / "proxy.mp4"
        unrelated.write_bytes(b"unrelated")
        self.assertEqual(self.client.delete(self.endpoint+"?key="+"a"*24).status_code, 409)
        self.assertEqual(self.ws.version(self.version)["paired_frames"], 20)
        self.assertEqual(self.client.delete(self.endpoint+"?key="+"b"*24).status_code, 200)
        self.assertFalse(list(self.cache.glob("camera-*")))
        self.assertIsNone(self.ws.version(self.version)["paired_frames"])
        self.assertEqual(self.source.read_bytes(), b"indexing fixture only")
        self.assertEqual(unrelated.read_bytes(), b"unrelated")
