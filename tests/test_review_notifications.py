"""Review notification access, recipient isolation and pre-comment-link database upgrades."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.database import Database
from app.services.workspaces import WorkspaceService


class ReviewNotificationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(Path(tmp.name) / "notices.db")
        self.db.initialize()
        self.addCleanup(self.db.close)
        self.ws = WorkspaceService(self.db)
        self.owner = self.db.create_user("owner", "Owner", "fixture", "member", [])["id"]
        self.user = self.db.create_user("editor", "Editor", "fixture", "member", [])["id"]
        self.project, self.asset = self.make_project("Secret")

    def make_project(self, title):
        project = self.ws.create_project(title, "", "#123456", self.owner)["id"]
        self.ws.set_member(project, self.user, "reviewer")
        asset = self.db.execute(
            "INSERT INTO assets(project_id,title,created_at,updated_at) VALUES (?,?,'2026-01-01','2026-01-01')",
            (project, title),
        )
        return project, asset

    def comment(self, body, *, asset=None, version=None, parent=None, guest=False):
        return self.ws.add_comment(
            asset or self.asset, version, body, "text", None, None, None, None, [],
            "external" if guest else "team", None if guest else self.owner, "Guest", parent_id=parent,
        )["id"]

    def legacy(self, asset):
        return self.db.execute(
            """INSERT INTO notifications(user_id,type,title,body,target_type,target_id,created_at)
               VALUES (?,'review.comment','Old title','Old body','asset',?,'2026-01-01')""",
            (self.user, str(asset)),
        )

    def test_private_revoke_filters_before_api_limit_offset_and_read_operations(self):
        from app import main

        actor = {"user_id": self.user, "role": "member", "username": "editor"}
        tasks = SimpleNamespace(share_cloud_cache=SimpleNamespace(configured=False))
        self.enterContext(patch.object(main, "state", SimpleNamespace(tasks=tasks, workspaces=self.ws, database=self.db)))
        self.enterContext(patch.dict(main.app.dependency_overrides, {main.require_auth: lambda: actor}))
        client = TestClient(main.app)
        self.addCleanup(client.close)
        _, safe = self.make_project("Other")
        first = self.comment("First", asset=safe)
        self.comment("Hidden 1")
        second = self.comment("Second", asset=safe)
        self.comment("Hidden 2")
        hidden = self.legacy(self.asset)
        self.ws.remove_member(self.project, self.user)
        for offset, ids in enumerate(([second], [first], [])):
            response = client.get("/api/notifications", params={"limit": 1, "offset": offset})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["unread"], 2)
            self.assertEqual([n["comment_id"] for n in response.json()["items"]], ids)
            self.assertNotIn("Secret", response.text)
            self.assertNotIn("Hidden", response.text)
        self.assertEqual(client.get("/api/notifications?offset=-1").status_code, 422)
        self.assertTrue(client.post(f"/api/notifications/read?notification_id={hidden}").is_success)
        self.assertTrue(client.post("/api/notifications/read").is_success)
        self.assertEqual(client.get("/api/notifications").json()["unread"], 0)
        self.assertEqual(self.db.fetchone(
            "SELECT COUNT(*) AS n FROM notifications WHERE user_id=? AND read_at IS NULL", (self.user,),
        )["n"], 3)

    def test_live_public_admin_and_owner_access_do_not_depend_on_an_explicit_role(self):
        comment = self.comment("Customer feedback", guest=True)
        self.ws.set_visibility(self.project, True)
        self.ws.remove_member(self.project, self.user)
        self.assertEqual(self.ws.list_notifications(self.user)[0]["comment_id"], comment)
        self.ws.set_visibility(self.project, False)
        self.assertEqual(self.ws.list_notifications(self.user), [])
        self.assertEqual(self.ws.unread_notifications(self.user), 0)
        for role in ("owner", "admin", "member"):
            self.db.execute("UPDATE users SET role=? WHERE id=?", (role, self.user))
            self.assertEqual(self.ws.unread_notifications(self.user), int(role != "member"))
        self.db.execute("DELETE FROM project_members WHERE user_id=?", (self.owner,))
        owner_alert, = self.ws.list_notifications(self.owner)
        self.assertEqual(owner_alert["comment_id"], comment)
        self.ws.read_notifications(self.user, owner_alert["id"])
        self.assertEqual(self.ws.unread_notifications(self.owner), 1)

    def test_project_targets_and_deleted_assets_are_not_exempt_from_access_checks(self):
        project_notice = self.db.execute(
            """INSERT INTO notifications(user_id,type,title,target_type,target_id,created_at)
               VALUES (?,'project.update','Old title','project',?,'2026-01-01')""",
            (self.user, str(self.project)),
        )
        self.legacy(self.asset)
        self.assertEqual(self.ws.unread_notifications(self.user), 2)
        self.ws.delete_asset(self.asset)
        self.assertEqual([row["id"] for row in self.ws.list_notifications(self.user)], [project_notice])
        self.ws.remove_member(self.project, self.user)
        self.assertEqual(self.ws.unread_notifications(self.user), 0)
        self.assertEqual(self.ws.list_notifications(self.user), [])

    def test_old_db_alerts_keep_their_asset_but_never_guess_a_comment(self):
        self.db.execute("DROP TABLE notifications")
        self.db.execute(
            """CREATE TABLE notifications (
               id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, type TEXT, title TEXT, body TEXT,
               target_type TEXT, target_id TEXT, read_at TEXT, created_at TEXT)"""
        )
        old = self.legacy(self.asset)
        self.db.initialize()
        self.db.initialize()
        current = self.comment("Old body")
        latest, original = self.ws.list_notifications(self.user)
        self.assertEqual(latest["comment_id"], current)
        self.assertEqual((original["id"], original["comment_id"], original["target_id"]), (old, None, str(self.asset)))
        self.ws.delete_comment(current)
        self.assertEqual(self.ws.list_notifications(self.user), [original])
        self.ws.remove_member(self.project, self.user)
        self.assertEqual(self.ws.unread_notifications(self.user), 0)
        self.assertEqual(self.ws.list_notifications(self.user), [])
        self.assertEqual(self.db.fetchall("PRAGMA foreign_key_check"), [])

    def test_reply_links_survive_archive_restore_and_follow_comment_deletion(self):
        versions = [self.db.execute(
            """INSERT INTO asset_versions(asset_id,version_number,file_name,created_at)
               VALUES (?,?,'shot.mp4','2026-01-01')""", (self.asset, n),
        ) for n in (1, 2)]
        first = self.comment("Original cut", version=versions[0])
        reply = self.comment("Reply", version=versions[0], parent=first)
        self.assertEqual([n["comment_id"] for n in self.ws.list_notifications(self.user)], [reply, first])
        self.assertEqual(self.ws.list_notifications(self.owner), [])
        self.ws.update_version(versions[0], {"archived": True})
        self.assertEqual(self.ws.list_notifications(self.user), [])
        self.assertEqual(self.ws.unread_notifications(self.user), 0)
        self.ws.update_version(versions[0], {"archived": False})
        self.assertEqual(self.ws.unread_notifications(self.user), 2)
        self.ws.delete_comment(reply)
        self.assertEqual([n["comment_id"] for n in self.ws.list_notifications(self.user)], [first])

    def test_missing_or_mismatched_targets_cannot_expose_history_or_hide_personal_tasks(self):
        _, safe = self.make_project("Other")
        self.legacy(self.asset)
        comment = self.comment("Do not route to another asset")
        self.db.execute("UPDATE notifications SET target_id=? WHERE comment_id=?", (str(safe), comment))
        self.assertEqual(self.ws.unread_notifications(self.user), 1)
        self.legacy(f"{safe}.0")
        self.ws.delete_asset(self.asset)
        task = self.db.create_task("analyze_duplicates", {}, user_id=self.user)
        self.db.finish_task_with_notification(task, self.user)
        notice, = self.ws.list_notifications(self.user)
        self.assertEqual((notice["type"], notice["target_id"]), ("task.finished", str(task)))
        self.assertEqual(self.ws.unread_notifications(self.user), 1)
        self.ws.read_notifications(self.user, notice["id"])
        self.assertEqual(self.ws.unread_notifications(self.user), 0)
