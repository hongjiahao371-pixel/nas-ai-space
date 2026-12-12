import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.database import Database
from app.services.workspaces import WorkspaceService


class ProjectAssigneeTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db = Database(Path(work.name) / "assignments.db")
        self.db.initialize()
        self.service = WorkspaceService(self.db)
        self.owner = self.user("producer")
        self.editor = self.user("editor")
        self.project = self.service.create_project("Film", "", "#123456", self.owner)["id"]
        self.service.set_member(self.project, self.editor, "editor")

    def user(self, name, role="member"):
        return self.db.create_user(name, name, "unused-test-hash", role, [])["id"]

    def assigned(self, project, user):
        asset = self.db.execute(
            """INSERT INTO assets(project_id, title, rating, created_by, created_at, updated_at)
               VALUES (?, 'Shot', 4, ?, '2026-06-01', '2026-06-02')""",
            (project, user),
        )
        self.service.update_asset(asset, {"assignee_id": user}, partial=True)
        self.db.execute("UPDATE assets SET updated_at='2026-06-02' WHERE id=?", (asset,))
        return asset

    def snapshot(self):
        return self.db.fetchall("SELECT * FROM assets ORDER BY id")

    def test_private_revocation_only_clears_assignments_in_the_affected_project(self):
        other = self.service.create_project("Other", "", "#123456", self.owner)["id"]
        self.service.set_member(other, self.editor, "viewer")
        affected = {self.assigned(self.project, self.editor) for _ in range(2)}
        self.assigned(other, self.editor)
        self.assigned(self.project, self.owner)
        expected = self.snapshot()
        for asset in expected:
            if asset["id"] in affected:
                asset["assignee_id"] = None
        self.service.remove_member(self.project, self.editor)
        self.assertEqual(self.snapshot(), expected)
        self.assertEqual(self.service.access_role(self.project, self.editor), "")
        self.assertEqual(self.service.access_role(other, self.editor), "viewer")
        with self.assertRaisesRegex(ValueError, "负责人不是项目成员"):
            self.service.update_asset(min(affected), {"assignee_id": self.editor}, partial=True)

    def test_removing_public_project_grant_retains_assignments_and_viewer_access(self):
        self.service.set_visibility(self.project, True)
        self.assigned(self.project, self.editor)
        expected = self.snapshot()
        self.service.remove_member(self.project, self.editor)
        self.assertEqual(self.service.access_role(self.project, self.editor), "viewer")
        self.assertEqual(self.snapshot(), expected)

    def test_visibility_and_nas_controls_only_clear_implicit_viewers_on_transition(self):
        admin = self.user("sys", "admin")
        for index, use_nas in enumerate((False, True)):
            project = self.service.create_project(f"Team {index}", "", "#123456", self.owner, all_members=True)["id"]
            self.assigned(project, self.owner)
            for user in (self.editor, admin):
                self.service.set_member(project, user, "editor")
                self.assigned(project, user)
                self.service.remove_member(project, user)
            kept = self.user(f"member{index}")
            self.service.set_member(project, kept, "editor")
            self.assigned(project, kept)
            expected = self.snapshot()
            for asset in expected:
                if asset["project_id"] == project and asset["assignee_id"] == self.editor:
                    asset["assignee_id"] = None
            if use_nas:
                self.service.update_nas_settings(project, None, False, True)
            else:
                self.service.set_visibility(project, False)
            self.assertEqual(self.snapshot(), expected)
            self.assertEqual(self.service.access_role(project, self.editor), "")

    def test_project_owner_and_global_administrators_keep_assignments(self):
        self.assigned(self.project, self.owner)
        with self.assertRaisesRegex(ValueError, "不能移除项目所有者"):
            self.service.remove_member(self.project, self.owner)
        self.assertEqual(self.service.access_role(self.project, self.owner), "owner")
        for role in ("admin", "owner"):
            user = self.user(role, role)
            self.service.set_member(self.project, user, "editor")
            self.assigned(self.project, user)
            expected = self.snapshot()
            self.service.remove_member(self.project, user)
            self.assertEqual(self.snapshot(), expected)
            self.assertEqual(self.service.access_role(self.project, user, admin=True), "owner")
            self.assertNotIn(user, [m["id"] for m in self.service.list_members(self.project)])

    def test_no_grant_is_a_no_op_even_for_historical_assignments(self):
        self.assigned(self.project, self.editor)
        self.db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (self.project, self.editor))
        expected = self.snapshot()
        self.service.set_visibility(self.project, False)
        self.service.update_nas_settings(self.project, None, False, True)
        self.service.remove_member(self.project, self.editor)
        self.assertEqual(self.snapshot(), expected)

    def test_failed_unassignment_rolls_back_revocation(self):
        self.assigned(self.project, self.editor)
        expected = self.snapshot()
        self.db.execute("""CREATE TRIGGER reject_unassignment BEFORE UPDATE OF assignee_id ON assets
                           BEGIN SELECT RAISE(ABORT, 'unavailable'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.remove_member(self.project, self.editor)
        self.assertEqual(self.service.access_role(self.project, self.editor), "editor")
        self.assertEqual(self.snapshot(), expected)
