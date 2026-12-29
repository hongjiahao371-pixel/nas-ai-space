"""Regression checks for optimized reads. No model downloads or live vector store."""
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

from app.config import settings
from app.database import Database
from app.services.multimodal import DIMENSION, MultimodalService
from app.services.search import SearchService


class SearchLatencyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        cfg = replace(settings, data_dir=self.root, embedding_base_url="", embedding_model="",
                      multimodal_enabled=True, multimodal_base_url="http://127.0.0.1:1",
                      multimodal_query_url="")
        self.db = Database(self.root / "source.db")
        self.addCleanup(self.db.close)
        self.db.initialize()
        self.library = self.db.create_library("cards", str(self.root))["id"]
        self.fid = self.db.execute(
            """INSERT INTO files(library_id, path, relative_path, name, kind, size, mtime_ns, created_at, updated_at)
               VALUES(?, ?, 'card.png', 'card.png', 'image', 1000, 55, 'now', 'now')""",
            [self.library, str(self.root / "card.png")])
        self.db.finish_file_index(self.fid, {"text": "OP-4960", "caption": "蓝色三角形"}, [])
        self.media = MultimodalService(cfg)
        self.addCleanup(self.media._http.close)
        self.media.embed = Mock(return_value=[0.03] * DIMENSION)
        self.media.vectors = Mock()
        self.hit = dict(score=0.75, payload=dict(file_id=self.fid, library_id=self.library,
                                                   kind="image", mtime_ns=55, size=1000))
        self.media.vectors.search.return_value = [self.hit]
        self.search = SearchService(self.db, Mock(settings=cfg), None)
        self.search.multimodal = self.media

    def run_query(self, query="OP-4960", **kwargs):
        return self.search.search(query, kind="image", limit=8, media_first=True,
                                  library_ids=[self.library], **kwargs)["results"]

    def test_identifier_one_match_read_and_fresh_candidates_per_request(self):
        with patch.object(self.db, "fetchall", wraps=self.db.fetchall) as reads:
            for _ in range(2):
                winner, = self.run_query()
                self.assertEqual(winner["id"], self.fid)
                self.assertIn("完整编号", winner["rerank_reason"])
                statements = [call.args for call in reads.call_args_list]
                self.assertEqual([params[0] for sql, params in statements if "files_fts MATCH" in sql],
                                 ['"op-4960"'])
                self.assertFalse(any(" LIKE " in sql for sql, _ in statements))
                self.assertEqual(sum("extracted_text" in sql for sql, _ in statements), 1)
                reads.reset_mock()
        self.media.embed.assert_called_once_with("task: search result | query: OP-4960", timeout=60)
        self.assertEqual(self.media.vectors.search.call_count, 2)

    def test_filename_like_fallback_receives_only_its_original_weight(self):
        self.db.execute("UPDATE files SET name='QR-2190.png' WHERE id=?", [self.fid])
        self.media.vectors.search.return_value = []
        result, = self.run_query("QR-2190")
        self.assertAlmostEqual(result["score"], 1.2 / 24 + 0.28 + 0.18 + 0.08)

    def test_live_scope_checked_on_cached_text_and_inflight_exclusion(self):
        self.assertEqual(len(self.run_query()), 1)
        self.assertEqual(self.run_query(file_ids=[self.fid], filter_sql=("f.id = ?", [self.fid + 1])), [])
        self.db.execute("UPDATE libraries SET enabled=0")
        self.assertEqual(self.run_query(), [])
        self.db.execute("UPDATE libraries SET enabled=1")
        project = self.db.execute("INSERT INTO projects(name, created_at, updated_at) VALUES('private','now','now')")
        done = Event()
        lexical = self.search._lexical

        def read(*args, **kwargs):
            rows = lexical(*args, **kwargs)
            done.set()
            return rows

        def exclude(*args, **kwargs):
            self.assertTrue(done.wait(3))
            self.db.execute(
                "INSERT INTO project_nas_settings(project_id, exclude_ai, library_id, directory) VALUES(?,1,?,?)",
                [project, self.library, str(self.root)])
            return [self.hit]

        self.media.vectors.search.side_effect = exclude
        with patch.object(self.search, "_lexical", side_effect=read):
            self.assertEqual(self.run_query(), [])
        self.media.vectors.search.side_effect = None
        self.assertEqual(self.run_query(), [])
        self.assertEqual(self.media.embed.call_count, 1)

    def test_stale_vector_not_reused_after_edit_or_delete(self):
        self.assertEqual(len(self.run_query("another topic")), 1)
        self.db.execute("UPDATE files SET mtime_ns=56")
        self.assertEqual(self.run_query("another topic"), [])
        self.hit["payload"]["mtime_ns"] = 56
        self.assertEqual(len(self.run_query("another topic")), 1)
        self.db.execute("DELETE FROM files")
        self.assertEqual(self.run_query("another topic"), [])
        self.assertEqual(self.media.embed.call_count, 1)

    def test_same_input_concurrent_requests_share_inference_but_not_hits(self):
        waiting = Event()

        class Pending(Future):
            def result(self, *args, **kwargs):
                waiting.set()
                return super().result(*args, **kwargs)

        def infer(*args, **kwargs):
            if not waiting.wait(3):
                raise AssertionError("second request did not join the first")
            return [0.03] * DIMENSION

        def scoped(vector, limit, kind, libraries, files, **kwargs):
            return [dict(score=0.9, payload=dict(library_id=libraries[0], file_id=files[0]))]

        self.media.embed.side_effect = infer
        self.media.vectors.search.side_effect = scoped
        with patch("app.services.multimodal.Future", Pending), ThreadPoolExecutor(2) as pool:
            calls = [pool.submit(self.media.search, "blue", 5, "image", [lib], [lib+100]) for lib in (2, 8)]
            for lib, call in zip((2, 8), calls):
                self.assertEqual(call.result(5)[0]["payload"], dict(library_id=lib, file_id=lib+100))
        self.assertEqual(self.media.embed.call_count, 1)
        self.assertEqual(self.media.vectors.search.call_count, 2)
        self.assertFalse(self.media._inflight)

    def test_failure_expiry_and_mutation_do_not_poison_cache(self):
        self.media.embed.side_effect = [RuntimeError("transient"), [0.03] * DIMENSION, [0.09] * DIMENSION]
        with self.assertRaisesRegex(RuntimeError, "transient"):
            self.media.query_embedding("fresh")
        self.assertFalse(self.media._inflight)
        self.assertFalse(self.media._cache)
        with patch("app.services.multimodal.time.monotonic", return_value=100):
            self.media.query_embedding("fresh")[0] = -9
            self.assertEqual(self.media.query_embedding("fresh")[0], 0.03)
        with patch("app.services.multimodal.time.monotonic", return_value=701):
            self.assertEqual(self.media.query_embedding("fresh")[0], 0.09)
