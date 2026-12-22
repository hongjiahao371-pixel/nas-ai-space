"""Exercise the project creation API using isolated folders and a real SQLite database."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from app.database import Database
from app.services.scanner import scan_library
from app.services.workspaces import WorkspaceService


class CreateProjectNasTests(unittest.TestCase):
    def setUp(self):
        from app import main

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = base / "media"
        self.folder = self.root / "品牌短片"
        self.folder.mkdir(parents=True)
        self.source = self.folder / "brief.txt"
        self.source.write_text("Keep this file in place")
        self.db = Database(base / "test.db")
        self.db.initialize()
        self.addCleanup(self.db.close)
        self.ws = WorkspaceService(self.db)
        self.admin = self.db.create_user("producer", "Producer", "fixture", "admin", [])["id"]
        self.member = self.db.create_user("member", "Member", "fixture", "member", [])["id"]
        self.actor = {"user_id": self.admin, "role": "admin", "username": "producer"}
        self.submit = AsyncMock(return_value=(123, False))
        self.watcher = Mock()
        tasks = SimpleNamespace(share_cloud_cache=SimpleNamespace(configured=False), submit_unique=self.submit)
        self.vectors = Mock()
        state = SimpleNamespace(database=self.db, workspaces=self.ws, tasks=tasks, watcher=self.watcher, vectors=self.vectors)
        settings = replace(main.settings, scan_root=self.root, scan_roots=(self.root,))
        self.enterContext(patch.object(main, "state", state))
        self.enterContext(patch.object(main, "settings", settings))
        self.enterContext(patch.dict(main.app.dependency_overrides, {main.require_auth: lambda: self.actor}))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def create(self, status=201, **fields):
        response = self.client.post("/api/projects", json={"name": "Campaign", **fields})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def snapshot(self, count=1):
        library = self.db.create_library("Root", str(self.root))
        scan_library(self.db, library, lambda *_: None, lambda: False)
        url = f"/api/libraries/{library['id']}/project-preview"
        response = self.client.get(url, params={"path": str(self.folder)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["total"], count)
        return library, url, {"library_id": library["id"], "directory": str(self.folder),
                              "revision": response.json()["revision"]}

    def test_snapshot_preserves_folders_and_references_without_a_watch(self):
        (self.folder / "脚本").mkdir()
        (self.folder / "脚本" / "notes.txt").write_text("nested")
        (self.root / "品牌短片2").mkdir()
        (self.root / "品牌短片2" / "private.txt").write_text("do not include")
        library, _, source = self.snapshot(2)
        project = self.create(import_once=source)
        self.assertEqual(project["asset_count"], 2)
        self.assertFalse(self.ws.access_role(project["id"], self.member))
        self.assertFalse(self.ws.nas_settings(project["id"])["directory"])
        self.assertFalse(self.ws.ingest_policy(project["id"])["auto_sync"])
        self.assertEqual(len(self.db.list_libraries()), 1)
        self.assertEqual(self.db.fetchall("""SELECT files.name, pf.name AS folder FROM assets a
            JOIN asset_versions av ON av.id=a.cover_version_id JOIN files ON files.id=av.file_id
            LEFT JOIN project_folders pf ON pf.id=a.folder_id ORDER BY files.name"""),
            [{"name":"brief.txt", "folder":None}, {"name":"notes.txt", "folder":"脚本"}])
        (self.folder / "new.txt").write_text("new")
        scan_library(self.db, library, lambda *_: None, lambda: False)
        self.assertEqual(self.ws.get_project(project["id"])["asset_count"], 2)
        self.assertNotIn(str(self.folder), str(self.db.list_audit()))
        self.watcher.refresh.assert_not_called()
        self.submit.assert_not_called()

    def test_snapshot_checks_permissions_and_source_state(self):
        library, url, source = self.snapshot()
        params = {"path": str(self.folder)}
        self.actor.update(role="member", user_id=self.member)
        with patch("app.main._safe_library_path") as resolve:
            self.assertEqual(self.client.get(url, params=params).status_code, 403)
            self.create(403, import_once=source)
            resolve.assert_not_called()
        self.actor.update(role="admin", user_id=self.admin)
        self.create(409, import_once=source, directory=str(self.folder))
        self.create(409, import_once=source, ingest={"auto_sync":True})
        self.create(400, import_once={**source, "directory":str(self.root.parent)})
        self.db.execute("UPDATE libraries SET enabled=0 WHERE id=?", (library["id"],))
        self.assertIn(self.client.get(url, params=params).status_code, (404, 409))
        self.assertIn(self.client.post("/api/projects", json={"name":"Test", "import_once":source}).status_code,
                      (404, 409))
        self.db.execute("UPDATE libraries SET enabled=1,last_scan_at=NULL WHERE id=?", (library["id"],))
        self.create(409, import_once=source)
        self.assert_no_project()

    def test_one_time_import_survives_missing_file_and_blocks_source_removal(self):
        library, _, source = self.snapshot()
        project = self.create(import_once=source)
        file_id = self.db.fetchone("SELECT file_id FROM asset_versions")["file_id"]
        url = f"/api/libraries/{library['id']}"
        offline = self.source.rename(self.root.parent / "offline.txt")
        scan_library(self.db, library, lambda *_: None, lambda: False)
        self.assertEqual(self.db.get_file(file_id)["status"], "missing")
        self.assertEqual(self.client.delete(url).status_code, 409)
        self.vectors.delete_library.assert_not_called()
        offline.rename(self.source)
        scan_library(self.db, library, lambda *_: None, lambda: False)
        self.assertEqual(self.db.get_file(file_id)["status"], "pending")
        self.assertEqual(self.db.fetchone("SELECT file_id FROM asset_versions")["file_id"], file_id)
        self.assertEqual(self.client.delete(url).status_code, 409)
        self.vectors.delete_library.assert_not_called()
        self.ws.delete_project(project["id"])
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.vectors.delete_library.assert_called_once_with(library["id"])
        self.assertIsNone(self.db.get_library(library["id"]))
        self.assertTrue(self.source.is_file())

    def test_comment_reference_and_binding_are_independent_removal_guards(self):
        library, _, _ = self.snapshot()
        project = self.create(directory=str(self.folder))
        url = f"/api/libraries/{library['id']}"
        self.assertEqual(self.client.delete(url).status_code, 409)
        self.ws.update_nas_settings(project["id"], None, False, False)
        asset = self.db.execute(
            "INSERT INTO assets(project_id,title,created_at,updated_at) VALUES(?, 'Clip','','')", (project["id"],))
        comment = self.db.execute(
            "INSERT INTO review_comments(asset_id,body,created_at,updated_at) VALUES(?, 'See brief','','')", (asset,))
        file_id = self.db.fetchone("SELECT id FROM files")["id"]
        self.db.execute("INSERT INTO comment_attachments(comment_id,file_id,name,created_at) VALUES(?,?,'brief','')",
                        (comment, file_id))
        self.source.rename(self.root.parent / "offline.txt")
        scan_library(self.db, library, lambda *_: None, lambda: False)
        self.assertEqual(self.db.get_file(file_id)["status"], "missing")
        self.assertEqual(self.client.delete(url).status_code, 409)
        self.vectors.delete_library.assert_not_called()
        self.ws.delete_comment(comment)
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.vectors.delete_library.assert_called_once_with(library["id"])
        self.assertIsNotNone(self.ws.get_project(project["id"]))

    def test_snapshot_detects_changes_and_rolls_back_incomplete_import(self):
        library, _, source = self.snapshot()
        self.db.execute("""CREATE TRIGGER abort_version BEFORE INSERT ON asset_versions
                           BEGIN SELECT RAISE(ABORT, 'failed version'); END""")
        self.create(409, import_once=source)
        self.assert_no_project()
        self.assertEqual(self.db.fetchall("SELECT * FROM assets"), [])
        self.db.execute("DROP TRIGGER abort_version")
        self.source.write_text("changed after preview")
        self.create(409, import_once=source)
        scan_library(self.db, library, lambda *_: None, lambda: False)
        self.create(409, import_once=source)
        self.folder.rename(self.root / "offline")
        self.create(400, import_once=source)
        self.assert_no_project()

    def test_snapshot_excludes_system_and_missing_files_and_rechecks_links(self):
        from app import main

        _, url, source = self.snapshot()
        params = {"path": str(self.folder)}
        sibling = self.root / "其他客户"
        sibling.mkdir()
        with patch.object(main, "settings", replace(main.settings, upload_root=self.folder)):
            self.assertEqual(self.client.get(url, params=params).status_code, 400)
            self.create(400, import_once=source)
        with patch.object(main, "settings", replace(main.settings, recycle_root=self.folder / "回收站")):
            self.create(400, import_once=source)
        moved = self.source.rename(sibling / self.source.name)
        self.source.symlink_to(moved)
        self.create(409, import_once=source)
        self.db.execute("UPDATE files SET status='missing' WHERE name=?", (self.source.name,))
        empty = self.client.get(url, params=params).json()
        self.assertEqual(empty["total"], 0)
        self.create(409, import_once={**source, "revision":empty["revision"]})
        self.assert_no_project()

    def test_project_keyword_exclusion_keeps_manual_text_and_literal_escapes(self):
        project = self.create()["id"]
        library = self.db.create_library("Test", str(self.root))
        scan_library(self.db, library, lambda *_: None, lambda: False)
        file = self.db.fetchone("SELECT * FROM files WHERE name='brief.txt'")
        self.ws.create_asset(project, file, None, "稿件", self.admin)
        with self.db.transaction() as conn:
            conn.execute("UPDATE files SET manual_caption='手写_100%', ai_caption='推理描述' WHERE id=?", (file["id"],))
        def hits():
            return [self.ws.list_assets(project, query=q)["total"]
                    for q in ("brief.txt", "手写_100%", "手写a100%", "推理描述", "稿件")]
        self.assertEqual(hits(), [1, 1, 0, 1, 1])
        self.ws.update_nas_settings(project, None, False, True)
        self.assertEqual(hits(), [1, 1, 0, 0, 1])
        self.ws.update_nas_settings(project, None, False, False)
        self.assertEqual(hits(), [1, 1, 0, 1, 1])

    def test_central_scope_admin_paging_concurrency_and_permission_preservation(self):
        a = self.create(directory=str(self.folder), all_members=True)
        b = self.create(name="Other", exclude_ai=True)
        url = "/api/index/projects"
        def change(item, enabled):
            return dict(project_id=item["id"], exclude_ai=enabled, revision=item["revision"])
        before = self.ws.nas_settings(a["id"])
        data = self.client.get(url + "?limit=1").json()
        self.assertEqual((data["total"], data["excluded"]), (2, 1))
        first = data["items"][0]
        second = self.client.get(url + "?limit=1&offset=1").json()["items"][0]
        self.assertEqual(second["id"], b["id"])
        self.assertTrue(first["bound"])
        self.assertEqual(self.client.get(url + "?excluded_only=true&q=oth").json()["items"], [second])
        self.assertNotIn(str(self.folder), str(data))
        changes = [change(first, True), change(second, False)]
        self.actor.update(role="member", user_id=self.member)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.patch(url, json={"changes": changes}).status_code, 403)
        self.assertEqual(self.client.post(url + f"/{a['id']}/reset", json={"revision":first["revision"]}).status_code, 403)
        self.actor.update(role="admin", user_id=self.admin)
        invalid = [changes[0], {**changes[1], "revision": "0"*64}]
        self.assertEqual(self.client.patch(url, json={"changes": invalid}).status_code, 409)
        self.assertEqual(before, self.ws.nas_settings(a["id"]))
        self.assertEqual(self.client.patch(url, json={"changes": changes}).json(), {"updated":2})
        self.assertEqual(self.ws.nas_settings(a["id"]), {**before, "exclude_ai":1})
        self.assertEqual(self.client.patch(url, json={"changes": changes}).status_code, 409)
        items = self.client.get("/api/projects").json()
        self.assertEqual([p["id"] for p in items if p["exclude_ai"]], [a["id"]])
        old_form = {"expected_exclude_ai": False, "exclude_ai":False, "directory":"", "all_members":False}
        self.assertEqual(self.client.put(f"/api/projects/{a['id']}/nas", json=old_form).status_code, 409)
        self.assertEqual(self.ws.nas_settings(a["id"]), {**before, "exclude_ai":1})

    def assert_no_project(self):
        for table in ("projects", "project_members", "project_statuses", "project_nas_settings", "audit_log", "tasks"):
            self.assertEqual(self.db.fetchall(f"SELECT * FROM {table}"), [], table)
        self.watcher.refresh.assert_not_called()
        self.submit.assert_not_called()

    def test_automatic_export_is_explicit_scoped_and_revocable(self):
        from app import main

        policy = {"sidecar": True, "editing": "720p"}
        directory = str(self.folder)
        self.create(409, ingest=policy)
        self.create(409, directory=directory, ingest={"sidecar": True})
        self.create(422, directory=directory, ingest={**policy, "sidecar": "true"})
        with patch.object(main, "settings", replace(main.settings, mutation_roots=())):
            self.create(409, directory=directory, ingest=policy)
        self.assert_no_project()
        writable = replace(main.settings, mutation_roots=((self.root, self.root),))
        with patch.object(main, "settings", writable):
            self.actor.update(role="member", user_id=self.member)
            self.create(403, directory=directory, ingest=policy)
            self.actor.update(role="admin", user_id=self.admin)
            pid = self.create(directory=directory, ingest=policy)["id"]
            self.assertTrue(self.ws.ingest_policy(pid)["sidecar"])
            self.db.initialize()
            self.assertTrue(self.ws.ingest_policy(pid)["sidecar"])
            self.ws.update_nas_settings(pid, None, False, False)
            self.assertNotIn("sidecar", self.ws.ingest_policy(pid))

    def test_auto_intake_requires_admin_and_valid_binding(self):
        policy = {"auto_sync": True, "playback":"480p", "editing":"720p"}
        self.create(409, ingest=policy)
        self.assert_no_project()
        self.create(422, directory=str(self.folder), ingest={"editing":"480p"})
        self.actor.update(role="member", user_id=self.member)
        self.create(403, ingest={"playback":"480p"})
        self.actor.update(role="admin", user_id=self.admin)
        project = self.create(directory=str(self.folder), ingest=policy)["id"]
        self.assertEqual(self.ws.ingest_policy(project), policy)
        self.ws.update_nas_settings(project, None, False, False)
        self.assertFalse(self.ws.ingest_policy(project)["auto_sync"])

    def test_admin_creates_a_bound_project_without_scheduling_an_import(self):
        folders = self.client.get("/api/libraries/folders", params={"path": str(self.root)}).json()
        chosen, = folders["folders"]
        project = self.create(directory=chosen["path"], all_members=True, exclude_ai=True)
        pid = project["id"]
        self.assertEqual((project["owner_id"], project["asset_count"]), (self.admin, 0))
        self.assertEqual(self.ws.access_role(pid, self.admin), "owner")
        self.assertEqual(self.ws.access_role(pid, self.member), "viewer")
        self.assertEqual(len(self.ws.list_statuses(pid)), 5)
        library, = self.db.list_libraries()
        self.assertEqual(library["path"], str(self.folder))
        path = f"/api/projects/{pid}"
        nas = self.client.get(path).json()["nas"]
        self.assertEqual(nas, {"bound": True, "online": True, "directory": str(self.folder),
                               "all_members": True, "exclude_ai": True})
        self.watcher.refresh.assert_called_once_with()
        self.submit.assert_not_called()
        self.assertEqual(self.db.fetchall("SELECT * FROM files"), [])
        self.assertNotIn(str(self.folder), str(self.db.list_audit()))
        self.assertEqual(self.client.post(path + "/nas/sync").status_code, 202)
        self.submit.assert_awaited_once_with("project_nas_sync", {
            "project_id": pid, "directory": str(self.folder), "library_id": library["id"],
        }, priority=7, user_id=self.admin)
        self.actor.update(user_id=self.member, role="member", username="member")
        self.assertEqual(self.client.get(path).json()["nas"], {**nas, "directory": ""})
        self.assertEqual(self.client.post(path + "/nas/sync").status_code, 403)

    def test_existing_library_and_subdirectory_exclusions_preserve_sibling_files(self):
        (self.root / "outside.txt").write_text("Other project")
        library = self.db.create_library("Root", str(self.root))
        scan_library(self.db, library, lambda *_: None, lambda: False)
        root_project = self.create(directory=str(self.root))
        project = self.create(directory=str(self.folder), exclude_ai=True)
        for item in (project, root_project):
            self.assertEqual(self.ws.nas_settings(item["id"])["library_id"], library["id"])
        self.assertEqual(len(self.db.list_libraries()), 1)
        self.assertEqual(self.db.fetchall("SELECT * FROM assets"), [])
        excluded = {row["name"]: self.db.ai_excluded(row["id"]) for row in self.db.fetchall("SELECT id,name FROM files")}
        self.assertEqual(excluded, {"brief.txt": True, "outside.txt": False})
        self.submit.assert_not_called()

    def test_member_can_create_only_virtual_projects_and_cannot_probe_directories(self):
        self.actor.update(user_id=self.member, role="member", username="member")
        with patch("app.main._safe_library_path") as resolve:
            self.create(403, directory=str(self.folder))
            self.create(403, directory=str(self.root / "missing"))
            self.create(403, exclude_ai=True)
            self.create(403, exclude_ai=False)
            self.create(403, all_members=True)
            resolve.assert_not_called()
        self.assert_no_project()
        pid = self.create(all_members=False)["id"]
        self.assertEqual(self.ws.access_role(pid, self.member), "owner")
        self.assertEqual(self.db.list_libraries(), [])
        self.assertEqual(self.db.fetchall("SELECT * FROM project_nas_settings"), [])
        self.watcher.refresh.assert_not_called()

    def test_virtual_project_can_exclude_ai_without_a_library_as_before(self):
        pid = self.create(exclude_ai=True)["id"]
        self.assertEqual(self.ws.nas_settings(pid), {
            "library_id": None, "directory": "", "all_members": 0, "exclude_ai": 1,
        })
        self.assertEqual(self.db.list_libraries(), [])
        self.watcher.refresh.assert_not_called()

    def test_disallowed_paths_and_invalid_values_do_not_create_empty_projects(self):
        self.create(400, name="   ")
        outside = self.root.parent / "separate"
        outside.mkdir()
        link = self.root / "outside"
        link.symlink_to(outside, target_is_directory=True)
        for path in (str(outside), str(link), str(self.source), str(self.root / "missing"), None, ".", "   "):
            with self.subTest(path=path):
                self.create(400, directory=path)
        self.create(422, directory="")
        self.create(422, directory="/" * 4097)
        self.create(422, directory=str(self.folder), exclude_ai="yes")
        with patch("app.main.os.access", return_value=False):
            self.create(403, directory=str(self.folder))

        # A selected directory can be replaced while the request waits to start its transaction.
        def replace_after_check(path, _mode):
            path.rename(self.root / "moved")
            path.symlink_to(outside, target_is_directory=True)
            return True

        with patch("app.main.os.access", side_effect=replace_after_check):
            self.create(409, directory=str(self.folder))
        self.assert_no_project()
        self.assertEqual(self.db.list_libraries(), [])

    def test_disabled_and_overlapping_roots_follow_existing_nas_rules(self):
        library = self.db.create_library("Existing", str(self.folder))
        self.create(409, directory=str(self.root))
        self.db.execute("UPDATE libraries SET enabled=0 WHERE id=?", (library["id"],))
        self.create(409, directory=str(self.folder))
        self.assert_no_project()
        self.assertEqual(len(self.db.list_libraries()), 1)

    def test_late_failure_rolls_back_library_project_owner_and_settings_together(self):
        self.db.execute("""CREATE TRIGGER abort_status BEFORE INSERT ON project_statuses
                           BEGIN SELECT RAISE(ABORT, 'failed status'); END""")
        self.create(409, directory=str(self.folder), all_members=True, exclude_ai=True)
        self.assert_no_project()
        self.assertEqual(self.db.list_libraries(), [])
        self.assertEqual(self.source.read_text(), "Keep this file in place")

    def nas_intake(self, *, excluded=False, writable=True):
        from app import main
        mapping = ((self.root, self.root),) if writable else ()
        self.enterContext(patch.object(main, "settings", replace(main.settings, mutation_roots=mapping,
                                                                 max_upload_bytes=128)))
        main.state.tasks.submit = self.submit
        self.pid = self.create(directory=str(self.folder), exclude_ai=excluded)["id"]
        parent = self.ws.create_folder(self.pid, "原片", None)
        self.child = self.ws.create_folder(self.pid, "第二天", parent["id"])
        self.nas = f"/api/projects/{self.pid}/nas"
        self.params = {"folder_id": self.child["id"]}
        self.path = self.folder / "原片" / "第二天"
        reply = self.client.get(self.nas + "/upload-target", params=self.params)
        if writable:
            self.assertEqual(reply.status_code, 200, reply.text)
            self.assertEqual(reply.json()["directory"], str(self.path))
            self.params["revision"] = reply.json()["revision"]
        return reply

    def upload(self, name="片段.txt", content=b"original", status=201):
        from urllib.parse import quote
        reply = self.client.post(self.nas + "/uploads", params=self.params, headers={"X-Filename": quote(name)},
                                 content=content)
        self.assertEqual(reply.status_code, status, reply.text)
        self.assertFalse(list(self.root.rglob(".nas-ai-import-*")))
        if reply.status_code == 201:
            self.params["revision"] = reply.json()["revision"]
        return reply.json()

    def test_nas_upload_registers_one_reference_respects_exclusion_and_no_overwrite(self):
        self.nas_intake(excluded=True)
        self.assertFalse(self.path.exists())
        saved = self.upload()
        self.assertEqual((self.path / "片段.txt").read_bytes(), b"original")
        self.assertTrue(self.db.ai_excluded(saved["file_id"]))
        self.submit.assert_not_called()
        asset, = saved["asset_ids"]
        self.assertEqual(self.db.fetchone("SELECT folder_id FROM assets WHERE id=?", (asset,))["folder_id"],
                         self.child["id"])
        self.upload(content=b"updated", status=409)
        self.assertEqual((self.path / "片段.txt").read_bytes(), b"original")
        (self.path / "片段.txt").unlink()
        self.upload(content=b"updated", status=409)
        self.assertFalse((self.path / "片段.txt").exists())
        self.assertEqual(self.ws.get_project(self.pid)["asset_count"], 1)

    def test_nas_upload_indexes_only_when_allowed(self):
        self.nas_intake()
        saved = self.upload()
        self.submit.assert_awaited_once_with("index_files", {"file_ids": [saved["file_id"]]},
                                            priority=9, user_id=self.admin)

    def test_nas_upload_rejects_malformed_names_limits_and_unindexed_collisions(self):
        self.nas_intake()
        for name in ("", "../note.txt", ".hidden", r"x\y", "a/b"):
            self.upload(name, status=400)
        self.upload(content=b"x" * 129, status=413)
        self.path.mkdir(parents=True)
        self.params["revision"] = self.client.get(self.nas + "/upload-target", params=self.params).json()["revision"]
        self.upload(content=b"", status=400)
        existing = self.path / "原有.txt"
        existing.write_bytes(b"keep")
        self.upload(existing.name, status=409)
        self.assertEqual(existing.read_bytes(), b"keep")

    def test_nas_upload_readonly_and_role(self):
        self.assertEqual(self.nas_intake(writable=False).status_code, 409)
        self.params["revision"] = "0" * 64
        self.upload(status=409)
        self.actor.update(user_id=self.member, role="member")
        self.upload(status=403)
        self.assertFalse(self.path.exists())

    def test_nas_upload_changed_folder_and_symlink(self):
        self.nas_intake()
        outside = self.root.parent / "outside"
        outside.mkdir()
        (self.folder / "原片").symlink_to(outside, target_is_directory=True)
        self.upload(status=409)
        self.assertEqual(list(outside.iterdir()), [])
        (self.folder / "原片").unlink()
        parent = self.child["parent_id"]
        self.ws.update_folder(self.pid, self.child["id"], "第三天", parent, "第二天", parent)
        self.upload(status=409)
        self.assertFalse(self.path.parent.exists())

    def test_nas_upload_revoked_during_transfer(self):
        from app import main
        self.nas_intake()
        authorize = main._nas_upload_destination

        def changed(*args):
            target = authorize(*args)
            self.db.execute("UPDATE users SET enabled=0 WHERE id=?", (self.admin,))
            return target

        with patch.object(main, "_nas_upload_destination", side_effect=changed):
            self.upload(status=403)
        self.assertFalse((self.path / "片段.txt").exists())

    def test_nas_upload_registration_failure_never_removes_original(self):
        self.nas_intake()
        with self.assertLogs("app.main", "ERROR"), patch.object(self.ws, "import_asset", side_effect=ValueError):
            self.assertIn("已保存", self.upload(status=503)["detail"])
        self.assertEqual((self.path / "片段.txt").read_bytes(), b"original")

    def test_nas_upload_between_enumeration_and_pruning_survives(self):
        self.nas_intake()
        library, = self.db.list_libraries()
        prune = self.db.mark_missing_files
        saved = {}

        def upload_then_prune(*args):
            saved.update(self.upload())
            return prune(*args)

        with patch.object(self.db, "mark_missing_files", side_effect=upload_then_prune):
            result = scan_library(self.db, library, lambda *_: None, lambda: False)
        self.assertEqual(result["removed"], 0)
        self.assertNotEqual(self.db.get_file(saved["file_id"])["status"], "missing")
        (self.path / "片段.txt").unlink()
        result = scan_library(self.db, library, lambda *_: None, lambda: False)
        self.assertEqual(result["removed_file_ids"], [saved["file_id"]])
        self.assertEqual(self.db.get_file(saved["file_id"])["status"], "missing")

    def test_nas_upload_existing_directory_replaced_after_confirmation(self):
        self.nas_intake()
        self.upload(name="first.txt")
        self.upload(name="second.txt")
        self.path.rename(self.path.with_name("归档"))
        self.path.mkdir()
        self.upload(name="third.txt", status=409)
        self.assertEqual(list(self.path.iterdir()), [])
