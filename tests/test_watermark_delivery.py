import asyncio
import io
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from app.config import settings
from app.database import Database, utc_now
from app.services.share_watermarks import prepare_share_watermark
from app.services.tasks import TaskManager
from app.services.watermark_delivery import plan_batch
from app.services.workspaces import WorkspaceService


class WatermarkDeliveryTests(unittest.TestCase):
    def setUp(self):
        from app import main

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.settings = replace(settings, data_dir=self.root, cache_dir=self.root / "cache",
                                upload_root=self.root / "uploads", notification_webhook_url="")
        self.db = Database(self.root / "project.db")
        self.db.initialize()
        self.projects = WorkspaceService(self.db)
        self.owner = self.db.create_user("owner", "Owner", "fixture", "owner", [])["id"]
        self.actor = {"user_id": self.owner, "role": "owner"}
        self.project = self.projects.create_project("Delivery", "", "#123456", self.owner)["id"]
        self.library = self.db.create_library("library", str(self.root))["id"]
        self.tasks = TaskManager(self.db, self.settings, None, None)
        self.loop = asyncio.new_event_loop()
        self.addCleanup(self.loop.close)
        isolated = SimpleNamespace(database=self.db, workspaces=self.projects, tasks=self.tasks, workspace_tickets={})
        self.enterContext(patch.object(main, "state", isolated))
        self.enterContext(patch.object(main, "settings", self.settings))
        self.enterContext(patch.dict(main.app.dependency_overrides, {main.require_auth: lambda: self.actor}))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def file(self, name, kind="image"):
        path = self.root / name
        if kind == "image":
            Image.new("RGB", (160, 80), "white").save(path)
        else:
            path.write_text("source")
        file_id = self.db.execute(
            """INSERT INTO files(library_id,path,relative_path,name,extension,kind,size,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (self.library, str(path), name, name, path.suffix, kind, path.stat().st_size, utc_now(), utc_now()),
        )
        return self.db.get_file(file_id)

    def share(self, **options):
        path = f"/api/projects/{self.project}/shares" + ("/folders" if "folder_ids" in options else "")
        response = self.client.post(path, json={
            "name": "Preview", "file_watermark": True, "watermark_text": "REVIEW", "can_download": True, **options,
        })
        self.assertEqual(response.status_code, 201, response.text)
        link = response.json()
        self.status_path = f"/api/shares/{link['id']}/watermarks"
        self.guest_path = f"/api/public/shares/{link['token']}"
        return link

    def progress(self):
        response = self.client.get(self.status_path)
        self.assertEqual(response.status_code, 200, response.text)
        report = response.json()
        self.assertEqual(report["total"], sum(report[k] for k in ("ready", "failed", "unavailable", "pending")))
        return report

    def drain(self):
        async def process():
            worker = asyncio.create_task(self.tasks._worker(0, self.tasks.queue))
            try:
                await asyncio.wait_for(self.tasks.queue.join(), timeout=30)
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
        self.loop.run_until_complete(process())

    def test_automatic_render_before_first_guest_and_only_failed_copies_retried(self):
        a = self.projects.create_asset(self.project, self.file("good.png"), None, "Good", self.owner)
        b = self.projects.create_asset(self.project, self.file("retry.png"), None, "Retry", self.owner)
        self.projects.create_asset(self.project, self.file("notes.txt", "document"), None, "Notes", self.owner)
        link = self.share()
        self.assertEqual(self.projects.list_shares(self.project)[0]["file_watermark"], 1)
        again = self.client.post(self.status_path)
        self.assertEqual(again.status_code, 202)
        self.assertEqual(again.json(), {"task_id": link["watermark_task_id"], "existing": True})
        self.assertTrue(self.progress()["active"])
        self.assertEqual(self.progress()["pending"], 2)
        from app.services import share_watermarks
        render = share_watermarks._render_watermark

        def fail_one(copy, cancelled, settings):
            if copy.source.name == "retry.png":
                raise OSError("private renderer error /internal")
            render(copy, cancelled, settings)

        with patch.object(share_watermarks, "_render_watermark", side_effect=fail_one):
            self.drain()
        self.assertIsNone(self.projects.share(link["id"])["last_access_at"])
        report = self.progress()
        self.assertFalse(report["active"])
        self.assertEqual([report[k] for k in ("ready", "failed", "unavailable")], [1, 1, 1])
        self.assertNotIn("/internal", str(report))
        self.assertEqual({item["title"] for item in report["failures"]}, {"Notes", "Retry"})
        guest = self.client.post(self.guest_path, json={"asset_id": b["id"]}).json()["assets"][0]["versions"][0]
        self.assertEqual((guest["watermark_status"], guest["media_url"], guest["download_url"]), ("error", "", ""))
        self.assertEqual(self.client.post(self.status_path).status_code, 202)
        with patch.object(share_watermarks, "_render_watermark", wraps=render) as rendered:
            self.drain()
            self.assertEqual(rendered.call_count, 1)
            self.assertEqual(rendered.call_args.args[0].source.name, "retry.png")
        self.assertEqual(self.progress()["ready"], 2)
        guest = self.client.post(self.guest_path, json={"asset_id": a["id"]}).json()["assets"][0]["versions"][0]
        self.assertEqual(guest["watermark_status"], "ready")
        with Image.open(io.BytesIO(self.client.get(guest["download_url"]).content)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertLess(image.convert("L").getextrema()[0], 150)
        self.assertEqual(self.client.put(f"/api/shares/{link['id']}/enabled?enabled=false").status_code, 200)
        self.assertEqual(self.client.get(guest["download_url"]).status_code, 403)

    def test_pinned_scope_and_manager_access_checked_again_when_worker_starts(self):
        asset = self.projects.create_asset(self.project, self.file("v1.png"), None, "Clip", self.owner)
        old = asset["cover_version_id"]
        self.projects.add_version(asset["id"], self.file("v2.png"), "Second", "", self.owner)
        link = self.share(asset_id=asset["id"], version_id=old)
        self.drain()
        self.assertEqual(self.progress()["ready"], 1)
        self.assertEqual([t["payload"]["version_id"] for t in self.db.list_tasks() if t["type"] == "share_watermark"], [old])
        member = self.db.create_user("member", "Member", "fixture", "member", [])["id"]
        self.projects.set_member(self.project, member, "editor")
        self.actor.update(user_id=member, role="member")
        for method in ("get", "post"):
            self.assertEqual(self.client.request(method, self.status_path).status_code, 403)
        self.actor.update(user_id=self.owner, role="owner")
        self.db.execute("UPDATE share_links SET expires_at='2000-01-01T00:00:00Z' WHERE id=?", (link["id"],))
        for method in ("get", "post"):
            self.assertEqual(self.client.request(method, self.status_path).status_code, 409)
        self.share(file_watermark=False)
        self.assertEqual(self.client.post(self.status_path).status_code, 409)

    def test_live_folder_membership_and_revocation_before_execution(self):
        parent = self.projects.create_folder(self.project, "Folder", None)["id"]
        child = self.projects.create_folder(self.project, "Nested", parent)["id"]
        asset = self.projects.create_asset(self.project, self.file("public.png"), child, "Public", self.owner)
        private = self.projects.create_asset(self.project, self.file("private.png"), None, "Private", self.owner)
        link = self.share(folder_ids=[parent, child])
        jobs, _ = plan_batch(self.db, self.settings, {"share_id": link["id"]})
        self.assertEqual([job["version_id"] for job in jobs], [asset["cover_version_id"]])
        self.projects.update_asset(asset["id"], {"folder_id": None}, partial=True)
        self.projects.update_asset(private["id"], {"folder_id": parent}, partial=True)
        prepare_share_watermark(self.db, self.settings, **jobs[0])
        self.assertEqual(list(self.settings.cache_dir.rglob("*.jpg")), [])
        self.assertEqual(self.progress()["total"], 1)
        jobs, _ = plan_batch(self.db, self.settings, {"share_id": link["id"]})
        self.assertEqual(jobs[0]["version_id"], private["cover_version_id"])
        self.projects.set_share_enabled(link["id"], False)
        self.drain()
        prepare_share_watermark(self.db, self.settings, **jobs[0])
        self.assertEqual(list(self.settings.cache_dir.rglob("*.jpg")), [])
        self.assertEqual(self.client.get(self.status_path).status_code, 409)
        self.assertEqual(self.client.post(self.status_path).status_code, 409)

    def test_version_batches_cover_history_and_following_pages_once(self):
        source = self.file("source.png")
        asset = self.projects.create_asset(self.project, source, None, "A", self.owner)
        for i in range(25):
            self.projects.add_version(asset["id"], source, f"Review {i}", "", self.owner)
            self.projects.create_asset(self.project, source, None, f"B {i}", self.owner)
        self.share(can_view_versions=True)
        self.assertEqual(self.progress()["total"], 51)
        self.drain()
        self.assertEqual(self.progress()["ready"], 51)
        ids = [t["payload"]["version_id"] for t in self.db.list_tasks() if t["type"] == "share_watermark"]
        self.assertEqual((len(ids), len(set(ids))), (51, 51))
