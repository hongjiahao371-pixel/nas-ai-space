"""Image mini-batches use one worker and retain per-file integrity and progress."""
import asyncio
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image

from app.config import settings
from app.database import Database
from app.services.scanner import scan_library
from app.services.local_ai import ModelMemoryPressure
from app.services.tasks import TaskManager


class ImageBatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        images = root / "images"
        images.mkdir()
        self.config = replace(settings, data_dir=root / "data", cache_dir=root / "cache",
                              database_path=root / "files.db", scan_root=images, index_workers=1,
                              upload_root=root / "uploads", recycle_root=root / "recycle",
                              vision_base_url="http://models:8080", embedding_base_url="http://models:8080",
                              vision_model="v", embedding_model="e", min_available_memory_bytes=1024<<20,
                              background_memory_floor_bytes=768<<20, min_free_swap_bytes=0)
        self.database = Database(self.config.database_path)
        self.database.initialize()
        library = self.database.create_library("图片", str(images))
        for n, color in enumerate(("red", "blue", "green", "orange")):
            Image.new("RGB", (64, 64), color).save(images / f"image{n}.png")
        scan_library(self.database, library, lambda *_: None, lambda: False)
        self.ids = self.database.pending_file_ids()
        self.task = self.database.create_task("index_files", {"file_ids": self.ids})
        self.calls = []
        self.ai = Mock()
        self.ai.caption_image.side_effect = self.caption
        self.ai.embeddings.side_effect = self.embedding
        self.vectors = Mock()
        self.vectors.file_points.return_value = []
        self.vectors.stage_file.side_effect = lambda file, chunks: [file["id"] * 1000]
        self.manager = TaskManager(self.database, self.config, self.ai, self.vectors)
        self.manager._queue_album_refresh = AsyncMock()
        self.ram = {"available_bytes": 2500<<20, "swap_total_bytes": 0, "swap_used_bytes": 0}

    def caption(self, path):
        self.calls.append("V")
        return f"本次识别 {path.name}"

    def embedding(self, texts):
        self.calls.append("E")
        return [[0.12, 0.5] for _ in texts]

    def index(self, n=4):
        with patch("app.services.tasks.memory_runtime", return_value=self.ram), \
                patch("app.services.tasks.detect_hardware"), \
                patch("app.services.extractors.rknn.classify", return_value=None):
            asyncio.run(self.manager._index_file_ids(self.task, self.ids[:n]))
        return [self.database.get_file(i) for i in self.ids[:n]]

    def test_adjacent_photos_share_model_without_mixing_captions(self):
        rows = self.index()
        self.assertEqual("".join(self.calls), "VVEEVVEE")
        self.assertTrue(all(r["ai_caption"] == "本次识别 " + r["name"] for r in rows))
        self.assertTrue(all(r["status"] == r["embedding_status"] == "ready" for r in rows))
        self.assertEqual(self.database.get_task(self.task)["work_done"], 4)
        self.assertEqual(self.vectors.stage_file.call_count, 4)

    def test_single_photo_and_low_ram_do_not_wait_for_a_batch(self):
        self.index(1)
        self.assertEqual("".join(self.calls), "VE")
        self.calls.clear()
        self.ram["available_bytes"] = 670<<20
        self.index(2)
        self.assertEqual("".join(self.calls), "VEVE")

    def test_one_bad_embedding_does_not_discard_healthy_sibling(self):
        self.ai.embeddings.side_effect = [[], [[0.4, 0.2]]]
        a, b = self.index(2)
        self.assertEqual(a["status"], "partial")
        self.assertEqual(a["embedding_status"], "error")
        self.assertEqual(b["status"], "ready")
        self.assertEqual(self.database.get_task(self.task)["work_done"], 2)
        self.assertEqual(self.vectors.stage_file.call_count, 1)

    def test_cancellation_during_second_caption_never_commits_staged_content(self):
        def caption(path):
            if self.calls:
                self.database.cancel_task(self.task)
            return self.caption(path)
        self.ai.caption_image.side_effect = caption
        rows = self.index()
        self.assertEqual("".join(self.calls), "VV")
        self.assertTrue(all(r["status"] == "pending" for r in rows))
        self.vectors.stage_file.assert_not_called()

    def test_manual_edit_between_descriptions_keeps_first_result_pending(self):
        def caption(path):
            if self.calls:
                self.database.set_manual_caption(self.ids[0], "人工改动")
            return self.caption(path)
        self.ai.caption_image.side_effect = caption
        a, b = self.index(2)
        self.assertEqual((a["status"], a["manual_caption"], a["ai_caption"]), ("pending", "人工改动", ""))
        self.assertEqual(self.database.get_task(self.task)["work_done"], 2)
        self.assertIn("跳过 1", self.database.get_task(self.task)["message"])
        self.assertEqual(b["status"], "ready")
        self.assertEqual(self.vectors.stage_file.call_count, 1)

    def test_changed_source_is_not_published_and_new_vectors_are_rolled_back(self):
        def insert(file, chunks):
            if file["id"] == self.ids[0]:
                Path(file["path"]).write_bytes(b"updated")
            return [file["id"] * 1000]
        self.vectors.stage_file.side_effect = insert
        a, b = self.index(2)
        self.assertEqual(a["status"], "pending")
        self.assertEqual(b["status"], "ready")
        self.vectors.delete_points.assert_any_call([self.ids[0] * 1000])

    def test_existing_manual_caption_never_triggers_vision(self):
        self.database.set_manual_caption(self.ids[0], "本人指定")
        a, b = self.index(2)
        self.assertEqual("".join(self.calls), "EVE")
        self.assertEqual((a["ai_caption"], b["status"]), ("本人指定", "ready"))

    def test_pressure_three_batches_keeps_images_pending_and_retry_budget_intact(self):
        self.ram["available_bytes"] = 1500 << 20
        self.ai.caption_image.side_effect = ModelMemoryPressure()
        for _ in range(3):
            with self.assertRaises(ModelMemoryPressure):
                self.index()
        self.assertEqual(self.ai.caption_image.call_count, 3)
        for i in self.ids:
            current = self.database.get_file(i)
            self.assertEqual((current["status"], current["retry_count"], current["terminal_error"]),
                             ("pending", 0, 0))
        self.assertEqual(self.database.pending_summary()["total"], 4)
        self.vectors.stage_file.assert_not_called()

    def _old_index(self, file_id):
        self.database.finish_file_index(
            file_id, {"caption": "原描述", "text": "旧文本", "metadata": {"caption_version": 3}},
            [{"content": "原描述", "source_label": "画面描述", "embedding": [.1, .2]}],
        )

    def test_pressure_embedding_preserves_ready_row_text_and_vectors(self):
        self._old_index(self.ids[0])
        before = self.database.get_file(self.ids[0])
        self.ai.embeddings.side_effect = ModelMemoryPressure(960)
        with self.assertRaises(ModelMemoryPressure):
            self.index()
        self.assertEqual("".join(self.calls), "VV")
        self.assertEqual(self.database.get_file(self.ids[0]), before)
        self.assertEqual(self.database.get_file(self.ids[1])["status"], "pending")
        self.vectors.stage_file.assert_not_called()
        self.vectors.delete_points.assert_not_called()

    def test_pressure_upgrading_old_captions_never_records_failure(self):
        self.manager.settings = replace(self.config, caption_upgrade_workers=1)
        for i in self.ids:
            self._old_index(i)
        with patch("app.services.tasks.memory_runtime", return_value=self.ram):
            for stage in ("caption_image", "embeddings"):
                with patch.object(self.ai, stage, side_effect=ModelMemoryPressure()) as call:
                    with self.assertRaises(ModelMemoryPressure):
                        asyncio.run(self.manager._upgrade_captions(self.task, self.ids))
                    self.assertEqual(call.call_count, 1)
        self.assertEqual(self.database.caption_upgrade_count(), len(self.ids))
        self.assertEqual(self.database.fetchall("SELECT * FROM caption_upgrade_attempts"), [])
        self.vectors.stage_file.assert_not_called()

    def test_task_stops_once_and_becomes_retryable_or_cancelled(self):
        async def run():
            worker = asyncio.create_task(self.manager._worker(0, self.manager.queue))
            try:
                await self.manager._enqueue("index_files", 0, self.task)
                await asyncio.wait_for(self.manager.queue.join(), timeout=3)
                info = self.database.get_task(self.task)
                self.assertEqual(info["status"], "failed")
                self.assertIn("内存", info["error"])
                self.assertEqual(self.manager._memory_floor_mb, 2304)
                self.assertEqual(self.ai.caption_image.call_count, 1)

                def cancel(path):
                    self.database.cancel_task(self.task)
                    raise ModelMemoryPressure()
                self.ai.caption_image.side_effect = cancel
                await self.manager.retry(self.task)
                await asyncio.wait_for(self.manager.queue.join(), timeout=3)
                self.assertEqual(self.database.get_task(self.task)["status"], "cancelled")
                self.assertEqual(self.database.pending_summary()["total"], 4)
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

        self.ai.caption_image.side_effect = ModelMemoryPressure()
        with patch("app.services.tasks.memory_runtime", return_value=self.ram), \
                patch("app.services.tasks.detect_hardware"), \
                patch("app.services.extractors.rknn.classify", return_value=None):
            asyncio.run(run())

    def test_pending_manual_successor_is_unique_and_reads_latest_edit(self):
        file_id = self.ids[0]
        self.database.start_task(self.task)
        tasks = []

        def edit(path):
            for value in ("人工修订一", "人工最终版"):
                self.database.set_manual_caption(file_id, value)
                tasks.append(asyncio.run(self.manager.submit_unique_file(
                    "index_files", file_id, {"file_ids": [file_id], "source": "manual_caption"}, priority=9,
                )))
            return "已经过期的描述"

        self.ai.caption_image.side_effect = edit
        row, = self.index(1)
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["ai_caption"], "")
        self.assertEqual(self.manager.queue.qsize(), 1)
        self.assertNotEqual(tasks[0][0], self.task)
        self.assertEqual(tasks, [(tasks[0][0], False), (tasks[0][0], True)])
        self.assertEqual(self.database.get_task(tasks[0][0])["payload"]["file_ids"], [file_id])
        self.task = tasks[0][0]
        updated, = self.index(1)
        self.assertEqual(updated["ai_caption"], "人工最终版")
        self.assertEqual(updated["status"], "ready")

    def test_pdf_ocr_error_keeps_previous_text_and_chunks(self):
        file_id = self.ids[0]
        self._old_index(file_id)
        self.database.execute("UPDATE files SET extension='.pdf',kind='document' WHERE id=?", (file_id,))
        with patch("app.services.extractors._extract_pdf_sections", return_value=([], ["ocr: failed"], 0)):
            row, = self.index(1)
        self.assertEqual(row["extracted_text"], "旧文本")
        chunk = self.database.fetchone("SELECT content FROM content_chunks WHERE file_id=?", (file_id,))
        self.assertEqual(chunk["content"], "原描述")
        self.vectors.stage_file.assert_not_called()
