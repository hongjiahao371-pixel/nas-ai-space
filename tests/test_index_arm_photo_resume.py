"""ARM photo checkpoints, durable worker retries and stale-source protection."""
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image

from app.database import Database
from app.services import arm_photos
from app.services.local_ai import ModelMemoryPressure
from app.services.search import SearchService
from app.services.tasks import TaskManager
from tests import test_index_batches as batches


class ArmPhotoResumeTests(unittest.TestCase):
    # Reuse the same four real PNGs, scanner, SQLite DB and inference doubles
    # without re-running non-ARM tests under the ARM environment.
    caption = batches.ImageBatchTests.caption
    embedding = batches.ImageBatchTests.embedding

    def setUp(self):
        self.enterContext(patch.dict(os.environ, NAS_AI_ARM_PROFILE="ugos-rk3588"))
        batches.ImageBatchTests.setUp(self)
        self.config = replace(self.config, task_workers=1)
        self.manager.settings = self.config
        self.enterContext(patch("app.services.tasks.memory_runtime", return_value=self.ram))
        self.enterContext(patch("app.services.tasks.detect_hardware"))
        self.classify = self.enterContext(patch("app.services.extractors.rknn.classify", return_value={
            "backend": "rknn", "keywords": "狗 犬 西施犬 Shih-Tzu", "confidence": .87,
        }))
        self.enterContext(patch("app.services.ingest_policy.run_ingest", new_callable=AsyncMock))
        for method in ("_auto_index_loop", "_backup_loop", "_maintenance_loop", "_queue_album_refresh"):
            self.enterContext(patch.object(TaskManager, method, new_callable=AsyncMock))
        self.loop = self.enterContext(asyncio.Runner())
        self.addCleanup(lambda: self.loop.run(self.manager.stop()))

    def drain(self):
        async def wait():
            await asyncio.wait_for(self.manager.queue.join(), timeout=5)
        self.loop.run(wait())

    def start(self):
        self.manager.external_notifications.enqueue = Mock()
        self.loop.run(self.manager.start())
        self.drain()

    def reopen(self):
        self.loop.run(self.manager.stop())
        self.database = Database(self.config.database_path)
        self.database.initialize()
        self.manager = TaskManager(self.database, self.config, self.ai, self.vectors)

    def waiting(self):
        return self.database.fetchone("SELECT * FROM photo_resume WHERE task_id=?", (self.task,))

    def due(self):
        # Expire the delay without sleeping or changing the product's memory floor.
        self.database.execute("UPDATE photo_resume SET retry_at=0 WHERE task_id=?", (self.task,))

    def enqueue(self):
        self.loop.run(self.manager._enqueue("index_files", 0, self.task))
        self.drain()

    def pause_vision(self):
        self.ai.caption_image.side_effect = ModelMemoryPressure(2304)
        self.start()
        self.assertEqual(self.database.get_task(self.task)["status"], "pending")
        self.assertIsNotNone(self.waiting())
        self.ai.caption_image.side_effect = self.caption

    def staged_ids(self):
        return [call.args[0]["id"] for call in self.vectors.stage_file.call_args_list]

    def test_vision_pressure_makes_npu_keywords_searchable_without_claiming_ready(self):
        self.ram["available_bytes"] = 1500 << 20
        self.pause_vision()
        self.assertEqual(self.ai.caption_image.call_count, 1)
        self.assertEqual(self.classify.call_count, 4)
        self.ai.embeddings.assert_not_called()
        self.vectors.stage_file.assert_not_called()
        self.assertEqual(self.database.get_task(self.task)["work_done"], 0)
        self.assertEqual(self.database.pending_summary()["total"], 4)
        self.assertEqual(self.database.fetchall("SELECT * FROM content_chunks"), [])
        search = SearchService(self.database, self.ai, self.vectors)
        results = search._lexical("西施犬", "image", 10, allow_like=False)
        self.assertCountEqual([r["id"] for r in results], self.ids)
        for fid in self.ids:
            row = self.database.get_file(fid)
            self.assertEqual((row["status"], row["vision_status"], row["embedding_status"]), ("pending",)*3)
            self.assertEqual((row["ai_caption"], row["indexed_at"], row["retry_count"], row["terminal_error"]),
                             ("", None, 0, 0))
            self.assertEqual(json.loads(row["metadata_json"])["arm_photo_stage"], "vision")
        saved = self.waiting()
        self.assertEqual((saved["required_mb"], saved["attempts"]), (2304, 1))
        self.assertGreater(saved["retry_at"], time.time())
        self.assertIn(self.task, self.manager._photo_timers)

    def test_restart_honours_delay_then_memory_floor_and_only_finishes_unfinished_pair(self):
        def pressure_on_third(path):
            if self.ai.caption_image.call_count == 3:
                raise ModelMemoryPressure(2304)
            return self.caption(path)
        self.ai.caption_image.side_effect = pressure_on_third
        self.start()
        self.assertEqual(self.staged_ids(), self.ids[:2])
        self.assertEqual(self.database.get_task(self.task)["work_done"], 2)
        ready = [self.database.get_file(i) for i in self.ids[:2]]
        self.ai.caption_image.reset_mock()
        self.ai.caption_image.side_effect = self.caption
        self.reopen()
        self.start()
        self.ai.caption_image.assert_not_called()
        self.assertIn(self.task, self.manager._photo_timers)
        self.due()
        self.ram["available_bytes"] = 1700 << 20
        self.enqueue()
        self.ai.caption_image.assert_not_called()
        self.assertEqual(self.waiting()["attempts"], 1)
        self.ram["available_bytes"] = 2500 << 20

        async def expire_timer():
            # Execute the real callback, replacing only the test's wait time.
            self.manager._retry_photo_later(self.task, 0, 0)
            while self.task in self.manager._photo_timers:
                await asyncio.sleep(0)
            await self.manager.queue.join()

        self.loop.run(asyncio.wait_for(expire_timer(), timeout=5))
        self.assertEqual(self.database.get_task(self.task)["status"], "completed")
        self.assertIsNone(self.waiting())
        self.assertEqual([self.database.get_file(i) for i in self.ids[:2]], ready)
        self.assertEqual(self.staged_ids(), self.ids)
        self.assertEqual([c.args[0].name for c in self.ai.caption_image.call_args_list],
                         [self.database.get_file(i)["name"] for i in self.ids[2:]])

    def test_embedding_refusal_persists_captions_and_restart_does_not_repeat_vision(self):
        self.ai.embeddings.side_effect = ModelMemoryPressure(960)
        self.start()
        self.assertEqual(self.waiting()["required_mb"], 960)
        self.assertEqual(self.calls, ["V", "V"])
        self.vectors.stage_file.assert_not_called()
        self.reopen()
        for fid in self.ids[:2]:
            row = self.database.get_file(fid)
            self.assertEqual(row["ai_caption"], "本次识别 " + row["name"])
            self.assertEqual(json.loads(row["metadata_json"])["arm_photo_stage"], "embedding")
            self.assertEqual((row["status"], row["vision_status"], row["embedding_status"]),
                             ("pending", "ready", "pending"))
            self.assertEqual(self.database.fetchone("SELECT caption FROM files_fts WHERE rowid=?", (fid,))["caption"],
                             row["ai_caption"])
        self.ai.embeddings.side_effect = self.embedding
        self.due()
        self.start()
        self.assertEqual(self.ai.caption_image.call_count, 4)
        self.assertCountEqual([c.args[0].name for c in self.ai.caption_image.call_args_list],
                              [self.database.get_file(i)["name"] for i in self.ids])
        self.assertCountEqual(self.staged_ids(), self.ids)
        for fid in self.ids:
            row = self.database.get_file(fid)
            self.assertEqual((row["status"], row["vision_status"], row["embedding_status"]), ("ready",)*3)
            self.assertNotIn("arm_photo_stage", json.loads(row["metadata_json"]))
        self.assertIsNone(self.waiting())

    def test_timer_survives_transient_database_error_on_resume(self):
        self.pause_vision()
        self.due()
        original = self.database.fetchone
        failed = []
        def once(*args, **kwargs):
            if not failed:
                failed.append(True)
                raise RuntimeError("database busy")
            return original(*args, **kwargs)

        async def expire():
            self.manager._retry_photo_later(self.task, 0, 0)
            while self.task in self.manager._photo_timers:
                await asyncio.sleep(0)
            await self.manager.queue.join()

        with patch.object(self.database, "fetchone", side_effect=once), self.assertLogs(level="ERROR"):
            self.loop.run(asyncio.wait_for(expire(), timeout=5))
        self.assertEqual(self.database.get_task(self.task)["status"], "completed")
        self.assertEqual(self.staged_ids(), self.ids)
        self.assertIsNone(self.waiting())

    def test_cancel_parked_task_clears_retry_and_late_queue_entry_is_harmless(self):
        self.pause_vision()
        self.database.cancel_task(self.task)
        self.assertIsNone(self.waiting())
        self.enqueue()
        self.reopen()
        self.start()
        self.assertEqual(self.database.get_task(self.task)["status"], "cancelled")
        self.assertEqual(self.ai.caption_image.call_count, 1)
        self.vectors.stage_file.assert_not_called()

    def test_cancel_during_caption_prevents_checkpoint_and_retry(self):
        def cancel(path):
            self.database.cancel_task(self.task)
            raise ModelMemoryPressure()
        self.ai.caption_image.side_effect = cancel
        self.start()
        self.assertEqual(self.database.get_task(self.task)["status"], "cancelled")
        self.assertIsNone(self.waiting())
        self.assertNotIn(self.task, self.manager._photo_timers)
        self.assertTrue(all(not self.database.get_file(i)["extracted_text"] for i in self.ids))
        self.vectors.stage_file.assert_not_called()

    def test_docker_light_park_and_resume_without_npu(self):
        with patch.dict(os.environ, NAS_AI_ARM_PROFILE="light"):
            self.classify.return_value = None
            self.pause_vision()
            self.reopen()
            self.due()
            self.start()
            self.assertEqual(self.staged_ids(), self.ids)
            self.assertIsNone(self.waiting())
            self.assertEqual(self.database.get_task(self.task)["status"], "completed")

    def test_profile_gate_does_not_change_other_deployments(self):
        for profile in (None, "standard", "auto", ""):
            with self.subTest(profile=profile), patch.dict(os.environ):
                if profile is None:
                    os.environ.pop("NAS_AI_ARM_PROFILE", None)
                else:
                    os.environ["NAS_AI_ARM_PROFILE"] = profile
                self.assertFalse(arm_photos.enabled())

    def test_no_confident_classifier_result_still_schedules_retry_without_fake_text(self):
        self.classify.return_value = None
        self.pause_vision()
        for fid in self.ids:
            row = self.database.get_file(fid)
            self.assertEqual((row["status"], row["ai_caption"], row["extracted_text"]), ("pending", "", ""))
            self.assertNotIn("arm_photo_stage", json.loads(row["metadata_json"]))
        self.due()
        self.enqueue()
        self.assertEqual(self.staged_ids(), self.ids)
        self.assertIsNone(self.waiting())

    def replace_preserving_size_and_mtime(self, fid):
        path = Path(self.database.get_file(fid)["path"])
        old = path.stat()
        new = path.with_suffix(".replacement.png")
        Image.new("RGB", (64, 64), "black").save(new)
        new.write_bytes(new.read_bytes().ljust(old.st_size, b"\0"))
        os.utime(new, ns=(old.st_atime_ns, old.st_mtime_ns))
        new.replace(path)
        stat = path.stat()
        self.assertEqual((stat.st_size, stat.st_mtime_ns), (old.st_size, old.st_mtime_ns))
        self.assertNotEqual(stat.st_ino, old.st_ino)

    def test_parked_retry_skips_manual_edit_modified_source_and_atomic_replacement(self):
        self.pause_vision()
        a, b, c, d = self.ids
        self.database.set_manual_caption(a, "用户新描述")
        Image.new("RGB", (20, 20), "red").save(self.database.get_file(b)["path"])
        self.replace_preserving_size_and_mtime(c)
        self.due()
        self.enqueue()
        self.assertEqual(self.staged_ids(), [d])
        self.assertEqual(self.database.get_file(a)["manual_caption"], "用户新描述")
        self.assertTrue(all(self.database.get_file(i)["status"] == "pending" for i in (a, b, c)))
        self.assertIsNone(self.waiting())

    def test_retry_does_not_replace_a_newer_completed_index(self):
        self.pause_vision()
        first = self.ids[0]
        self.database.finish_file_index(first, {"caption": "其他任务已完成"},
                                        [{"content": "其他任务已完成", "embedding": [.1, .2]}])
        newer = self.database.get_file(first)
        self.due()
        self.enqueue()
        self.assertEqual(self.staged_ids(), self.ids[1:])
        self.assertEqual(self.database.get_file(first), newer)

    def replace_while_staging(self):
        first = self.ids[0]

        def stage(file, chunks):
            if file["id"] == first:
                self.replace_preserving_size_and_mtime(first)
            return [file["id"] * 1000]

        self.vectors.stage_file.side_effect = stage
        self.start()
        self.assertEqual(self.database.get_file(first)["status"], "pending")
        self.vectors.delete_points.assert_any_call([first * 1000])

    def test_inflight_replacement_rolls_back_staged_points(self):
        self.replace_while_staging()
        self.assertTrue(all(self.database.get_file(i)["status"] == "ready" for i in self.ids[1:]))

    def test_single_photo_replaced_during_vector_write_is_not_committed(self):
        self.database.cancel_task(self.task)
        self.task = self.database.create_task("index_files", {"file_ids": self.ids[:1]})
        self.replace_while_staging()

    def test_repeated_pressure_backs_off_and_keeps_the_previous_index(self):
        fid = self.ids[0]
        batches.ImageBatchTests._old_index(self, fid)
        previous = self.database.get_file(fid)
        self.pause_vision()
        self.ai.caption_image.side_effect = ModelMemoryPressure()
        self.due()
        self.enqueue()
        self.assertEqual(self.waiting()["attempts"], 2)
        self.assertGreater(self.waiting()["retry_at"] - time.time(), 60)
        self.assertEqual(self.database.get_file(fid), previous)
        self.assertEqual(self.database.fetchone(
            "SELECT content FROM content_chunks WHERE file_id=?", (fid,))["content"], "原描述")
        self.assertTrue(all(not self.database.get_file(i)["retry_count"] for i in self.ids))
        self.vectors.stage_file.assert_not_called()
        self.vectors.delete_points.assert_not_called()

    def test_manual_edit_during_vision_refusal_is_not_parked_or_overwritten(self):
        first = self.ids[0]

        def revise(path):
            if path.name == self.database.get_file(first)["name"]:
                self.database.set_manual_caption(first, "用户已修改")
            raise ModelMemoryPressure()

        self.ai.caption_image.side_effect = revise
        self.start()
        edited = self.database.get_file(first)
        self.assertEqual((edited["manual_caption"], edited["ai_caption"], edited["extracted_text"]),
                         ("用户已修改", "", ""))
        self.assertNotIn(first, [entry[0] for entry in json.loads(self.waiting()["files"])])
        self.ai.caption_image.side_effect = self.caption
        self.due()
        self.enqueue()
        self.assertEqual(self.staged_ids(), self.ids[1:])
        self.assertEqual(self.database.get_file(first), edited)

    def test_mixed_batch_retries_unchanged_manual_caption_but_skips_later_edits(self):
        first, second, *automatic = self.ids
        self.database.set_manual_caption(first, "人工描述保留")
        self.database.set_manual_caption(second, "编辑前")
        self.ai.embeddings.side_effect = ModelMemoryPressure(960)
        self.start()
        saved = self.waiting()
        self.assertCountEqual([entry[0] for entry in json.loads(saved["files"])], self.ids)
        self.assertNotIn("人工描述保留", saved["files"])
        self.vectors.stage_file.assert_not_called()
        self.database.set_manual_caption(second, "当前人工描述")
        self.ai.embeddings.side_effect = self.embedding
        self.reopen()
        self.due()
        self.start()
        self.assertCountEqual(self.staged_ids(), [first, *automatic])
        self.assertEqual(self.database.get_file(first)["ai_caption"], "人工描述保留")
        changed = self.database.get_file(second)
        self.assertEqual((changed["manual_caption"], changed["ai_caption"], changed["status"]),
                         ("当前人工描述", "", "pending"))
        self.assertCountEqual([c.args[0].name for c in self.ai.caption_image.call_args_list],
                              [self.database.get_file(i)["name"] for i in automatic])
        self.assertIsNone(self.waiting())

    def test_only_five_actual_retry_refusals_exhaust_automatic_recovery(self):
        self.ai.caption_image.side_effect = ModelMemoryPressure(2304)
        self.start()
        for retry in range(1, 6):
            self.due()
            self.ram["available_bytes"] = 1700 << 20
            self.enqueue()
            self.assertEqual(self.waiting()["attempts"], retry)
            self.assertEqual(self.ai.caption_image.call_count, retry)
            self.assertEqual(self.database.get_task(self.task)["status"], "pending")
            self.ram["available_bytes"] = 2500 << 20
            self.enqueue()
            self.assertEqual(self.ai.caption_image.call_count, retry + 1)
        failed = self.database.get_task(self.task)
        self.assertEqual(failed["status"], "failed")
        self.assertIn("内存", failed["error"])
        self.assertIsNone(self.waiting())
        for fid in self.ids:
            row = self.database.get_file(fid)
            self.assertEqual((row["status"], row["retry_count"], row["terminal_error"]), ("pending", 0, 0))
            self.assertIn("西施犬", row["extracted_text"])
        self.ai.caption_image.side_effect = self.caption
        self.loop.run(self.manager.retry(self.task))
        self.drain()
        self.assertEqual(self.database.get_task(self.task)["status"], "completed")
        self.assertCountEqual(self.staged_ids(), self.ids)

    def test_progress_resets_the_consecutive_failure_window(self):
        self.ai.caption_image.side_effect = ModelMemoryPressure()
        self.start()
        for _ in range(4):
            self.due()
            self.enqueue()
        self.assertEqual(self.waiting()["attempts"], 5)
        self.ai.caption_image.reset_mock()

        def one_pair(path):
            if self.ai.caption_image.call_count > 2:
                raise ModelMemoryPressure()
            return self.caption(path)

        self.ai.caption_image.side_effect = one_pair
        self.due()
        self.enqueue()
        self.assertEqual(self.staged_ids(), self.ids[:2])
        self.assertEqual(self.waiting()["attempts"], 1)
        self.assertEqual([entry[0] for entry in json.loads(self.waiting()["files"])], self.ids[2:])
        self.ai.caption_image.side_effect = self.caption
        self.due()
        self.enqueue()
        self.assertEqual(self.staged_ids(), self.ids)
        self.assertIsNone(self.waiting())
