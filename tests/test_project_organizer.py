"""Invariants for organizing virtual project folders and editing metadata."""
import json
import tempfile
import unittest
from pathlib import Path

from app.database import Database
from app.services.workspaces import WorkspaceService


class ProjectOrganizerTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.db = Database(Path(tmp) / "organizer.db")
        self.db.initialize()
        self.addCleanup(self.db.close)
        self.ws = WorkspaceService(self.db)
        self.project = self.ws.create_project("Production", "Brief", "#123456", None)
        self.pid = self.project["id"]

    def folder(self, name, parent=None):
        return self.ws.create_folder(self.pid, name, parent)["id"]

    def test_rejects_stale_edits_and_empty_names(self):
        expected = {key: self.project[key] for key in ("name", "description", "color", "status")}
        self.ws.update_project(self.pid, "New", "Brief", "#123456", "archived", expected=expected)
        with self.assertRaisesRegex(ValueError, "已变更"):
            self.ws.update_project(self.pid, "Old", "", "#123456", "active", expected=expected)
        self.assertEqual(self.ws.get_project(self.pid)["status"], "archived")
        with self.assertRaisesRegex(ValueError, "项目名称"):
            self.ws.update_project(self.pid, "   ", "", "#123456", "active")
        with self.assertRaisesRegex(ValueError, "文件夹名称"):
            self.folder("   ")
        folder = self.folder("Client")
        self.ws.update_folder(self.pid, folder, "Brand", None, "Client", None)
        with self.assertRaisesRegex(ValueError, "修改"):
            self.ws.update_folder(self.pid, folder, "Overwrite", None, "Client", None)
        with self.assertRaisesRegex(ValueError, "修改"):
            self.ws.delete_folder(self.pid, folder, "Client", None)
        self.assertEqual(self.ws.list_folders(self.pid)[0]["name"], "Brand")

    def test_preserves_eagle_and_smart_folder_references(self):
        smart, imported = self.folder("Smart"), self.folder("Imported")
        self.db.execute(
            "INSERT INTO project_smart_folders(project_id,name,filters_json) VALUES (?,?,?)",
            (self.pid, "Smart", json.dumps({"folder_id": smart})),
        )
        self.db.execute(
            "INSERT INTO project_eagle_imports(project_id,source_key,folder_id) VALUES (?,?,?)",
            (self.pid, "key", imported),
        )
        with self.assertRaisesRegex(ValueError, "智能文件夹"):
            self.ws.delete_folder(self.pid, smart)
        with self.assertRaisesRegex(ValueError, "Eagle"):
            self.ws.delete_folder(self.pid, imported)
        self.assertEqual(len(self.ws.list_folders(self.pid)), 2)

    def test_recursive_delivery_scope_protected_even_when_paused(self):
        root, other = self.folder("Root"), self.folder("Other")
        branch, sibling = self.folder("Branch", root), self.folder("Sibling", root)
        item = self.folder("Item", branch)
        link, _ = self.ws.create_share(
            self.pid, None, "Review", "", None, False, True, False, "", "", None,
            {"scope": "folders", "folder_ids": [root, other]},
        )
        self.ws.set_share_enabled(link["id"], False)
        with self.assertRaisesRegex(ValueError, "客户链接"):
            self.ws.delete_folder(self.pid, other)
        with self.assertRaisesRegex(ValueError, "分享范围"):
            self.ws.update_folder(self.pid, item, "Item", None, "Item", branch)
        moved = self.ws.update_folder(self.pid, item, "Final", sibling, "Item", branch)
        self.assertEqual((moved["id"], moved["parent_id"]), (item, sibling))
        self.ws.set_share_enabled(link["id"], True)
        self.assertEqual(self.ws.share_options(link["id"])["folder_ids"], [root, other])

    def test_empty_only_no_cascade_or_asset_detach(self):
        root = self.folder("Root")
        child = self.folder("Child", root)
        asset = self.db.execute(
            "INSERT INTO assets(project_id,folder_id,title,created_at,updated_at) VALUES (?,?,?,'','')",
            (self.pid, child, "Item"),
        )
        for fid in (root, child):
            with self.assertRaisesRegex(ValueError, "空文件夹"):
                self.ws.delete_folder(self.pid, fid)
        self.assertEqual(self.db.fetchone("SELECT folder_id FROM assets WHERE id=?", (asset,))["folder_id"], child)
        self.assertEqual(len(self.ws.list_folders(self.pid)), 2)
        self.ws.delete_folder(self.pid, self.folder("Empty"))
        self.assertEqual(len(self.ws.list_folders(self.pid)), 2)
