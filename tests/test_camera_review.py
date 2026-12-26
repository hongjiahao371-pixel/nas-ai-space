"""Authorization and version boundaries for manager-provided camera review copies."""
from dataclasses import replace
import json
import os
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
        self.library = lib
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
        self.candidates = self.endpoint + "/candidates"

    def _index_sibling(self):
        from app.services.scanner import scan_library
        movie = self.source.with_suffix(".Mp4")
        movie.write_bytes(b"indexed companion")
        scan_library(self.db, self.library, lambda *_: None, lambda: False)
        self.db.set_user(self.user, "Member", "member", True, [self.library["id"]])
        matches = self.client.get(self.candidates).json()
        self.assertEqual([item["name"] for item in matches], [movie.name])
        return movie, {"selection": matches[0]["selection"], "confirmed": True, "fps": "25", "frames": 20}

    def test_indexed_matching_is_scoped_and_requires_both_permissions(self):
        self.source.with_suffix(".mov").write_bytes(b"x" * 513)
        self.source.with_name("clip-other.mp4").write_bytes(b"other")
        folder = self.source.parent / "second"
        folder.mkdir()
        (folder / "clip.mp4").write_bytes(b"different take")
        movie, payload = self._index_sibling()
        self.source.with_suffix(".MOV").write_bytes(b"not indexed")
        response = self.client.get(self.candidates)
        self.assertEqual(len(response.json()), 1)
        self.assertNotIn(str(self.source.parent), response.text)
        self.assertFalse(self.cache.exists())
        self.ws.set_member(self.project, self.user, "editor")
        self.assertEqual(self.client.get(self.candidates).status_code, 403)
        self.assertEqual(self.client.post(self.candidates, json=payload).status_code, 403)
        self.ws.set_member(self.project, self.user, "manager")
        self.db.set_user(self.user, "Member", "member", True, [])
        self.assertEqual(self.client.get(self.candidates).status_code, 404)
        self.assertEqual(self.client.post(self.candidates, json=payload).status_code, 404)
        self.assertFalse(self.cache.exists())
        self.assertEqual(movie.read_bytes(), b"indexed companion")

    def test_camera_card_candidates_stay_in_their_roll_and_use_exact_segment(self):
        from app.services.scanner import scan_library

        root = self.source.parent
        for filename in (
            "XDROOT/Clip/Take.MXF", "XDROOT/Sub/TakeS03.Mp4", "XDROOT/Sub/TakeS03.mov",
            "XDROOT/Sub/TakeS02.mp4", "XDROOT/Sub/Take2S03.mp4", "other/XDROOT/Sub/TakeS03.mp4",
            "Shot.RDC/Shot_001.R3D", "Shot.RDC/Shot_001.mov", "Shot.RDC/Shot_002.mov",
            "Shot.RDC/Shot.mov", "Z8.NEV", "Z8_Proxy.MP4", "Z8_backup.MP4",
        ):
            path = root / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"indexed fixture")
        scan_library(self.db, self.library, lambda *_: None, lambda: False)
        self.db.set_user(self.user, "Member", "member", True, [self.library["id"]])
        for filename, name, location in (
            ("Shot_001.R3D", "Shot_001.mov", "RED 分段 001"),
            ("Z8.NEV", "Z8_Proxy.MP4", "同目录代理"),
            ("Take.MXF", "TakeS03.Mp4", "XDROOT/Sub"),
        ):
            file = self.db.fetchone("SELECT * FROM files WHERE name=?", (filename,))
            asset = self.ws.create_asset(self.project, file, None, filename, None)
            url = f"/api/asset-versions/{asset['cover_version_id']}/camera-review/candidates"
            result = self.client.get(url)
            self.assertEqual(result.status_code, 200)
            self.assertEqual([(x["name"], x["location"]) for x in result.json()], [(name, location)])
            self.assertNotIn(str(root), result.text)
        # A sibling folder moved out of scope cannot leave an actionable stale candidate.
        (root / "XDROOT/Sub").rename(root / "moved")
        (root / "XDROOT/Sub").symlink_to(root / "moved")
        self.assertEqual(self.client.get(url).json(), [])

    def test_incomplete_legacy_metadata_does_not_hide_candidates(self):
        self._index_sibling()
        for raw in ("[]", "null", "{", '{"frame_rate":"NaN"}', '{"frame_rate":"n/a"}', '{"tags":["legacy"],"video_frame_count":true}'):
            self.db.execute("UPDATE files SET metadata_json=? WHERE path=?", (raw, str(self.source)))
            self.assertIsNone(self.ws.version(self.version)["frame_rate"])
            items = self.client.get(self.candidates).json()
            self.assertEqual(len(items), 1)
            self.assertNotIn("source_frames", items[0])

    def test_source_frame_count_and_start_timecode_are_checked_before_render(self):
        metadata = {"video_frame_count": 20, "timecode": "01:00:00:00"}
        self.db.execute("UPDATE files SET metadata_json=? WHERE path=?", (json.dumps(metadata), str(self.source)))
        _, payload = self._index_sibling()
        self.assertEqual(self.client.get(self.candidates).json()[0]["source_frames"], 20)
        with patch.object(self.camera, "render") as render:
            response = self.client.post(self.candidates, json={**payload, "frames": 19})
            self.assertEqual(response.status_code, 409)
            self.assertIn("20 帧", response.json()["detail"])
            render.assert_not_called()
        probe = {"streams": [], "format": {"tags": {"timecode": "01:00:00:01"}}}
        with patch.object(self.camera.subprocess, "check_output", return_value=json.dumps(probe)), \
                patch.object(self.camera, "_run") as run:
            response = self.client.post(self.candidates, json=payload)
            self.assertEqual(response.status_code, 409)
            self.assertIn("时间码", response.json()["detail"])
            run.assert_not_called()
        self.assertFalse(list(self.cache.glob(".pair-*")))
        self.assertIsNone(self.ws.version(self.version)["paired_frames"])

    def test_indexed_replacement_invalidates_selection_even_with_same_size_and_mtime(self):
        movie, payload = self._index_sibling()
        stat = movie.stat()
        other = movie.with_suffix(".new")
        other.write_bytes(b"a" * stat.st_size)
        os.utime(other, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        other.replace(movie)
        with patch.object(self.camera, "render") as render:
            self.assertEqual(self.client.post(self.candidates, json=payload).status_code, 409)
            movie.unlink()
            movie.symlink_to(self.source)
            self.assertEqual(self.client.get(self.candidates).json(), [])
            self.assertEqual(self.client.post(self.candidates, json=payload).status_code, 409)
            render.assert_not_called()

    def test_indexed_publication_rechecks_library_and_candidate_after_render(self):
        movie, payload = self._index_sibling()

        def stage(incoming, folder, *_):
            self.assertEqual(incoming.read_bytes(), movie.read_bytes())
            proxy = folder / ("camera-" + "e" * 24 + ".mp4")
            poster = proxy.with_suffix(".jpg")
            proxy.write_bytes(b"test")
            poster.write_bytes(b"poster")
            change()
            return proxy, poster

        for change, status in [
            (lambda: self.db.set_user(self.user, "Member", "member", True, []), 404),
            (lambda: self.db.set_user(self.user, "Member", "member", False, [self.library["id"]]), 403),
            (lambda: self.ws.set_member(self.project, self.user, "viewer"), 403),
            (lambda: movie.write_bytes(b"changed during render"), 409),
        ]:
            self.db.set_user(self.user, "Member", "member", True, [self.library["id"]])
            self.ws.set_member(self.project, self.user, "manager")
            with patch.object(self.camera, "render", side_effect=stage) as render:
                self.assertEqual(self.client.post(self.candidates, json=payload).status_code, status)
                render.assert_called_once()
            self.assertFalse(list(self.cache.glob("camera-*")))
            self.assertFalse(list(self.cache.glob(".pair-*")))
            self.assertIsNone(self.ws.version(self.version)["paired_frames"])

    def test_indexed_confirmation_and_original_identity(self):
        _, payload = self._index_sibling()
        self.assertEqual(self.client.post(self.candidates, json={**payload, "confirmed": False}).status_code, 422)
        self.source.write_bytes(b"original changed")
        with patch.object(self.camera, "render") as render:
            self.assertEqual(self.client.post(self.candidates, json=payload).status_code, 409)
            render.assert_not_called()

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
        def render(incoming, folder, rate, frames, source_timecode=None):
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
