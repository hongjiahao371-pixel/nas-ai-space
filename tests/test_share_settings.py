"""Edit an existing delivery without broadening its scope or recovering secrets."""
import base64
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image


class ExistingShareSettingsTests(unittest.TestCase):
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
        Image.new("RGB", (240, 160), "white").save(library / "sample.png")
        self.settings = replace(
            settings, data_dir=root, cache_dir=root / "cache", scan_root=library, scan_roots=(library,),
            share_cache_endpoint="http://127.0.0.1:1", share_cache_bucket="private",
            share_cache_access_key="fixture", share_cache_secret_key="fixture",
        )
        self.db = Database(root / "test.db")
        self.db.initialize()
        self.addCleanup(self.db.close)
        scan_library(self.db, self.db.create_library("Test", str(library)), lambda *_: None, lambda: False)
        self.file = self.db.fetchone("SELECT * FROM files WHERE name='sample.png'")
        self.owner = self.db.create_user("owner", "Owner", "fixture", "owner", [])["id"]
        self.member = self.db.create_user("member", "Member", "fixture", "member", [])["id"]
        self.ws = WorkspaceService(self.db)
        self.project = self.ws.create_project("Delivery", "", "#123456", self.owner)["id"]
        self.parent = self.ws.create_folder(self.project, "A客户", None)["id"]
        self.folder = self.ws.create_folder(self.project, "成片", self.parent)["id"]
        self.asset = self.ws.create_asset(self.project, self.file, self.folder, "Camera", self.owner)
        self.version = self.asset["cover_version_id"]
        self.excluded = self.ws.create_asset(self.project, self.file, None, "Other", self.owner)
        self.cache = ShareCloudCache(self.db, self.settings)
        self.cache.client = Mock()
        self.tasks = SimpleNamespace(share_cloud_cache=self.cache, quiescing=False,
                                     submit_unique=AsyncMock(return_value=(1, False)), retry=AsyncMock())
        self.actor = {"role": "owner", "user_id": self.owner}
        isolated = SimpleNamespace(database=self.db, workspaces=self.ws, tasks=self.tasks, workspace_tickets={})
        self.enterContext(patch.object(main, "state", isolated))
        self.enterContext(patch.object(main, "settings", self.settings))
        self.enterContext(patch.dict(main.app.dependency_overrides, {main.require_auth: lambda: self.actor}))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def link(self, asset_id=None, code="", expiry=None, **options):
        row, token = self.ws.create_share(
            self.project, asset_id, "Review", code, expiry, True, True, False, "Original", "Studio", self.owner, options,
        )
        return f"/api/shares/{row['id']}", row["id"], token

    def read(self, url):
        response = self.client.get(url + "/settings")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def edit(self, url, **fields):
        fields.setdefault("revision", self.read(url)["revision"])
        return self.client.patch(url + "/settings", json=fields)

    def delete(self, url, revision, confirm=True):
        return self.client.request("DELETE", url, json={"revision": revision, "confirm": confirm})

    def test_manager_only_details_verify_delete_and_patch(self):
        url, sid, token = self.link()
        revision = self.read(url)["revision"]
        self.actor.update(role="member", user_id=self.member)
        for role, status in ((None, 404), ("editor", 403), ("viewer", 403)):
            if role:
                self.ws.set_member(self.project, self.member, role)
            for result in (self.client.get(url + "/settings"),
                           self.client.patch(url + "/settings", json={"revision": revision, "name": "Changed"}),
                           self.client.post(url + "/verify-link", json={"token": token, "share_origin": "https://test.invalid"}),
                           self.delete(url, revision)):
                self.assertEqual(result.status_code, status)
                self.assertNotIn(token, result.text)
        self.ws.set_member(self.project, self.member, "manager")
        self.assertEqual(self.read(url)["revision"], revision)
        self.assertEqual(self.edit(url, name="Managed").status_code, 200)
        self.assertEqual(self.ws.share(sid)["name"], "Managed")

    def test_qr_preserves_url_for_hard_to_detect_symbol_pattern(self):
        from app.services.share_presentation import share_qr_png
        url = "https://review.example:9443/share/v2.OyzgKYFSVvO-TlQPXS6-nEc_gBNBkGoFTtCOIZ59kEh"
        raw = np.frombuffer(base64.b64decode(share_qr_png(url).split(",")[1]), dtype=np.uint8)
        image = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
        self.assertEqual(cv2.QRCodeDetector().detectAndDecode(image)[0], url)

    def test_verify_original_token_no_visit_no_url_leak_and_real_local_qr(self):
        url, sid, token = self.link(code="PRIVATE-HASH", file_watermark=True, watermark_resolution="480p")
        _, _, other = self.link()
        self.assertTrue(token.startswith("v2."))
        settings = self.read(url)
        self.assertTrue(settings["access_code_required"])
        self.assertNotIn(token, str(settings))
        self.assertNotIn("PRIVATE-HASH", str(settings))
        self.assertNotIn("token_hash", str(settings))
        path = url + "/verify-link"
        for data, expected in [
            ({"token": other, "share_origin": "https://test.invalid"}, 400),
            ({"token": token}, 422),
            ({"token": token, "share_origin": "https://user:PRIVATE@test.invalid"}, 400),
            ({"token": token, "share_origin": "https://test.invalid/path"}, 400),
            ({"token": token, "share_origin": None}, 422),
            ({"token": token, "share_origin": "https://test.invalid", "name": token}, 422),
        ]:
            error = self.client.post(path, json=data)
            self.assertEqual(error.status_code, expected)
            for secret in (token, other, "PRIVATE", "test.invalid"):
                self.assertNotIn(secret, error.text)
        response = self.client.post(path, json={"token": token, "share_origin": "https://Review.Example:9443/"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        result = response.json()
        self.assertEqual(set(result), {"ok", "public_url", "qr_image"})
        self.assertEqual(result["public_url"], "https://review.example:9443/share/" + token)
        raw = np.frombuffer(base64.b64decode(result["qr_image"].split(",")[1]), dtype=np.uint8)
        image = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
        self.assertEqual(cv2.QRCodeDetector().detectAndDecode(image)[0], result["public_url"])
        self.assertIsNone(self.ws.share(sid)["last_access_at"])
        self.assertNotIn(token, str(self.db.fetchall("SELECT * FROM audit_log")))
        self.ws.set_share_enabled(sid, False)
        self.assertEqual(self.client.post(path, json=data).status_code, 409)

    def test_scope_paths_real_count_and_smart_folder_rule_without_expansion(self):
        self.link(scope="folder", folder_id=self.folder)
        self.assertEqual(self.ws.list_shares(self.project)[0]["folder_name"], "A客户 / 成片")
        url, sid, token = self.link(scope="folders", folder_ids=[self.folder, self.parent], asset_ids=[self.asset["id"]])
        item = self.read(url)
        self.assertIn("A客户 / 成片", item["scope_label"])
        self.assertEqual((item["scope"], item["asset_count"]), ("folders", 1))
        self.assertNotIn(self.file["path"], str(item))
        with patch.object(self.ws, "share_options", side_effect=AssertionError("separate read")):
            self.assertEqual(self.ws.share_by_token(token)["options"]["folder_ids"], [self.folder, self.parent])
        self.ws.batch_update_assets(self.project, [self.excluded["id"]], None, [], move=True, folder_id=self.folder)
        self.assertEqual(self.read(url)["asset_count"], 2)
        smart = self.db.execute("INSERT INTO project_smart_folders(project_id,name,filters_json) VALUES (?,?,?)",
                                (self.project, "Approved", '{"query":"Camera"}'))
        url, _, _ = self.link(scope="smart", smart_folder_id=smart)
        self.assertEqual(self.read(url)["asset_count"], 1)
        self.db.execute("DELETE FROM project_smart_folders WHERE id=?", (smart,))
        self.assertEqual(self.read(url)["asset_count"], 0)
        self.assertIn("已移除", self.read(url)["scope_label"])
        self.assertEqual(self.edit(url, layout="grid").json()["asset_count"], 0)

    def test_patch_retains_exact_access_scope_and_pinned_version(self):
        self.ws.add_version(self.asset["id"], self.file, "Second", "", self.owner)
        url, sid, token = self.link(self.asset["id"], version_id=self.version, visible_fields=["rating"],
                                    editable_fields=["rating"], custom_existing="retained")
        old = self.read(url)
        self.assertEqual((old["version_number"], old["version_id"], old["asset_count"]), (1, self.version, 1))
        self.assertEqual(old["scope"], "asset")
        for fields in ({"asset_id": None}, {"can_download": False}, {"version_id": None}, {"visible_fields": []},
                       {"scope": "project"}, {"watermark_text": None}, {"layout": "other"}, {"name": "  "}):
            self.assertEqual(self.edit(url, **fields).status_code, 422)
        self.assertEqual(self.edit(url, watermark_text="New").status_code, 409)
        result = self.edit(url, name="  Review 2  ", layout="grid", sort="name")
        self.assertEqual(result.status_code, 200, result.text)
        item = result.json()
        self.assertEqual((item["name"], item["sort"], item["layout"]), ("Review 2", "name", "grid"))
        self.assertEqual(self.ws.share_options(sid)["custom_existing"], "retained")
        self.assertFalse(item["watermark_reprocessing"])
        self.assertNotEqual(old["revision"], item["revision"])
        stale = self.client.patch(url + "/settings", json={"revision": old["revision"], "name": "Lost"})
        self.assertEqual(stale.status_code, 409)
        page = self.client.post(f"/api/public/shares/{token}", json={}).json()
        self.assertEqual(page["share"]["layout"], "grid")
        self.assertEqual(page["share"]["editable_fields"], ["rating"])
        asset, = page["assets"]
        self.assertEqual(asset["versions"][0]["id"], self.version)
        self.assertNotIn("description", asset)
        self.tasks.submit_unique.assert_not_awaited()

    def test_permission_revoke_regrant_and_pinned_media_isolation(self):
        aid = self.asset["id"]
        url, _, token = self.link(aid, version_id=self.version, visible_fields=["rating", "metadata"],
                                  editable_fields=["rating"])
        self.ws.add_version(aid, self.file, "Different", "", self.owner)
        guest = f"/api/public/shares/{token}"
        other = f"/api/public/shares/{self.link(aid)[2]}"
        def current(path=guest):
            return self.client.post(path, json={}).json()["assets"][0]
        original = current()["versions"][0]
        separate = current(other)["versions"][0]["download_url"]
        self.assertEqual(self.client.get(original["download_url"]).content, Path(self.file["path"]).read_bytes())
        rights = dict(can_comment=False, can_download=False, visible_fields=["tags"], editable_fields=[])
        before = self.read(url)
        updated = self.edit(url, permissions=rights)
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["version_id"], self.version)
        self.assertEqual(self.edit(url, revision=before["revision"], permissions=rights).status_code, 409)
        self.assertEqual(self.client.post(guest, json={}, headers={"X-Share-Permissions": "initial"}).status_code, 409)
        card = current()
        self.assertNotIn("rating", card)
        self.assertIn("tags", card)
        version, = card["versions"]
        self.assertEqual(version["id"], self.version)
        self.assertNotIn("sample", version["file_name"])
        self.assertEqual(version["download_url"], "")
        self.assertEqual(self.client.get(version["media_url"]).status_code, 200)
        self.assertEqual(self.client.get(separate).status_code, 200)
        self.assertEqual(self.client.patch(f"{guest}/assets/{aid}", json={"rating": 4}).status_code, 403)
        comment = dict(asset_id=aid, version_id=self.version, guest_name="客户", body="通过")
        self.assertEqual(self.client.post(guest+"/comments", json=comment).status_code, 403)
        for field in ("media_url", "download_url"):
            self.assertEqual(self.client.get(original[field]).status_code, 403)
        new = dict(can_comment=True, can_download=True, visible_fields=["rating"], editable_fields=["rating"])
        self.assertEqual(self.edit(url, permissions=new).status_code, 200)
        self.assertEqual(self.client.get(original["download_url"]).status_code, 403)
        self.assertEqual(self.client.post(guest+"/comments", json=comment).status_code, 201)
        self.assertEqual(self.client.patch(f"{guest}/assets/{aid}", json={"rating": 4}).status_code, 200)
        self.assertEqual(current()["rating"], 4)
        self.assertEqual(self.client.get(current()["versions"][0]["download_url"]).status_code, 200)

    def test_rights_validation_atomicity_and_legacy_fields(self):
        url, sid, token = self.link(self.asset["id"])
        before = self.read(url)
        valid = dict(can_comment=False, can_download=True, visible_fields=before["visible_fields"], editable_fields=[])
        for bad in (None, {}, dict(valid, can_comment="false"), dict(valid, can_view_versions=True),
                    dict(valid, editable_fields=["tags"]), dict(valid, visible_fields=["rating", "rating"]),
                    dict(valid, visible_fields=[], editable_fields=["rating"])):
            self.assertEqual(self.edit(url, name="Invalid", permissions=bad).status_code, 422)
            self.assertEqual(before, self.read(url))
        self.assertEqual(self.edit(url, permissions=valid).status_code, 200)
        self.assertNotIn("visible_fields", self.ws.share_by_token(token)["options"])
        self.ws.set_share_enabled(sid, False)
        self.assertEqual(self.edit(url, permissions=valid).status_code, 409)
        expired = self.link(expiry="2000-01-01T00:00:00Z")[0]
        self.assertEqual(self.edit(expired, permissions=valid).status_code, 409)

    def test_visitor_write_checks_permission_again_inside_transaction(self):
        aid = self.asset["id"]
        url, _, token = self.link(aid, visible_fields=["rating"], editable_fields=["rating"])
        old = self.ws.share_by_token(token)
        rights = dict(can_comment=False, can_download=False, visible_fields=[], editable_fields=[])
        self.assertEqual(self.edit(url, permissions=rights).status_code, 200)
        with self.assertRaisesRegex(ValueError, "权限已变更"):
            self.ws.edit_published_fields(self.project, aid, {"rating": 4}, guest_share=old)
        with self.assertRaisesRegex(ValueError, "权限已变更"):
            self.ws.add_comment(aid, self.version, "Too late", "text", None, None, None, None, [], "external",
                                None, "Guest", guest_share=old)
        self.assertFalse(self.ws.asset_detail(aid)["comments"])

    def test_watermarked_download_after_access_change_keeps_protection_and_cache(self):
        from app.services.share_watermarks import prepare_share_watermark
        from app.services.watermark_delivery import plan_batch
        url, sid, token = self.link(self.asset["id"], file_watermark=True, cloud_quality="480p", cloud_revision="same")
        jobs, _ = plan_batch(self.db, self.settings, {"share_id": sid})
        for job in jobs:
            prepare_share_watermark(self.db, self.settings, **job)
        guest = f"/api/public/shares/{token}"
        def media():
            return self.client.post(guest, json={}).json()["assets"][0]["versions"][0]
        original_ticket = media()["download_url"]
        marked = self.client.get(original_ticket).content
        self.assertNotEqual(marked, Path(self.file["path"]).read_bytes())
        for download in (False, True):
            settings = dict(can_comment=True, can_download=download, visible_fields=[], editable_fields=[])
            result = self.edit(url, permissions=settings).json()
            self.assertFalse(result["cloud_reprocessing"] or result["watermark_reprocessing"])
            self.assertEqual(self.ws.share_options(sid)["cloud_revision"], "same")
            self.assertEqual(self.client.get(original_ticket).status_code, 403)
            current = media()
            self.assertEqual(self.client.get(current["media_url"]).content, marked)
            if download:
                self.assertEqual(self.client.get(current["download_url"]).content, marked)
            else:
                self.assertFalse(current["download_url"])
        self.tasks.submit_unique.assert_not_awaited()

    def test_concurrent_edits_allow_one_winner(self):
        url, _, _ = self.link()
        revision = self.read(url)["revision"]

        def change(name):
            return self.client.patch(url + "/settings", json={"revision": revision, "name": name}).status_code

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(change, ["A", "B"])), [200, 409])

    def test_expired_link_requires_explicit_close_and_deleted_tasks_cannot_be_replayed(self):
        url, sid, token = self.link(expiry="2000-01-01T00:00:00Z", file_watermark=True)
        self.assertEqual(self.delete(url, self.read(url)["revision"]).status_code, 409)
        self.assertEqual(self.client.post(url + "/verify-link", json={
            "token": token, "share_origin": "https://example.invalid",
        }).status_code, 409)
        task = self.db.create_task("share_watermark_batch", {"share_id": sid}, user_id=self.member)
        self.db.fail_task(task, "Failed")
        self.actor.update(role="member", user_id=self.member)
        self.assertEqual(self.client.post(f"/api/tasks/{task}/retry").status_code, 404)
        self.actor.update(role="owner", user_id=self.owner)
        self.ws.set_share_enabled(sid, False)
        stale = self.read(url)["revision"]
        self.db.execute("UPDATE share_links SET token_hash='new-identity' WHERE id=?", (sid,))
        self.assertEqual(self.delete(url, stale).status_code, 409)
        self.assertEqual(self.delete(url, self.read(url)["revision"]).status_code, 200)
        _, replacement, _ = self.link()
        self.assertGreater(replacement, sid)
        self.assertEqual(self.client.post(f"/api/tasks/{task}/retry").status_code, 404)
        self.tasks.retry.assert_not_awaited()

    def test_closed_confirmed_deletion_retains_contents_and_other_delivery_copies(self):
        url, sid, token = self.link(scope="folder", folder_id=self.folder, cloud_quality="480p")
        other_url, other, _ = self.link(cloud_quality="480p")
        guest = f"/api/public/shares/{token}"
        before = self.client.post(guest, json={}).json()["assets"][0]["versions"][0]["download_url"]
        self.assertEqual(self.client.get(before).status_code, 200)
        response = self.client.post(guest + "/comments", json={"asset_id": self.asset["id"], "guest_name": "A", "body": "Keep"})
        self.assertEqual(response.status_code, 201, response.text)
        self.cached(sid, other)
        first = self.read(url)["revision"]
        self.assertEqual(self.delete(url, first).status_code, 409)
        self.ws.set_share_enabled(sid, False)
        revision = self.read(url)["revision"]
        self.assertEqual(self.delete(url, first).status_code, 409)
        self.assertEqual(self.delete(url, revision, False).status_code, 422)
        self.assertEqual(self.delete(url, revision, 1).status_code, 422)
        self.assertEqual(self.delete(url, revision).json(), {"ok": True})
        self.assertEqual(self.client.get(url + "/settings").status_code, 404)
        self.assertEqual(self.client.post(guest, json={}).status_code, 404)
        self.assertEqual(self.client.get(before).status_code, 403)
        self.assertEqual(self.db.fetchone("SELECT body FROM review_comments")["body"], "Keep")
        self.assertTrue(Path(self.file["path"]).is_file())
        self.assertEqual(self.db.fetchone("SELECT count(*) AS n FROM assets")["n"], 2)
        self.assertEqual(self.db.fetchall("SELECT share_id FROM cloud_cache_links"), [{"share_id": other}])
        self.assertEqual(self.read(other_url)["asset_count"], 2)
        self.cache.client.delete_object.assert_not_called()
        self.assertFalse(self.db.fetchall("PRAGMA foreign_key_check"))
        self.assertNotIn(token, str(self.db.fetchall("SELECT * FROM audit_log")))

    def test_isolated_votes_are_scoped_and_aggregated(self):
        url, sid, token = self.link(editable_fields=["rating"],visible_fields=["rating"])
        guest = f"/api/public/shares/{token}"
        aid = self.asset["id"]
        def rate(key, value):
            return self.client.patch(guest+f"/assets/{aid}",json={"reviewer_key":key, "reviewer_name":"Guest",
                                                                   "rating":value}).status_code
        self.assertEqual(rate("invalid",4),422)
        self.assertEqual(rate("a"*64,4),200)
        self.assertEqual(rate("b"*64,2),200)
        data = self.client.get(url+"/ratings").json()
        self.assertEqual(data["total"],2)
        self.assertEqual({item["average"] for item in data["items"]},{3})
        self.assertNotIn("a"*64,str(data))
        self.assertEqual(rate("a"*64,0),200)
        row, = self.client.get(url+"/ratings?minimum=1").json()["items"]
        self.assertEqual((row["votes"],row["average"],row["project_rating"]),(1,2,2))
        self.ws.set_share_enabled(sid, False)
        self.assertNotEqual(rate("b"*64,5),200)
        self.assertEqual(self.delete(url,self.read(url)["revision"]).status_code,200)
        self.assertFalse(self.db.fetchall("SELECT 1 FROM reviewer_votes"))

    def cached(self, *shares):
        key = "nas-ai-space/video-cache/shared.mp4"
        self.db.execute("""INSERT INTO cloud_cache_objects(object_key,backend,version_id,quality,fingerprint,size,ready)
                         VALUES (?,?,?,'480p','fake',8,1)""", (key, self.cache.backend, self.version))
        for sid in shares:
            self.db.execute("INSERT INTO cloud_cache_links VALUES (?,?,'2099-01-01T00:00:00Z')", (sid, key))

    def test_rating_receipts_are_scoped_paginated_and_export_safe(self):
        import zipfile
        url, sid, token = self.link(editable_fields=["rating"])
        other, _, other_token = self.link(editable_fields=["rating"])
        aid = self.asset["id"]
        self.db.execute("UPDATE assets SET title='=1+2' WHERE id=?", (aid,))
        def rate(t, key, rating):
            result = self.client.patch(f"/api/public/shares/{t}/assets/{key}", json={"rating":rating})
            self.assertEqual(result.status_code, 200, result.text)
        rate(token, aid, 5)
        rate(token, self.excluded["id"], 2)
        rate(other_token, aid, 3)
        page = self.client.get(url + "/ratings?limit=1").json()
        self.assertEqual(page["total"], 2)
        row, = page["items"]
        self.assertEqual((row["rating"], row["project_rating"]), (5,3))
        self.assertEqual(self.client.get(other + "/ratings").json()["items"][0]["rating"],3)
        self.assertEqual(self.client.get(url + "/ratings?offset=1").json()["items"][0]["rating"],2)
        self.assertEqual(self.client.get(url + "/ratings?minimum=5&maximum=3").status_code,422)
        response = self.client.get(url + "/ratings?minimum=4&export=true")
        self.assertEqual(response.status_code,200)
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            data = z.read('xl/worksheets/sheet1.xml')
            self.assertEqual(data.count(b'<row '),2)
            self.assertNotIn(b'<f>',data)
            self.assertIn(b'=1+2',z.read('xl/sharedStrings.xml'))
        rate(token, aid, 0)
        self.assertEqual(self.client.get(url + "/ratings?maximum=0").json()["total"],1)
        self.actor.update(role="member",user_id=self.member)
        self.ws.set_member(self.project, self.member, "editor")
        self.assertEqual(self.client.get(url + "/ratings").status_code,403)
        self.assertEqual(self.client.get(url + "/ratings?export=true").status_code,403)
        self.actor.update(role="owner",user_id=self.owner)
        self.ws.set_share_enabled(sid,False)
        self.assertEqual(self.client.get(url + "/ratings").json()["total"],2)
        self.assertEqual(self.delete(url,self.read(url)["revision"]).status_code,200)
        self.assertEqual(self.db.fetchall("SELECT * FROM share_ratings WHERE share_id=?", (sid,)),[])
        self.assertEqual(self.client.get(other + "/ratings").json()["total"],1)

    def test_selection_summary_groups_full_votes_before_thresholds(self):
        import zipfile
        url, _, token = self.link(editable_fields=["rating"])
        _, _, other_token = self.link(editable_fields=["rating"])
        a, b = self.asset["id"], self.excluded["id"]
        self.db.execute("UPDATE assets SET title='=1+2' WHERE id=?", (a,))

        def vote(asset, reviewer, stars, link=token):
            res = self.client.patch(f"/api/public/shares/{link}/assets/{asset}",
                                    json={"rating":stars, "reviewer_key":reviewer * 64, "reviewer_name":"姓名"})
            self.assertEqual(res.status_code, 200, res.text)

        path = url + "/ratings?group_by=asset"
        self.assertEqual(self.client.get(path).json(), {"total":0, "items":[]})
        vote(a, "a", 2)
        vote(a, "a", 5)
        vote(a, "b", 3)
        vote(a, "c", 0)
        vote(a, "d", 1, other_token)
        vote(b, "", 5)  # Legacy shared vote
        result = self.client.get(path + "&limit=1").json()
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["items"][0]["id"], b)
        self.assertEqual(self.client.get(path + "&offset=2").json(), {"total":2, "items":[]})
        row, = self.client.get(path + "&offset=1").json()["items"]
        self.assertEqual((row["id"], row["average"], row["votes"], row["stars5"], row["stars3"]), (a,4,2,1,1))
        self.assertNotIn("voter", row)
        self.assertNotIn("姓名", str(row))
        self.assertEqual(self.client.get(path + "&minimum_average=4.5&minimum_votes=2").json()["total"], 0)
        self.assertEqual(self.client.get(path + "&minimum_average=4&minimum_votes=2").json()["items"], [row])
        votes = self.client.get(url + f"/ratings?asset_id={a}&minimum=1").json()["items"]
        self.assertEqual([v["rating"] for v in votes], [5,3])
        for query in ["&minimum=4", "&asset_id=1", "&minimum_votes=0", "&minimum_average=5.1"]:
            self.assertEqual(self.client.get(path + query).status_code, 422)
        exported = self.client.get(path + "&minimum_votes=2&export=true")
        self.assertEqual(exported.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(exported.content)) as book:
            sheet = book.read("xl/worksheets/sheet1.xml")
            self.assertEqual(sheet.count(b"<row "), 2)
            self.assertNotIn(b"<f>", sheet)
            self.assertIn(b"=1+2", book.read("xl/sharedStrings.xml"))
            self.assertNotIn("姓名", book.read("xl/sharedStrings.xml").decode())
        vote(a, "a", 0)
        vote(a, "b", 0)
        self.assertEqual(self.client.get(path).json()["total"], 1)
        # The average is displayed with the same rounding in both views, but
        # the threshold applies to the actual mean (25 / 8), not its display.
        for reviewer, rating in zip("1234567", [3, 3, 3, 3, 3, 3, 2]):
            vote(b, reviewer, rating)
        detail = self.client.get(url + f"/ratings?asset_id={b}&minimum=1").json()["items"][0]
        self.assertEqual(self.client.get(path).json()["items"][0]["average"], detail["average"])
        self.assertEqual(self.client.get(path + "&minimum_average=3.13").json()["total"], 0)
        self.actor.update(role="member", user_id=self.member)
        self.ws.set_member(self.project, self.member, "editor")
        self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.get(path + "&export=true").status_code, 403)

    def test_rating_range_sort_and_smart_scope(self):
        root = f"/api/projects/{self.project}"
        self.db.execute("UPDATE assets SET rating=4 WHERE id=?", (self.asset["id"],))
        def assets(q):
            result = self.client.get(root + "/assets?" + q)
            self.assertEqual(result.status_code,200,result.text[:120])
            return [r["rating"] for r in result.json()["items"]]
        self.assertEqual(assets("max_rating=0"),[0])
        self.assertEqual(assets("min_rating=4&max_rating=4"),[4])
        self.assertEqual(assets("sort=rating"),[4,0])
        self.assertEqual(assets("sort=rating_asc"),[0,4])
        self.assertEqual(self.client.get(root+"/assets?min_rating=3&max_rating=0").status_code,400)
        smart = self.client.post(root+"/smart-folders",json={"name":"未评级","filters":{"max_rating":0}})
        self.assertEqual(smart.status_code,201,smart.text[:200])
        self.assertEqual(assets("smart_folder_id="+str(smart.json()["id"])),[0])

    def test_workspace_stamp_image_validation_and_permissions(self):
        endpoint = "/api/branding/workspace"
        def encode(size, kind="PNG", alpha=255):
            image = Image.new("RGBA", size, (200, 0, 0, alpha))
            out = io.BytesIO()
            image.save(out, kind)
            return base64.b64encode(out.getvalue()).decode()
        for value in ("bad", encode((201, 200)), encode((2, 2), "GIF"), encode((5, 5), alpha=0)):
            self.assertEqual(self.client.put(endpoint, json={"stamp_image": value}).status_code, 400)
        stamp = encode((200, 200))
        self.actor.update(role="member", user_id=self.member)
        self.assertEqual(self.client.put(endpoint, json={"stamp_image": stamp}).status_code, 403)
        self.actor.update(role="owner", user_id=self.owner)
        result = self.client.put(endpoint, json={"stamp_image": stamp, "stamp_text": " Sample ",
                                                "stamp_position": "tl", "stamp_scale": 37})
        self.assertEqual(result.status_code, 200, result.text[:100])
        brand = result.json()
        self.assertEqual((brand["stamp_text"], brand["stamp_position"], brand["stamp_scale"]), ("Sample", "tl", 37))
        self.assertNotIn("stamp_image", self.client.get("/api/branding").json())
        create = f"/api/projects/{self.project}/shares"
        data = {"name": "Protected", "stamp_digest": brand["stamp_digest"], "file_watermark": True}
        for changes in ({"file_watermark": False}, {"watermark_logo": True}):
            self.assertEqual(self.client.post(create, json=data | changes).status_code, 422)
        link = self.client.post(create, json=data)
        self.assertEqual(link.status_code, 201, link.text[:120])
        settings = f"/api/shares/{link.json()['id']}"
        self.client.put(endpoint, json={"stamp_image": ""}).raise_for_status()
        self.assertEqual(self.client.post(create, json=data).status_code, 409)
        self.assertEqual(self.read(settings)["stamp_digest"], brand["stamp_digest"])
        self.assertEqual(self.edit(settings, watermark_graphic="workspace", stamp_digest=brand["stamp_digest"]).status_code, 409)
        self.assertEqual(self.edit(settings, watermark_graphic="none").status_code, 422)

    def test_turn_on_stamp_rebuild_and_turn_off_with_permissions(self):
        from app.services.watermark_delivery import plan_batch
        from app.services.share_watermarks import prepare_share_watermark
        url, sid, token = self.link(self.asset["id"])
        guest = f"/api/public/shares/{token}"
        def media():
            return self.client.post(guest, json={}).json()["assets"][0]["versions"][0]
        old = media()
        out = io.BytesIO()
        Image.new("RGB", (90, 90), "red").save(out, "PNG")
        brand = self.client.put("/api/branding/workspace", json={
            "stamp_image": base64.b64encode(out.getvalue()).decode()}).json()
        for invalid in ({"watermark_scale": 11}, {"watermark_resolution": "4K"}, {"watermark_graphic": "brand"}):
            self.assertEqual(self.edit(url, file_watermark=True, **invalid).status_code, 422)
        result = self.edit(url, file_watermark=True, watermark_text="", watermark_position="tl",
                           watermark_graphic="workspace", stamp_digest=brand["stamp_digest"],
                           watermark_scale=15, watermark_resolution="480p")
        self.assertTrue(result.json()["watermark_reprocessing"])
        self.assertEqual(self.client.get(old["download_url"]).status_code, 403)
        self.assertFalse(media()["media_url"])
        def rendered():
            jobs, _ = plan_batch(self.db, self.settings, {"share_id": sid})
            prepare_share_watermark(self.db, self.settings, **jobs[0])
            current = media()
            raw = self.client.get(current["download_url"]).content
            a = np.asarray(Image.open(io.BytesIO(raw)).convert("RGB"))
            y, x = np.where((a[:,:,0] > 180) & (a[:,:,1] < 140))
            return current, x.mean(), len(y)
        first, left, small = rendered()
        self.assertLess(left, 80)
        self.assertGreater(small, 100)
        self.assertEqual(self.edit(url, watermark_position="br", watermark_scale=60).status_code, 200)
        self.assertEqual(self.client.get(first["media_url"]).status_code, 403)
        second, right, large = rendered()
        self.assertGreater(right, 160)
        self.assertGreater(large, small)
        self.assertEqual(self.edit(url, file_watermark=False).status_code, 422)
        self.assertEqual(self.edit(url, file_watermark=False, confirm_unprotected=True, sort="name").status_code, 422)
        removed = self.edit(url, file_watermark=False, confirm_unprotected=True).json()
        self.assertFalse(removed["file_watermark"] or removed["can_download"] or removed["watermark_reprocessing"])
        self.assertEqual(self.client.get(second["download_url"]).status_code, 403)
        self.assertFalse(media()["download_url"])

    def test_stamp_resolution_cannot_undercut_cloud_quality(self):
        url, _, _ = self.link(self.asset["id"], file_watermark=True, cloud_quality="720p", cloud_revision="q")
        rev = self.read(url)["revision"]
        self.assertEqual(self.edit(url, watermark_resolution="480p").status_code, 409)
        self.assertEqual(self.read(url)["revision"], rev)

    def test_existing_ticket_revoked_and_new_watermarks_really_render(self):
        from app.services.watermark_delivery import plan_batch
        from app.services.share_watermarks import prepare_share_watermark
        url, sid, token = self.link(self.asset["id"], file_watermark=True)
        guest = f"/api/public/shares/{token}"

        def render():
            jobs, _ = plan_batch(self.db, self.settings, {"share_id": sid})
            self.assertEqual(len(jobs), 1)
            prepare_share_watermark(self.db, self.settings, **jobs[0])
            return self.client.post(guest, json={}).json()["assets"][0]["versions"][0]

        old = render()
        old_bytes = self.client.get(old["media_url"]).content
        self.assertEqual(self.edit(url, watermark_text="  ").status_code, 422)
        changed = self.edit(url, watermark_text="New", watermark_position="tl")
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertTrue(changed.json()["watermark_reprocessing"])
        self.assertEqual(self.client.get(old["media_url"]).status_code, 403)
        self.assertEqual(self.client.get(old["download_url"]).status_code, 403)
        pending = self.client.post(guest, json={}).json()["assets"][0]["versions"][0]
        self.assertEqual((pending["media_url"], pending["download_url"]), ("", ""))
        new = render()
        self.assertEqual(self.client.get(new["media_url"]).status_code, 200)
        self.assertNotEqual(self.client.get(new["download_url"]).content, old_bytes)

    def test_cover_switch_rechecks_every_guest_copy_and_comment_image(self):
        from app.services.share_watermarks import prepare_share_watermark
        from app.services.watermark_delivery import plan_batch

        aid = self.asset["id"]
        folder = self.settings.data_dir / "comment-attachments"
        folder.mkdir(exist_ok=True)
        for version, label in [(self.version, "v1"), (None, "common")]:
            comment = self.ws.add_comment(aid, version, label, "text", None, None, None, None, [], "external", self.owner)
            image = folder / (label + ".png")
            image.write_bytes(Path(self.file["path"]).read_bytes())
            self.ws.add_comment_attachment(comment["id"], image.name, image.name, "image/png", image.stat().st_size)

        def tickets(token):
            data = self.client.post(f"/api/public/shares/{token}", json={}).json()["assets"][0]
            version = data["versions"][0]
            attachments = {item["body"]: item["attachments"][0]["url"] for item in data["comments"]}
            return [version["media_url"], version["download_url"], attachments["v1"]], attachments["common"]

        current = self.link(aid)[2]
        pinned = self.link(aid, version_id=self.version)[2]
        _, sid, protected = self.link(aid, file_watermark=True)
        _, history = self.ws.create_share(
            self.project, aid, "History", "", None, True, True, True, "", "Studio", self.owner, {},
        )
        jobs, _ = plan_batch(self.db, self.settings, {"share_id": sid})
        for job in jobs:
            prepare_share_watermark(self.db, self.settings, **job)
        issued = [tickets(token) for token in (current, protected, pinned, history)]
        for urls, common in issued:
            for url in [*urls, common]:
                self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(self.client.post(common + "/comment-preview").status_code, 404)
            self.assertEqual(self.client.get(common + "?comment_preview=true").status_code, 404)
        self.ws.add_version(aid, self.file, "V2", "", self.owner)
        for (urls, common), expected in zip(issued, (403, 403, 200, 200)):
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, expected)
            self.assertEqual(self.client.get(common).status_code, 200)
        self.ws.update_version(self.version, {"make_current": True})
        for urls, _ in issued:
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, 200)
        # Deleting the comment must invalidate its ticket even while file removal is pending.
        self.ws.delete_comment(comment["id"])
        for _, common in issued:
            self.assertEqual(self.client.get(common).status_code, 404)

    def test_version_guard_matches_legacy_order_and_excludes_unrelated_and_archived_versions(self):
        from app.services.workspaces import shared_versions

        aid = self.asset["id"]
        v1 = self.version
        v2 = self.ws.add_version(aid, self.file, "V2", "", self.owner)["id"]
        v3 = self.ws.add_version(aid, self.file, "V3", "", self.owner)["id"]
        self.ws.update_version(v2, {"archived": True})
        self.ws.reorder_versions(aid, [v1, v3])
        self.db.execute("UPDATE assets SET cover_version_id=NULL WHERE id=?", (aid,))
        asset = self.ws.asset_detail(aid)
        for options, history, expected in [({}, False, {v1}), ({"version_id": v3}, False, {v3}), ({}, True, {v1, v3})]:
            share = {"project_id": self.project, "options": options, "can_view_versions": history}
            self.assertEqual({row["id"] for row in shared_versions(asset, share)}, expected)
            self.assertEqual({v for v in [v1, v2, v3, self.excluded["cover_version_id"]]
                              if self.ws.share_allows_version(share, aid, v)}, expected)
            self.assertFalse(self.ws.share_allows_version({**share, "project_id": -1}, aid, v1))

    def test_watermark_cloud_revision_replaced_inflight_work_and_queue_failures(self):
        url, sid, _ = self.link(self.asset["id"], file_watermark=True, cloud_quality="480p", cloud_revision="old")
        _, other, _ = self.link(cloud_quality="480p")
        self.cached(sid, other)
        for kind in ("share_watermark_batch", "share_watermark", "share_cloud_cache"):
            task = self.db.create_task(kind, {"share_id": sid})
            self.assertEqual(self.edit(url, watermark_text="Changed").status_code, 409)
            self.db.cancel_task(task)
        self.assertEqual(self.ws.share_options(sid)["cloud_revision"], "old")
        result = self.edit(url, watermark_text="Changed").json()
        self.assertTrue(result["watermark_reprocessing"])
        self.assertTrue(result["cloud_reprocessing"])
        revision = self.ws.share_options(sid)["cloud_revision"]
        self.assertNotEqual(revision, "old")
        with self.assertRaises(ValueError):
            self.cache._share(sid, "old")
        self.assertEqual(self.tasks.submit_unique.await_args.args[1], {"share_id": sid, "revision": revision})
        self.assertEqual(self.db.fetchall("SELECT share_id FROM cloud_cache_links"), [{"share_id": other}])
        self.cache.client.delete_object.assert_not_called()
        self.tasks.submit_unique.side_effect = RuntimeError("PRIVATE")
        response = self.edit(url, watermark_text="Again")
        self.assertTrue(response.json()["watermark_task_failed"])
        self.assertTrue(response.json()["cloud_task_failed"])
        self.assertNotIn("PRIVATE", response.text)
        self.cache.settings = replace(self.cache.settings, share_cache_access_key="")
        self.assertEqual(self.edit(url, watermark_text="Unavailable").status_code, 409)
