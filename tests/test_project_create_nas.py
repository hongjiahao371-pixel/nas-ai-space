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
        state = SimpleNamespace(database=self.db, workspaces=self.ws, tasks=tasks, watcher=self.watcher)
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
