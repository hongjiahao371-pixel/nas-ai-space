"""Keep delivery folder labels in sync with the project picker, including legacy data."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.database import Database
from app.services.share_settings import share_settings
from app.services.workspaces import WorkspaceService, share_folder_path, share_folder_paths


class ShareFolderPathsTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.db = Database(Path(temp) / "labels.db")
        self.db.initialize()
        self.addCleanup(self.db.close)
        self.ws = WorkspaceService(self.db)
        self.pid = self.ws.create_project("Delivery", "", "#123456", None)["id"]

    def folder(self, name, parent=None):
        return self.ws.create_folder(self.pid, name, parent)["id"]

    def link(self, *ids):
        options = ({"scope": "folder", "folder_id": ids[0]} if len(ids) == 1
                   else {"scope": "folders", "folder_ids": list(ids)})
        row, _ = self.ws.create_share(self.pid, None, "Review", "", None, False, True, False, "", "", None, options)
        return row["id"]

    def label(self, share_id):
        return share_settings(self.ws, self.pid, share_id)["scope_label"]

    def listed(self):
        return {share["id"]: share["folder_name"] for share in self.ws.list_shares(self.pid)}

    def test_same_path_gets_ids_in_list_and_details_even_if_only_one_has_a_link(self):
        nested = self.folder("B", self.folder("A"))
        first = self.link(nested)
        self.assertEqual(self.listed()[first], "A / B")
        flat = self.folder("A / B")
        self.assertEqual(self.listed()[first], f"A / B · #{nested}")
        self.assertEqual(self.label(first), f"文件夹及子目录 · A / B · #{nested}")
        second = self.link(flat)
        multiple = self.link(flat, nested, flat)
        with patch("app.services.workspaces.share_folder_paths", wraps=share_folder_paths) as build:
            self.assertEqual(self.listed(), {first: f"A / B · #{nested}", second: f"A / B · #{flat}", multiple: None})
            build.assert_called_once()
        self.assertEqual(self.label(second), f"文件夹及子目录 · A / B · #{flat}")
        self.assertEqual(self.label(multiple), f"文件夹及子目录 · A / B · #{flat}、A / B · #{nested}")
        with self.assertRaisesRegex(ValueError, "客户链接"):
            self.ws.delete_folder(self.pid, flat)
        # Simulate a link made before folder deletion was guarded.
        self.db.execute("DELETE FROM project_folders WHERE id=?", (flat,))
        self.assertEqual(self.listed(), {first: "A / B", second: None, multiple: None})
        self.assertEqual(self.label(multiple), "文件夹及子目录 · 文件夹已移除或不可用、A / B")

    def test_children_are_compared_on_unsuffixed_paths_within_one_project(self):
        nested = self.folder("B", self.folder("A"))
        flat = self.folder("A / B")
        unique = self.link(self.folder("独立", nested))
        child = self.folder("成片", nested)
        other = self.folder("成片", flat)
        link = self.link(child, other)
        another = self.ws.create_project("Other", "", "#123456", None)["id"]
        self.ws.create_folder(another, "A / B / 独立", None)
        self.assertEqual(self.listed()[unique], "A / B / 独立")
        self.assertEqual(self.label(link), f"文件夹及子目录 · A / B / 成片 · #{child}、A / B / 成片 · #{other}")

    def test_invalid_ancestry_is_not_displayed_and_deep_paths_are_iterative(self):
        folders = {
            1: {"name": "A", "parent_id": 2}, 2: {"name": "B", "parent_id": 1},
            3: {"name": "child", "parent_id": 1}, 4: {"name": "detached", "parent_id": 99},
            5: {"name": "A", "parent_id": None},
        }
        self.assertEqual(share_folder_paths(folders), {5: "A"})
        self.assertIsNone(share_folder_path(folders, 3))
        self.assertIsNone(share_folder_path(folders, 99))
        deep = {i: {"name": "X", "parent_id": i - 1 or None} for i in range(1, 1201)}
        self.assertEqual(share_folder_path(deep, 1200), " / ".join(["X"] * 1200))

    def test_cycle_and_foreign_parent_return_unavailable_in_both_views(self):
        a = self.folder("A")
        b = self.folder("B", a)
        link = self.link(b)
        other_pid = self.ws.create_project("Other", "", "#123456", None)["id"]
        foreign = self.ws.create_folder(other_pid, "Private", None)["id"]
        for parent in (b, foreign):
            self.db.execute("UPDATE project_folders SET parent_id=? WHERE id=?", (parent, a))
            self.assertIsNone(self.listed()[link])
            self.assertEqual(self.label(link), "文件夹及子目录 · 文件夹已移除或不可用")
