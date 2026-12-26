"""Project tag maintenance with real SQLite transactions and live smart-folder filters."""
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient


class ProjectTagTests(unittest.TestCase):
    def setUp(self):
        from app import main
        from app.database import Database
        from app.services.scanner import scan_library
        from app.services.workspaces import WorkspaceService

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        library = root / "library"
        library.mkdir()
        (library / "brief.txt").write_text("source")
        self.db = Database(root / "test.db")
        self.db.initialize()
        self.addCleanup(self.db.close)
        scan_library(self.db, self.db.create_library("Test", str(library)), lambda *_: None, lambda: False)
        self.file = self.db.fetchone("SELECT * FROM files WHERE name='brief.txt'")
        self.owner = self.db.create_user("owner", "Owner", "fixture", "owner", [])["id"]
        self.member = self.db.create_user("member", "Member", "fixture", "member", [])["id"]
        self.ws = WorkspaceService(self.db)
        self.project = self.ws.create_project("One", "", "#123456", self.owner)["id"]
        self.other = self.ws.create_project("Two", "", "#123456", self.owner)["id"]
        self.actor = {"role": "member", "username": "owner", "user_id": self.owner}
        tasks = SimpleNamespace(share_cloud_cache=SimpleNamespace(configured=False))
        self.enterContext(patch.object(main, "state", SimpleNamespace(database=self.db, workspaces=self.ws, tasks=tasks)))
        self.enterContext(patch.dict(main.app.dependency_overrides, {main.require_auth: lambda: self.actor}))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.path = f"/api/projects/{self.project}/tags"

    def asset(self, *tags, project=None):
        pid = project or self.project
        asset = self.ws.create_asset(pid, self.file, None, "Original", self.owner)["id"]
        self.ws.batch_update_assets(pid, [asset], None, list(tags))
        return asset

    def assigned(self, asset):
        return [row["name"] for row in self.db.fetchall(
            "SELECT name FROM project_asset_tags WHERE asset_id=? ORDER BY tag_key", (asset,),
        )]

    def folder(self, name, tags, *, project=None, **rules):
        return self.db.execute(
            "INSERT INTO project_smart_folders(project_id,name,filters_json) VALUES (?,?,?)",
            (project or self.project, name, json.dumps({**rules, "tags": tags}, ensure_ascii=False)),
        )

    def rules(self, folder):
        return json.loads(self.db.fetchone("SELECT filters_json FROM project_smart_folders WHERE id=?", (folder,))["filters_json"])

    def test_select_all_uses_filtered_snapshot_and_rejects_overflow(self):
        path = f"/api/projects/{self.project}/assets"
        with self.db.transaction() as connection:
            connection.executemany(
                "INSERT INTO assets(project_id, title, created_at, updated_at) VALUES(?, ?, '', '')",
                [(self.project, f"take-{i:03}") for i in range(500)] +
                [(self.project, "excluded"), (self.other, "take-outsider")],
            )
        response = self.client.get(path, params={"selection_only": True})
        self.assertEqual(response.status_code, 400)
        self.assertIn("500", response.json()["detail"])
        params = {"selection_only": True, "q": "take", "limit": 1, "offset": 5, "sort": "name"}
        result = self.client.get(path, params=params).json()
        ids = [x["id"] for x in self.db.fetchall(
            "SELECT id FROM assets WHERE project_id=? AND title LIKE 'take-%' ORDER BY title", (self.project,),
        )]
        self.assertEqual(result, {"asset_ids": ids, "total": 500})
        subset = self.client.get(path, params={**params, "asset_id": [ids[0], ids[-1], ids[-1]+1]})
        self.assertEqual(subset.json(), {"asset_ids": [ids[0], ids[-1]], "total": 2})
        self.assertEqual(self.client.get(path, params={**params, "asset_id": ids[:101]}).status_code, 422)
        edit = self.client.patch(path + "/batch", json={"asset_ids": ids, "rating": 5, "assignee_id": self.owner})
        self.assertEqual(edit.json(), {"selected": 500, "updated": 500})
        remaining = self.client.get(path, params={"assignee_id": 0}).json()
        self.assertEqual([x["title"] for x in remaining["items"]], ["excluded"])

    def test_batch_assignment_permissions_and_atomicity(self):
        path = f"/api/projects/{self.project}/assets"
        ids = [self.asset("team"), self.asset("team")]
        changes = {"asset_ids": ids, "assignee_id": self.member, "add_tags": ["done"], "rating": 3}
        self.assertEqual(self.client.patch(path + "/batch", json=changes).status_code, 409)
        self.ws.set_member(self.project, self.member, "editor")
        self.db.execute("UPDATE users SET enabled = 0 WHERE id = ?", (self.member,))
        self.assertEqual(self.client.patch(path + "/batch", json=changes).status_code, 409)
        with self.assertRaisesRegex(ValueError, "负责人"):
            self.ws.update_asset(ids[0], {"assignee_id": self.member}, partial=True)
        self.db.execute("UPDATE users SET enabled = 1 WHERE id = ?", (self.member,))
        for aid in ids:
            self.assertEqual(self.assigned(aid), ["team"])
            self.assertIsNone(self.ws.asset_detail(aid)["assignee_id"])
            self.assertEqual(self.ws.asset_detail(aid)["rating"], 0)
        self.actor.update(user_id=self.member, username="member")
        self.assertEqual(self.client.patch(path + "/batch", json=changes).json()["updated"], 2)
        self.assertEqual(self.client.patch(path + "/batch", json=changes).json()["updated"], 0)
        self.ws.set_member(self.project, self.member, "viewer")
        self.assertEqual(self.client.get(path, params={"selection_only": True}).status_code, 403)
        self.assertEqual(self.client.patch(path + "/batch", json=changes).status_code, 403)
        self.assertEqual(self.client.get(path, params={"assignee_id": self.member}).json()["total"], 2)

    def test_smart_selection_keeps_omitted_fields_and_clears_explicit_values(self):
        path = f"/api/projects/{self.project}/assets"
        ids = [self.asset("set"), self.asset("set", "ready"), self.asset("set", "ready")]
        changes = {"asset_ids": ids, "rating": 5, "assignee_id": self.owner, "status": "review"}
        self.assertEqual(self.client.patch(path + "/batch", json=changes).json()["updated"], 3)
        self.client.patch(path + "/batch", json={"asset_ids": [ids[-1]], "rating": 3}).raise_for_status()
        smart = self.folder("Assigned", ["set", "ready"], min_rating=4, assignee_id=self.owner)
        params = {"selection_only": True, "smart_folder_id": smart}
        self.assertEqual(self.client.get(path, params=params).json(), {"asset_ids": [ids[1]], "total": 1})
        clear = {"asset_ids": [ids[1]], "assignee_id": None, "status": "", "rating": 0}
        self.assertEqual(self.client.patch(path + "/batch", json=clear).json()["updated"], 1)
        self.assertEqual(self.client.get(path, params=params).json(), {"asset_ids": [], "total": 0})
        empty = {"selection_only": True, "assignee_id": 0, "status_is_empty": True, "max_rating": 0}
        self.assertEqual(self.client.get(path, params=empty).json()["asset_ids"], [ids[1]])
        self.assertEqual(self.ws.asset_detail(ids[-1])["assignee_id"], self.owner)

    def page(self, **params):
        response = self.client.get(self.path, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def change(self, name, action="delete", target=None, status=200):
        payload = {"name": name, "action": action}
        if target is not None:
            payload["target"] = target
        response = self.client.post(self.path + "/manage", json=payload)
        self.assertEqual(response.status_code, status, response.text)
        if status == 200:
            self.assertEqual(response.json(), {"ok": True})
        return response.json()

    def test_filter_spellings_use_the_catalog_casefold_and_existing_target(self):
        self.asset("Straße", "Été")
        response = self.client.post(self.path + "/manage", json={
            "name": "Straße", "action": "merge", "target": "été",
            "filter_tags": ["STRASSE", "strasse", "ÉTÉ", "ETE", "原样保留"],
        })
        self.assertEqual(response.json(), {"ok": True, "target": "Été", "matches": ["STRASSE", "strasse", "ÉTÉ"]})

    def test_permissions_and_validation(self):
        asset = self.asset("A")
        self.actor.update(user_id=self.member, username="member")
        self.assertEqual(self.client.get(self.path).status_code, 404)
        self.change("A", "rename", "B", 404)
        for role in ("viewer", "reviewer", "editor"):
            self.ws.set_member(self.project, self.member, role)
            self.assertEqual(self.client.get(self.path).status_code, 403)
            self.change("A", "rename", "B", 403)
        self.ws.set_member(self.project, self.member, "manager")
        self.assertEqual(self.page()["total"], 1)
        for params in ({"state": "used"}, {"offset": -1}, {"limit": 0}, {"limit": 101}):
            self.assertEqual(self.client.get(self.path, params=params).status_code, 422)
        for target in (None, "  ", "x" * 41, "x,y", "新，旧"):
            self.change("A", "rename", target, 422)
        self.change("A", "delete", "B", 422)
        self.change("A", "unknown", "B", 422)
        self.change("A", "rename", "B")
        self.assertEqual(self.assigned(asset), ["B"])
        row = self.db.fetchone("SELECT * FROM audit_log WHERE action='project.tag.rename'")
        self.assertEqual((row["actor"], row["user_id"], row["target_id"]), ("member", self.member, str(self.project)))
        self.assertEqual(json.loads(row["detail_json"])["target"], "B")

    def test_catalog_legacy_assignments_unicode_pagination_and_rule_only_names(self):
        self.assertEqual(self.page()["counts"], {"total": 0, "unused": 0})
        a = self.asset("Straße", "50%_gray", "Unused", "Café")
        self.asset("STRASSE")
        self.asset("Other", project=self.other)
        self.ws.batch_update_assets(self.project, [a], None, [], remove_tags=["unused"])
        self.db.execute("DELETE FROM project_tags WHERE project_id=? AND tag_key='strasse'", (self.project,))
        self.folder("Private folder", ["STRASSE", " Straße ", "Rule only"])
        self.folder("Team", ["strasse"])
        self.folder("Other", ["strasse"], project=self.other)
        first = self.page(limit=2)
        rest = self.page(offset=2)
        self.assertEqual(first["counts"], {"total": 5, "unused": 1})
        self.assertEqual(first["total"], 5)
        self.assertEqual(first["items"] + rest["items"], self.page()["items"])
        self.assertEqual(self.page(q="%_")["items"][0]["name"], "50%_gray")
        self.assertEqual(self.page(q="%X")["items"], [])
        self.assertEqual(self.page(q="cafe\u0301")["total"], 1)
        item, = self.page(q="STRASSE")["items"]
        self.assertEqual((item["assets"], item["folders"]), (2, 2))
        self.assertEqual(self.page(state="unused")["items"], [{"name": "Unused", "assets": 0, "folders": 0}])
        self.assertEqual(self.page(q="rule")["items"], [{"name": "Rule only", "assets": 0, "folders": 1}])
        self.assertNotIn("Private folder", str(first))
        self.change("Rule only", status=409)
        self.change("STRASSE", status=409)
        self.change("Other", status=404)
        self.change("unused")
        self.change("unused", status=404)
        self.assertEqual(self.page()["counts"], {"total": 4, "unused": 0})
        self.change("straße", "rename", "New")
        self.assertEqual(self.page(q="new")["items"], [{"name": "New", "assets": 2, "folders": 2}])

    def test_rename_preserves_live_customer_scope_dates_other_rules_and_projects(self):
        eligible = self.asset("交付", "Straße")
        excluded = self.asset("Straße")
        self.asset("交付")
        other = self.asset("STRASSE", project=self.other)
        foreign = self.folder("Foreign", ["Straße"], project=self.other)
        folder = self.folder("Review", ["交付", "STRASSE"], kind="document", query="Original")
        private = self.folder("Private", ["X", " Straße ", "Y"], **{
            "date_timezone": "America/New_York", "visibility": "private", "creator_id": self.member,
            "user_data": {"tags": ["Straße"]},
        })
        before = self.rules(private)
        options = {"scope": "smart", "smart_folder_id": folder}
        share, _ = self.ws.create_share(
            self.project, None, "Review", "", None, False, False, False, "", "", self.owner, options,
        )
        share["options"] = options

        def visible():
            return [r["id"] for r in self.ws.list_assets(self.project, **self.ws.share_asset_filters(share))["items"]]

        timestamps = self.db.fetchall("SELECT id,updated_at FROM assets ORDER BY id")
        self.assertEqual(visible(), [eligible])
        self.change("STRASSE", "rename", "   新   标签   ")
        self.assertEqual(visible(), [eligible])
        self.assertFalse(self.ws.share_allows_asset(share, excluded))
        self.assertEqual(self.rules(folder), {"tags": ["交付", "新 标签"], "kind": "document", "query": "Original"})
        self.assertEqual(self.rules(private), {**before, "tags": ["X", "新 标签", "Y"]})
        self.assertEqual(self.assigned(other), ["STRASSE"])
        self.assertEqual(self.rules(foreign)["tags"], ["Straße"])
        self.assertEqual(timestamps, self.db.fetchall("SELECT id,updated_at FROM assets ORDER BY id"))
        self.assertEqual(self.db.fetchall("PRAGMA foreign_key_check"), [])

    def test_case_only_and_legacy_list_separators(self):
        asset = self.asset("Straße")
        old = self.folder("Old", "蓝,STRASSE，精修")
        array = self.folder("Array", ["交付，STRASSE", "标记", "Straße"])
        self.change("strasse", "rename", "STRASSE")
        self.assertEqual(self.assigned(asset), ["STRASSE"])
        self.assertEqual(self.page(q="strasse")["items"], [{"name": "STRASSE", "assets": 1, "folders": 2}])
        self.change("Straße", "rename", "New")
        self.assertEqual(self.rules(old)["tags"], "蓝,New，精修")
        self.assertEqual(self.rules(array)["tags"], ["交付，New", "标记", "New"])
        self.assertEqual(self.assigned(asset), ["New"])

    def test_no_implicit_merge_or_merge_across_smart_rules(self):
        a = self.asset("One", "Two")
        b = self.asset("One")
        self.folder("Rules", ["Two", "Reserved"])
        self.change("One", "rename", "Reserved", 409)
        self.change("One", "rename", "Two", 409)
        self.change("One", "merge", "Two", 409)
        self.change("Two", "merge", "One", 409)
        self.change("One", "merge", "Missing", 404)
        self.change("One", "merge", "one", 409)
        self.assertEqual(self.assigned(a), ["One", "Two"])
        self.assertEqual(self.assigned(b), ["One"])
        self.assertEqual(self.db.fetchall("SELECT * FROM audit_log WHERE action LIKE 'project.tag.%'"), [])

    def test_ambiguous_old_scalar_rule_cannot_be_broadened(self):
        asset = self.asset("Restricted")
        folder = self.folder("Old rule", "AB")
        # Old scalar readers can treat this as A AND B, newer clients as AB.
        for name in ("A", "B", "AB"):
            self.change("Restricted", "rename", name, 409)
        self.assertEqual(self.rules(folder), {"tags": "AB"})
        self.assertEqual(self.assigned(asset), ["Restricted"])

    def test_merge_deduplicates_and_preserves_target_name(self):
        a = self.asset("A", "Target")
        b = self.asset("A")
        c = self.asset("TARGET")
        other = self.asset("A", project=self.other)
        self.folder("Other", ["Target"], project=self.other)
        self.change("a", "rename", "target", 409)
        self.change("a", "merge", " TARGET ")
        self.assertEqual(self.page()["items"], [{"name": "Target", "assets": 3, "folders": 0}])
        for asset in (a, b, c):
            self.assertEqual(self.assigned(asset), ["Target"])
        self.assertEqual(self.assigned(other), ["A"])
        self.assertEqual(self.ws.asset_tag_options(self.project, a, "", "", 100)["items"],
                         [{"tag_key": "target", "name": "Target"}])

    def test_bad_rule_fails_closed_and_audit_failure_rolls_back_changes(self):
        from app.services.project_tags import manage_project_tag

        asset = self.asset("Old")
        folder = self.folder("Protected", ["Old"])
        self.db.execute("UPDATE project_smart_folders SET filters_json='{' WHERE id=?", (folder,))
        self.change("Old", "rename", "New", 409)
        self.db.execute("UPDATE project_smart_folders SET filters_json=? WHERE id=?", ('{"tags":["Old"]}', folder))
        self.db.execute("""CREATE TRIGGER fail_tag_audit BEFORE INSERT ON audit_log
                         BEGIN SELECT RAISE(ABORT, 'read-only'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            manage_project_tag(self.db, self.project, "Old", "rename", "New", "owner", self.owner)
        self.assertEqual(self.assigned(asset), ["Old"])
        self.assertEqual(self.rules(folder)["tags"], ["Old"])
        self.assertEqual(self.page()["items"], [{"name": "Old", "assets": 1, "folders": 1}])

    def test_two_concurrent_renames_commit_once(self):
        asset = self.asset("Old")
        folder = self.folder("Team", ["Old"])
        start = Barrier(2)

        def rename(target):
            start.wait(timeout=5)
            return self.client.post(self.path + "/manage", json={"name": "Old", "action": "rename", "target": target})

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(rename, ["One", "Two"]))
        self.assertEqual(sorted(r.status_code for r in outcomes), [200, 404])
        self.assertEqual(self.assigned(asset), self.rules(folder)["tags"])
        self.assertEqual(self.page()["total"], 1)
        self.assertEqual(self.db.fetchone("SELECT count(*) n FROM audit_log WHERE action='project.tag.rename'")["n"], 1)
