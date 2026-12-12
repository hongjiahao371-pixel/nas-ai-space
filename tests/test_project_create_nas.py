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

    def assert_no_project(self):
        for table in ("projects", "project_members", "project_statuses", "project_nas_settings", "audit_log", "tasks"):
            self.assertEqual(self.db.fetchall(f"SELECT * FROM {table}"), [], table)
        self.watcher.refresh.assert_not_called()
        self.submit.assert_not_called()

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
