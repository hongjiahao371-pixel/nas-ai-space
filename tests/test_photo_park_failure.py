"""A failed photo checkpoint must not take the only indexing worker down."""
import asyncio
import os
import sqlite3
import unittest
from unittest.mock import Mock, patch

from app.database import Database
from app.services import arm_photos
from app.services.local_ai import ModelMemoryPressure
from tests import test_index_batches as batches


class PhotoParkFailureTests(unittest.IsolatedAsyncioTestCase):
    caption = batches.ImageBatchTests.caption
    embedding = batches.ImageBatchTests.embedding

    def setUp(self):
        batches.ImageBatchTests.setUp(self)
        self.enterContext(patch.dict(os.environ, NAS_AI_ARM_PROFILE="ugos-rk3588"))
        self.enterContext(patch("app.services.tasks.memory_runtime", return_value=self.ram))
        self.enterContext(patch("app.services.tasks.detect_hardware"))
        self.enterContext(patch("app.services.extractors.rknn.classify", return_value=None))
        self.ai.caption_image.side_effect = ModelMemoryPressure(2304)
        self.manager.external_notifications.enqueue = Mock()
        self.addAsyncCleanup(self.manager.stop)

    async def run_queue(self):
        manager = self.manager
        await manager._enqueue("index_files", 0, self.task)
        next_id = await manager.submit("index_files", {"file_ids": []})
        worker = asyncio.create_task(manager._worker(0, manager.queue))
        manager.workers.append(worker)
        await asyncio.wait_for(manager.queue.join(), timeout=5)
        self.assertFalse(worker.done())
        self.assertEqual(manager.running_workers, 0)
        self.assertEqual(self.database.get_task(next_id)["status"], "completed")
        self.assertEqual(self.ai.caption_image.call_count, 1)
        self.vectors.stage_file.assert_not_called()
        self.assertEqual(self.database.pending_summary()["total"], len(self.ids))
        db = Database(self.config.database_path)
        return db.get_task(self.task), db.fetchone("SELECT * FROM photo_resume WHERE task_id=?", (self.task,))

    async def test_one_busy_write_retries_only_the_checkpoint(self):
        park = arm_photos.park
        attempts = []

        def busy_once(*args):
            attempts.append(args[1])
            if len(attempts) == 1:
                raise sqlite3.OperationalError("database is locked")
            return park(*args)

        with patch.object(arm_photos, "park", side_effect=busy_once):
            task, resume = await self.run_queue()
        self.assertEqual(attempts, [self.task, self.task])
        self.assertEqual(task["status"], "pending")
        self.assertEqual(resume["attempts"], 1)
        self.assertIn(self.task, self.manager._photo_timers)

    async def test_persistent_write_failure_is_durable_and_retryable(self):
        with patch.object(arm_photos, "park", side_effect=sqlite3.OperationalError("database is locked")) as park, \
                self.assertLogs("app.services.tasks", level="ERROR"):
            task, resume = await self.run_queue()
        self.assertEqual(park.call_count, 2)
        self.assertEqual(task["status"], "failed")
        self.assertIn("保存暂停进度", task["error"])
        self.assertIsNotNone(task["finished_at"])
        self.assertIsNone(resume)
        self.assertNotIn(self.task, self.manager._photo_timers)
        self.ai.caption_image.side_effect = self.caption
        await self.manager.retry(self.task)
        await asyncio.wait_for(self.manager.queue.join(), timeout=5)
        self.assertEqual(self.database.get_task(self.task)["status"], "completed")
        self.assertEqual(self.database.pending_summary()["total"], 0)

    async def test_cancellation_wins_while_parking_is_unavailable(self):
        def cancel_and_fail(*args):
            self.database.cancel_task(self.task)
            raise sqlite3.OperationalError("database is locked")

        with patch.object(arm_photos, "park", side_effect=cancel_and_fail), \
                self.assertLogs("app.services.tasks", level="ERROR"):
            task, resume = await self.run_queue()
        self.assertEqual(task["status"], "cancelled")
        self.assertIsNone(resume)
        self.assertNotIn(self.task, self.manager._photo_timers)
