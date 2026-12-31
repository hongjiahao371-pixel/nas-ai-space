"""UPK automatic index policies must be explicit, scoped, and observable."""
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from app.config import settings
from app.database import Database, utc_now
from app.services.tasks import TaskManager


class InternalIndexTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config = replace(settings, database_path=root / "test.db", data_dir=root,
                         cache_dir=root / "cache", upload_root=root / "uploads",
                         recycle_root=root / "recycle", auto_index_enabled=False,
                         internal_index_controller=True, multimodal_enabled=False)
        self.db = Database(config.database_path)
        self.addCleanup(self.db.close)
        self.db.initialize()
        self.first, self.second = [self.db.create_library(name, str(root / name))["id"]
                                   for name in ("selected", "other")]
        self.manager = TaskManager(self.db, config, Mock(), Mock())
        self.manager._background_resource_state = Mock(return_value={"mode": "ready"})
        self.addAsyncCleanup(self.manager.stop)
        self.policy = dict(enabled=True, start_hour=0, end_hour=0, batch_size=1,
                           library_id=self.first, kind="image", order="newest")

    def file(self, library, kind="image", status="pending", caption=""):
        now = utc_now()
        name = f"{library}-{kind}-{status}"
        with self.db.transaction() as db:
            return db.execute(
                """INSERT INTO files(library_id,path,relative_path,name,kind,status,ai_caption,
                   created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (library, name, name, name, kind, status, caption, now, now)
            ).lastrowid

    async def wait_state(self, state):
        async def wait():
            while self.manager.scheduler_status()["state"] != state:
                await asyncio.sleep(.01)
        await asyncio.wait_for(wait(), timeout=4)

    async def test_manual_heartbeat_live_policy_changes_and_scheduler_failure(self):
        self.file(self.first)
        m = self.manager
        m.scheduler = asyncio.create_task(m._auto_index_loop())
        await self.wait_state("disabled")
        status = m.internal_controller_status()
        self.assertEqual((status["source"], status["state"], status["stale"]),
                         ("internal", "manual", False))
        self.assertEqual(status["reported_at"], m.scheduler_status()["checked_at"])
        self.assertEqual(self.db.active_task_count(), 0)
        # Policies are saved by sync endpoints running in another thread.
        await asyncio.to_thread(m.set_index_policy, self.policy)
        await self.wait_state("submitted")
        batch = self.db.active_index_task()
        self.assertEqual(batch["type"], "index_pending")
        self.assertEqual(batch["payload"], {"source": "schedule", "kind": "image", "limit": 1,
                                           "library_id": self.first, "order": "newest"})
        await asyncio.to_thread(m.set_index_policy, dict(self.policy, enabled=False))
        await self.wait_state("disabled")
        self.assertEqual(self.db.get_task(batch["id"])["status"], "cancelled")
        m.scheduler_state["checked_at"] = (datetime.now(timezone.utc) - timedelta(seconds=181)).isoformat()
        self.assertTrue(m.internal_controller_status()["stale"])
        m.scheduler_state.update(checked_at=utc_now(), state="error")
        self.assertEqual(m.internal_controller_status()["state"], "error")
        m.scheduler.cancel()
        await asyncio.gather(m.scheduler, return_exceptions=True)
        self.assertTrue(m.internal_controller_status()["stale"])

    async def test_cross_midnight_respects_manual_work_and_does_not_duplicate(self):
        self.file(self.first)
        m = self.manager
        m.set_index_policy(dict(self.policy, start_hour=23, end_hour=6))
        for hour, expected in ((22, "scheduled"), (23, "submitted"), (1, "busy")):
            result = await m._auto_index_once(datetime(2026, 1, 1, hour))
            self.assertEqual(result["state"], expected)
        scheduled = self.db.active_index_task()["id"]
        self.db.start_task(scheduled)
        manual = self.db.create_task("index_pending", {"library_id": self.second})
        result = await m._auto_index_once(datetime(2026, 1, 1, 6))
        self.assertEqual(result["state"], "scheduled")
        self.assertTrue(self.db.is_task_cancelled(scheduled))
        self.assertFalse(self.db.is_task_cancelled(manual))
        self.assertEqual(len(self.db.list_tasks()), 2)

    async def test_recovered_automatic_batch_rechecks_saved_policy(self):
        m = self.manager
        m.set_index_policy(dict(self.policy, library_id=self.second))
        task = await m.submit("repair_index", {"library_id": self.first, "source": "schedule",
                                                "kind": "image", "limit": 1})
        m.workers = [asyncio.create_task(m._worker(0, m.queue))]
        await asyncio.wait_for(m.queue.join(), timeout=4)
        self.assertEqual(self.db.get_task(task)["status"], "cancelled")

    async def test_empty_scope_does_not_repeat_jobs_or_include_disabled_sources(self):
        self.file(self.first, kind="document")
        self.file(self.second)
        self.file(self.second, status="error")
        self.file(self.second, status="ready", caption="old")
        m = self.manager
        m.set_index_policy(self.policy)
        self.assertEqual((await m._auto_index_once())["state"], "idle")
        self.db.execute("UPDATE libraries SET enabled=0 WHERE id=?", (self.second,))
        m.set_index_policy(dict(self.policy, library_id=None))
        self.assertEqual((await m._auto_index_once())["state"], "idle")
        self.assertEqual(self.db.list_tasks(), [])
        self.assertEqual(self.db.pending_file_ids(kind="image", enabled_only=True), [])
        self.assertEqual(self.db.caption_upgrade_file_ids(enabled_only=True), [])
        self.assertEqual(self.db.repair_file_ids(enabled_only=True), [])

    async def test_scheduled_repairs_and_caption_upgrades_obey_scope_and_backoff(self):
        for source in (self.second, self.first):
            self.file(source, kind="document", status="error")
            repair = self.file(source, status="error")
            upgrade = self.file(source, status="ready", caption="old")
        m = self.manager
        m.set_index_policy(self.policy)
        for expected, select, fid in (("repair_index", self.db.repair_file_ids, repair),
                                      ("upgrade_captions", self.db.caption_upgrade_file_ids, upgrade)):
            result = await m._auto_index_once()
            self.assertEqual(result["state"], "submitted")
            task = self.db.get_task(result["last_task_id"])
            self.assertEqual(task["type"], expected)
            payload = task["payload"]
            self.assertEqual(select(payload["limit"], library_id=payload["library_id"],
                                    kind=payload["kind"], enabled_only=True), [fid])
            self.db.finish_task(task["id"])
            self.db.execute("UPDATE files SET terminal_error=1 WHERE id=?", (repair,))
        self.db.record_caption_upgrade_failure(upgrade, "retry later")
        self.assertEqual((await m._auto_index_once())["state"], "idle")
        self.assertEqual(len(self.db.list_tasks()), 2)

    async def test_low_resources_or_ongoing_backup_defer_selected_batch(self):
        self.file(self.first)
        m = self.manager
        m.set_index_policy(self.policy)
        with patch.object(m, "_background_resource_state", return_value={"mode": "blocked", "reason": "low"}):
            self.assertEqual((await m._auto_index_once())["state"], "waiting_resources")
        async with m.quiesce():
            self.assertEqual((await m._auto_index_once())["state"], "busy")
        self.assertEqual(self.db.list_tasks(), [])
