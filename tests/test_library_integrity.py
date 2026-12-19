"""First-run source selection, discovery status, and legacy overlapping libraries."""
import asyncio
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.database import Database
from app.services.scanner import indexed_source_path, scan_library
from app.services.tasks import TaskManager
from app.services.watcher import LibraryWatcher


class LibraryIntegrityTests(unittest.TestCase):
    def setUp(self):
        from app import main

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = base / "library"
        self.child = self.root / "拍摄"
        self.child.mkdir(parents=True)
        self.settings = replace(
            main.settings, scan_root=self.root, scan_roots=(self.root,),
            upload_root=base / "Incoming", recycle_root=base / "Removed",
            database_path=base / "index.db", data_dir=base, cache_dir=base / "cache",
        )
        self.db = Database(self.settings.database_path)
        self.db.initialize()
        self.addCleanup(self.db.close)
        admin = self.db.create_user("admin", "Admin", "fixture", "admin", [])["id"]
        self.actor = {"user_id": admin, "role": "admin", "username": "admin"}
        self.tasks = TaskManager(self.db, self.settings, Mock(), Mock())
        self.state = SimpleNamespace(
            database=self.db, tasks=self.tasks, workspaces=self.tasks.workspaces, watcher=Mock(),
        )
        self.enterContext(patch.object(main, "state", self.state))
        self.enterContext(patch.object(main, "settings", self.settings))
        self.enterContext(patch.dict(main.app.dependency_overrides, {main.require_auth: lambda: self.actor}))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def create(self, path, status=201, name="拍摄"):
        response = self.client.post("/api/libraries", json={"name": name, "path": str(path)})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def browse(self, path="", status=200):
        response = self.client.get("/api/libraries/folders", params={"path": str(path)})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def libraries(self):
        response = self.client.get("/api/libraries")
        self.assertEqual(response.status_code, 200, response.text)
        return {row["id"]: row for row in response.json()}

    def scan(self, library):
        return scan_library(self.db, library, lambda *_: None, lambda: False)

    def test_primary_label_secondary_mount_and_legacy_name(self):
        from app import main

        other = self.root.parent / "品牌素材"
        other.mkdir()
        settings = replace(self.settings, scan_roots=(self.root, other))
        with patch.object(main, "settings", settings), patch.dict(os.environ, NAS_AI_LIBRARY_LABEL="  家庭照片  "):
            first, second = self.browse()["folders"]
            self.assertEqual(first, {
                "name": "资料文件夹 1", "friendly_name": "家庭照片", "path": str(self.root), "readable": True,
            })
            self.assertEqual((second["name"], second["friendly_name"]), ("资料文件夹 2", other.name))
        with patch.dict(os.environ, NAS_AI_LIBRARY_LABEL="/private/full/path"):
            root, = self.browse()["folders"]
            self.assertEqual(root["friendly_name"], "资料文件夹")
        self.assertEqual(self.browse(self.child)["folders"], [])
        self.root.rename(self.root.parent / "offline")
        self.assertEqual(self.browse()["folders"], [])
        self.create(self.root, 400)

    def test_unreadable_folder_is_disabled_and_rejected(self):
        with patch("app.main.os.access", side_effect=lambda path, mode: Path(path) != self.child):
            child, = self.browse(self.root)["folders"]
            self.assertFalse(child["readable"])
            self.browse(self.child, 403)
            self.create(self.child, 403)
        with patch("app.main.os.access", return_value=False):
            self.assertFalse(self.browse()["folders"][0]["readable"])
            self.browse(self.root, 403)
            self.create(self.root, 403)
        with patch("app.main.os.access", side_effect=[True, False]):
            self.create(self.child, 403)
        self.assertEqual(self.db.list_libraries(), [])

    def test_links_loops_and_parent_component_cannot_be_selected(self):
        outside = self.root.parent / "private"
        outside.mkdir()
        for name, target in (("outside", outside), ("alias", self.child), ("loop", self.root / "loop")):
            link = self.root / name
            link.symlink_to(target, target_is_directory=True)
            self.browse(link, 400)
            self.create(link, 400)
        self.assertEqual([item["name"] for item in self.browse(self.root)["folders"]], [self.child.name])
        self.create(self.child / "..", 400)
        self.create(self.child, 400, name="  ")
        self.assertEqual(self.db.list_libraries(), [])

    def test_path_replaced_while_registering_is_rejected(self):
        def replace_after_check(path, mode):
            path.rename(self.root / "moved")
            path.symlink_to(self.root.parent, target_is_directory=True)
            return True

        with patch("app.main.os.access", side_effect=replace_after_check):
            self.create(self.child, 409)
        self.assertEqual(self.db.list_libraries(), [])
        self.state.watcher.refresh.assert_not_called()

    def test_reject_both_directions_and_reuse_for_project(self):
        inner = self.child / "分镜"
        inner.mkdir()
        selected = self.create(self.child)
        self.create(self.child, 409)
        self.create(inner, 409)
        self.create(self.root, 409)
        sibling = self.root / (self.child.name + "备份")
        sibling.mkdir()
        self.create(sibling)
        response = self.client.post("/api/projects", json={"name": "品牌", "directory": str(inner)})
        self.assertEqual(response.status_code, 201, response.text)
        binding = self.state.workspaces.nas_settings(response.json()["id"])
        self.assertEqual((binding["library_id"], binding["directory"]), (selected["id"], str(inner)))
        self.assertEqual(len(self.db.list_libraries()), 2)

    def test_concurrent_parent_child_registration_accepts_exactly_one(self):
        def register(path):
            try:
                self.db.create_library(path.name, str(path), require_disjoint=True)
            except ValueError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sum(executor.map(register, [self.child, self.root])), 1)
        self.assertEqual(len(self.db.list_libraries()), 1)

    def test_system_markers_and_scan_details_are_response_only(self):
        selected = self.create(self.child)["id"]
        for path in (self.settings.upload_root, self.settings.recycle_root):
            self.db.create_library("系统", str(path))
        rows = self.libraries()
        self.assertEqual([row["id"] for row in rows.values() if not row["is_system"]], [selected])
        self.assertTrue(all(row["last_discovery"] is None for row in rows.values()))
        self.assertFalse(any("is_system" in row or "last_discovery" in row for row in self.db.list_libraries()))

    def test_discovery_deduplicates_per_source_until_terminal_state(self):
        a = self.create(self.child)["id"]
        sibling = self.root / "其他"
        sibling.mkdir()
        b = self.create(sibling)["id"]
        url = f"/api/libraries/{a}/discover"
        watcher = self.db.create_task("scan_only", {"library_id": a, "source": "watcher"})
        self.assertEqual(self.client.post(url).json(), {"task_id": watcher, "deduplicated": True})
        self.db.start_task(watcher)
        self.assertEqual(self.client.post(url).json()["task_id"], watcher)
        second = self.client.post(f"/api/libraries/{b}/discover").json()
        self.assertFalse(second["deduplicated"])
        self.assertNotEqual(second["task_id"], watcher)
        self.db.finish_task(watcher)
        retry = self.client.post(url).json()
        self.assertNotEqual(retry["task_id"], watcher)
        self.assertFalse(retry["deduplicated"])
        self.assertEqual(self.client.post(url).json(), {**retry, "deduplicated": True})
        self.assertEqual(self.tasks.light_queue.qsize(), 2)
        self.assertEqual(self.libraries()[a]["last_discovery"]["task_id"], retry["task_id"])

    def test_eight_concurrent_scans_and_watcher_share_one_task(self):
        library_id = self.create(self.child)["id"]
        watcher = LibraryWatcher(self.db, self.settings, self.tasks)
        barrier = Barrier(8)

        def submit(index):
            barrier.wait(timeout=10)
            if not index:
                return asyncio.run(watcher._submit_scan(library_id, "watch"))
            return asyncio.run(self.tasks.submit_unique("scan_only", {"library_id": library_id}))

        with ThreadPoolExecutor(max_workers=8) as executor:
            submitted = list(executor.map(submit, range(8)))
        task, = self.db.active_tasks("scan_only")
        self.assertEqual({item[0] for item in submitted if item}, {task["id"]})
        self.assertEqual(self.tasks.light_queue.qsize(), 1)
        self.db.start_task(task["id"])
        self.db.cancel_task(task["id"])
        retry = self.client.post(f"/api/libraries/{library_id}/discover").json()
        self.assertNotEqual(retry["task_id"], task["id"])

    def test_latest_discovery_is_scoped_and_does_not_export_private_paths(self):
        a = self.create(self.child)["id"]
        b = self.db.create_library("系统", str(self.settings.upload_root))["id"]
        self.db.create_task("scan_only", {"library_id": a})
        task_id = self.db.create_task("scan_library", {"library_id": a})
        self.db.update_task(task_id, 0.2, "正在读取 /private/secret/目录")
        self.db.fail_task(task_id, "无法读取 /volume1/private/client")
        self.db.create_task("index_pending", {"library_id": a})
        self.db.create_task("scan_library", {"library_id": b})
        self.db.execute("INSERT INTO tasks(type,payload_json,created_at) VALUES ('scan_only','{','2026')")
        self.db.initialize()
        with patch.object(self.db, "fetchall", wraps=self.db.fetchall) as read:
            self.db.list_libraries(include_discovery=True)
        plan = self.db.fetchall("EXPLAIN QUERY PLAN " + read.call_args.args[0])
        self.assertTrue(any("idx_tasks_library_discovery" in row["detail"] for row in plan))
        last = self.libraries()[a]["last_discovery"]
        self.assertEqual((last["task_id"], last["status"], last["progress"]), (task_id, "failed", 0.2))
        self.assertTrue(last["error"])
        self.assertNotIn("private", str(last))
        self.actor.update(role="member", library_ids=[a])
        rows = self.libraries()
        self.assertEqual(list(rows), [a])
        self.assertNotIn("last_discovery", rows[a])
        self.browse(status=403)
        self.assertEqual(self.client.post(f"/api/libraries/{a}/discover").status_code, 403)

    def test_legacy_overlap_preserves_existing_owner_and_uses_closest_root_for_new_files(self):
        old = self.child / "old.txt"
        old.write_text("first")
        parent = self.db.create_library("父", str(self.root))
        self.scan(parent)
        record = self.db.fetchone("SELECT * FROM files WHERE path=?", (str(old),))
        self.db.execute("UPDATE files SET manual_caption='保留注释' WHERE id=?", (record["id"],))
        child = self.db.create_library("子", str(self.child))
        self.assertEqual(self.scan(child)["scanned"], 0)
        old.write_text("second version")
        self.assertEqual(self.scan(child)["scanned"], 0)
        self.assertEqual(self.db.get_file(record["id"])["scan_token"], record["scan_token"])
        new = self.child / "new.txt"
        new.write_text("new media")
        self.assertEqual(self.scan(parent)["scanned"], 1)
        self.assertEqual(self.scan(child)["scanned"], 1)
        self.assertEqual(self.scan(parent)["scanned"], 1)
        files = self.db.fetchall("SELECT * FROM files ORDER BY id")
        self.assertEqual([(row["library_id"], row["relative_path"]) for row in files], [
            (parent["id"], str(old.relative_to(self.root))), (child["id"], new.name),
        ])
        self.assertEqual((files[0]["id"], files[0]["manual_caption"]), (record["id"], "保留注释"))
        self.assertEqual(files[0]["size"], old.stat().st_size)
        self.assertTrue(all(row["status"] != "missing" for row in files))
        self.assertEqual([row["file_count"] for row in self.db.list_libraries()], [1, 1])

    def test_replaced_parent_of_registered_source_cannot_redirect_scan(self):
        library = self.create(self.child)
        self.root.rename(self.root.parent / "original")
        outside = self.root.parent / "private"
        (outside / self.child.name).mkdir(parents=True)
        (outside / self.child.name / "hidden.txt").write_text("unrelated")
        self.root.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError):
            self.scan(library)
        self.browse(self.child, 400)
        self.assertEqual(self.browse()["folders"], [])
        self.assertEqual(self.db.fetchall("SELECT * FROM files"), [])
        self.assertEqual(LibraryWatcher(self.db, self.settings, self.tasks)._signatures(), {})

    def test_replaced_source_file_cannot_redirect_to_a_sibling_library(self):
        library = self.create(self.child)
        source = self.child / "素材.txt"
        source.write_text("media")
        self.scan(library)
        row = self.db.fetchone("SELECT * FROM files WHERE path=?", (str(source),))
        self.assertEqual(indexed_source_path(self.settings, row), source)
        destination = self.root / "其他"
        destination.mkdir()
        self.create(destination)
        moved = destination / source.name
        source.rename(moved)
        source.symlink_to(moved)
        with self.assertRaises(ValueError):
            indexed_source_path(self.settings, row)

    def test_unreadable_subtree_retains_existing_files_and_reports_incomplete_until_retry(self):
        library = self.create(self.root)
        (self.child / "media.txt").write_text("important")
        self.scan(library)
        task_id = self.db.create_task("scan_only", {"library_id": library["id"]})
        self.db.start_task(task_id)
        original = os.scandir

        def deny_child(path):
            if path == self.child:
                raise PermissionError("暂时无法访问")
            return original(path)

        with patch("app.services.scanner.os.scandir", side_effect=deny_child):
            message = asyncio.run(self.tasks._scan_only(task_id, library["id"]))
        self.db.finish_task(task_id, message)
        row = self.libraries()[library["id"]]
        self.assertEqual(row["file_count"], 1)
        self.assertTrue(row["last_discovery"]["incomplete"])
        self.assertIn("跳过 1", row["last_discovery"]["message"])
        self.db.reset_task(task_id)
        self.assertFalse(self.libraries()[library["id"]]["last_discovery"]["incomplete"])
        with patch("app.services.scanner.os.scandir", side_effect=PermissionError()):
            with self.assertRaises(PermissionError):
                self.scan(library)
        self.assertEqual(self.libraries()[library["id"]]["file_count"], 1)
        self.assertEqual(self.scan(library)["unchanged"], 1)
