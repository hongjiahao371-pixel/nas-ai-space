import json
from dataclasses import replace
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from app.services import rknn, rknn_worker


class NPUTests(unittest.TestCase):
    def setUp(self):
        from app.config import settings

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "image.jpg"
        Image.new("RGB", (320, 240), "tan").save(self.path)
        from app.services.extractors import index_file
        self.index_file = index_file
        self.file = {"path": str(self.path), "kind": "image", "size": self.path.stat().st_size,
                     "name": self.path.name, "extension": ".jpg"}
        self.settings = replace(settings, cache_dir=Path(tmp.name), vision_base_url="http://models:8080",
                                vision_model="qa", embedding_model="")
        self.ai = Mock()
        self.ai.caption_image.return_value = "原本的画面描述"
        self.item = {"class_id": 156, "label": "Shih-Tzu", "model": "mobilenet_v1",
                     "confidence": .89, "backend": "rknn", "inference_ms": 5.0}
        old = rknn._EVENT.copy(), rknn._retry_at
        self.addCleanup(self.restore, old)
        rknn._retry_at = 0

    @staticmethod
    def restore(old):
        rknn._EVENT, rknn._retry_at = old

    @patch.object(rknn, "configured", return_value=True)
    def test_searchable_classification_preserves_caption(self, _):
        with patch.object(rknn, "_run", return_value=self.item) as run:
            result, chunks = self.index_file(self.file, self.settings, self.ai)
        self.assertEqual(len(run.call_args.args[0]), 224*224*3)
        self.assertIn("西施犬", result["metadata"]["npu_classification"]["keywords"])
        self.assertEqual(result["caption"], "原本的画面描述")
        self.assertIn("Shih-Tzu", chunks[0]["content"])
        self.assertEqual(len(chunks), 2)

    @patch.object(rknn, "configured", return_value=True)
    def test_keywords_search_without_vector_lookup(self, _):
        root = self.path.parent
        from app.database import Database
        from app.services.local_ai import LocalAIClient
        from app.services.scanner import scan_library
        from app.services.search import SearchService

        db = Database(root / "index.db")
        self.addCleanup(db.close)
        db.initialize()
        library = db.create_library("test", str(root))
        scan_library(db, library, lambda *_: None, lambda: False)
        fid = db.fetchone("SELECT id FROM files WHERE name = ?", (self.path.name,))["id"]
        with patch.object(rknn, "_run", return_value=self.item):
            result, chunks = self.index_file(db.get_file(fid), self.settings, self.ai)
        db.finish_file_index(fid, result, chunks)
        search = SearchService(db, LocalAIClient(self.settings), Mock())
        for keyword in ("Shih-Tzu", "西施犬"):
            data = search.search(keyword, semantic=False, precise=False)
            self.assertEqual([i["id"] for i in data["results"]], [fid])

    def test_manual_description_is_authoritative(self):
        with patch.object(rknn, "classify") as classify:
            result, chunks = self.index_file(dict(self.file, manual_caption="手动描述"), self.settings, self.ai)
        classify.assert_not_called()
        self.ai.caption_image.assert_not_called()
        self.assertEqual([c["content"] for c in chunks], ["手动描述"])
        self.assertNotIn("npu_classification", result["metadata"])

    @patch.object(rknn, "configured", return_value=True)
    def test_worker_timeout_keeps_cpu_and_cools_down(self, _):
        with patch.object(rknn, "_run", side_effect=subprocess.TimeoutExpired("worker", 1)) as worker:
            for _ in range(2):
                result, chunks = self.index_file(self.file, self.settings, self.ai)
                self.assertEqual(result["stages"]["vision"]["status"], "ready")
                self.assertEqual(chunks[0]["content"], "原本的画面描述")
        self.assertEqual(worker.call_count, 1)

    @patch.object(rknn, "configured", return_value=True)
    def test_reject_background_and_low_confidence(self, _):
        for change in ({"class_id": 0}, {"confidence": .14}):
            with patch.object(rknn, "_run", return_value=dict(self.item, **change)):
                self.assertIsNone(rknn.classify(self.path))

    def test_invalid_inputs_never_reach_driver(self):
        with self.assertRaises(ValueError):
            rknn_worker.infer(b"bad")
        with self.assertRaises(ValueError):
            rknn_worker.verified(self.path, rknn_worker.MODEL_SHA)
        with patch.object(subprocess, "run", return_value=Mock(stdout=json.dumps(
                dict(self.item, confidence=float("nan"))).encode())):
            with self.assertRaises(ValueError):
                rknn._run(b"test")
