from __future__ import annotations

import hashlib
import math
import sqlite3
import tempfile
import unittest
import wave
import shutil
import subprocess
import threading
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from app.config import settings
from app.database import Database
from app.services.local_ai import LocalAIClient
from app.services.multimodal import DIMENSION, MultimodalService, validate_embedding
from app.services.scanner import scan_library
from app.services.search import SearchService


class NoVectors:
    def search(self, *args, **kwargs):
        return []


class MediaSearch:
    enabled = True

    def __init__(self, hits):
        self.hits = hits
        self.calls = []

    def search(self, *args):
        self.calls.append(args)
        return self.hits


class MultimodalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.library_path = self.root / "library"
        self.library_path.mkdir()
        self.db = Database(self.root / "source.db")
        self.db.initialize()
        self.library = self.db.create_library("素材", str(self.library_path))
        self.cfg = replace(settings, database_path=self.root / "source.db", data_dir=self.root / "data",
                           cache_dir=self.root / "cache", scan_root=self.library_path,
                           scan_roots=(self.library_path,), upload_root=self.root / "uploads",
                           vector_backup_dir=self.root / 'snapshots',
                           # These tests use tiny fixtures and stubbed inference, not host capacity.
                           multimodal_memory_floor_mb=0, min_free_swap_bytes=0,
                           embedding_base_url="", embedding_model="", multimodal_enabled=True,
                           multimodal_base_url="http://127.0.0.1:8080")
        path = self.library_path / "IMG_001.jpg"
        Image.new("RGB", (40, 20), "red").save(path)
        scan_library(self.db, self.library, lambda *_: None, lambda: False)
        self.file = self.db.get_file(self.db.pending_file_ids()[0])

    def tearDown(self):
        self.tmp.cleanup()

    def hit(self, **overrides):
        payload = {"file_id": self.file["id"], "library_id": self.library["id"],
                   "mtime_ns": self.file["mtime_ns"], "size": self.file["size"],
                   "source_label": "直接图片", "content": "直接图片"}
        payload.update(overrides)
        return {"score": 0.4, "payload": payload}

    def search(self, hits):
        service = SearchService(self.db, LocalAIClient(self.cfg), NoVectors())
        service.multimodal = MediaSearch(hits)
        return service

    @unittest.skipUnless(shutil.which("pdftoppm"), "Poppler needed for page tests")
    def test_design_pages_index_limit_preview_and_revision(self):
        from app.services.design_search import page_thumbnail
        from PIL import ImageStat
        colors = ["red", "green", "blue", "orange", "black", "yellow", "purple"]
        pages = [Image.new("RGB", (240, 140), c) for c in colors]
        pdf = self.library_path / "proof.PDF"
        pages[0].save(pdf, save_all=True, append_images=pages[1:])
        original = pdf.read_bytes()
        (self.library_path / "private.txt").write_text("skip unrelated documents")
        scan_library(self.db, self.library, lambda *_: None, lambda: False)
        row = self.db.fetchone("SELECT * FROM files WHERE name='proof.PDF'")
        media = MultimodalService(self.cfg)
        media.embed = Mock(return_value=validate_embedding([1.] * DIMENSION))
        media.vectors._ensure_collection = Mock()
        media._http = Mock()
        media.set_policy({"kind": "document"})
        result = media.run_batch()
        self.assertEqual((result["ready"], result["total_media"]), (1, 1))
        points = media._http.put.call_args.kwargs["json"]["points"]
        self.assertEqual([item["payload"]["page_number"] for item in points], list(range(1, 8)))
        self.assertEqual(media.status()["partial_files"], 0)
        self.assertEqual(media.status([self.library["id"]])["total_media"], 2)
        self.assertEqual(media.run_batch()["ready"], 0)
        self.assertEqual(media.embed.call_count, 7)
        hit = {"score": .96, "payload": points[1]["payload"]}
        search = self.search([hit])
        for kind in ("document", "visual"):
            rows = search.visual_results([hit], kind, 20)["results"]
            self.assertEqual([(item["id"], item["match_page"]) for item in rows], [(row["id"], 2)])
        self.assertFalse(search.visual_results([hit], "visual", 20, [])["results"])
        self.assertFalse(search.visual_results([hit], "image", 20)["results"])
        self.assertEqual(search.search("绿色画面", kind="document")["results"][0]["match_page"], 2)
        with Image.open(page_thumbnail(self.cfg, row, 2)) as preview:
            r, g, b = ImageStat.Stat(preview).mean
            self.assertGreater(g, max(r, b) + 80)
        self.assertTrue(page_thumbnail(self.cfg, row, 7).is_file())
        with self.assertRaises(ValueError):
            page_thumbnail(self.cfg, row, 8)
        self.assertEqual(pdf.read_bytes(), original)
        pdf.write_bytes(original + b"changed")
        with self.assertRaises(ValueError):
            page_thumbnail(self.cfg, row, 2)
        scan_library(self.db, self.library, lambda *_: None, lambda: False)
        self.assertFalse(search.visual_results([hit], "visual", 20)["results"])

    @unittest.skipUnless(shutil.which("pdftoppm") and shutil.which("pdfinfo"), "Poppler needed")
    def test_document_checkpoints_pause_recover_and_check_library(self):
        from app.services.design_search import PAGE_BATCH
        pdf = self.library_path / "long.pdf"
        pages = [Image.new("RGB", (64, 48), (i, 20, 40)) for i in range(PAGE_BATCH + 5)]
        pages[0].save(pdf, save_all=True, append_images=pages[1:])
        scan_library(self.db, self.library, lambda *_: None, lambda: False)
        row = self.db.fetchone("SELECT * FROM files WHERE name='long.pdf'")
        media = MultimodalService(self.cfg)
        media.set_policy({"kind": "document"})
        media.embed = Mock(return_value=validate_embedding([1.] * DIMENSION))
        media.vectors._ensure_collection = Mock()
        media._http = Mock()
        media.stopping = lambda: media.embed.call_count == 3
        self.assertEqual(media.run_batch()["waiting"], "stopping")
        self.assertEqual(media.status()["document_progress"][0]["pages"], 3)
        self.assertEqual(media.status([999])["document_progress"], [])
        media.stopping = lambda: False
        media._http.post.return_value.json.return_value = {"result": {"count": 3}}
        self.assertEqual(media.run_batch()["ready"], 0)
        self.assertEqual(media.status()["document_progress"][0]["pages"], PAGE_BATCH + 3)
        media._http.post.return_value.json.return_value = {"result": {"count": PAGE_BATCH + 3}}
        self.assertEqual(media.run_batch()["ready"], 1)
        self.assertEqual(media.embed.call_count, len(pages))
        self.assertEqual(media.status()["indexed_points"], len(pages))
        self.assertEqual(media.status()["document_progress"], [])
        # A restored vector database without the saved pages must start over.
        with media._state() as db:
            db.execute("UPDATE media_index SET status='indexing', coverage='pages:13', points=3")
        media._http.post.return_value.json.return_value = {"result": {"count": 0}}
        self.assertEqual(media.index_file(row), 0)
        self.assertEqual(media._http.put.call_args.kwargs["json"]["points"][0]["payload"]["page_number"], 1)

    def test_document_failure_retries_acknowledged_prefix_only(self):
        pdf = self.library_path / "retry.pdf"
        pdf.write_bytes(b"fixture")
        scan_library(self.db, self.library, lambda *_: None, lambda: False)
        row = self.db.fetchone("SELECT * FROM files WHERE name='retry.pdf'")
        media = MultimodalService(self.cfg)
        media.set_policy({"kind": "document"})
        media._http = Mock()
        media.vectors._ensure_collection = Mock()
        media.image_input = Mock(return_value={})
        vector = validate_embedding([1.] * DIMENSION)
        media.embed = Mock(side_effect=[vector, ValueError("model offline"), vector, vector])
        media._http.post.return_value.json.return_value = {"result": {"count": 1}}
        with patch("app.services.multimodal.page_count", return_value=3), patch("app.services.multimodal.render_page"):
            with self.assertLogs("app.services.multimodal", level="WARNING"):
                self.assertEqual(media.run_batch()["errors"], 1)
            self.assertEqual(media.status()["document_progress"][0]["pages"], 1)
            media.retry([row["id"]])
            self.assertEqual(media.run_batch()["ready"], 1)
        self.assertEqual(media.embed.call_count, 4)
        self.assertEqual([pt["payload"]["page_number"] for req in media._http.put.call_args_list
                          for pt in req.kwargs["json"]["points"]], [1, 2, 3])
        self.assertFalse(media.status()["errors"])

    def test_document_groups_and_legacy_vector_server_fallback(self):
        media = MultimodalService(self.cfg)
        media.vectors._ensure_collection = Mock()
        client = Mock()
        media.vectors._http = Mock(return_value=client)
        picked = self.hit()
        reply = Mock(status_code=200)
        reply.json.return_value = {"result": {"groups": [{"hits": [picked]}]}}
        fallback = Mock(status_code=200)
        fallback.json.return_value = {"result": {"points": [picked]}}
        client.post.side_effect = [reply, Mock(status_code=404), fallback]
        for _ in range(2):
            self.assertEqual(media.vectors.search([1.], 20, "document", [3], [5], visual_only=True), [picked])
        grouped, unsupported, ungrouped = [c.kwargs["json"] for c in client.post.call_args_list]
        self.assertEqual(grouped["group_by"], "file_id")
        self.assertEqual(grouped["group_size"], 1)
        self.assertEqual(unsupported["filter"], ungrouped["filter"])
        self.assertNotIn("group_by", ungrouped)

    def test_document_size_policy(self):
        from app.services.design_search import supports_pages
        for ext, mb in [("PDF", 1024), ("cdr", 256), ("INDD", 256), ("idml", 256),
                        ("docx", 64), ("xlsx", 64), ("pptx", 64)]:
            row = {"name": "presentation." + ext, "size": mb * 1024**2, "kind": "document"}
            self.assertTrue(supports_pages(row))
            self.assertFalse(supports_pages(dict(row, size=row["size"] + 1)))
        self.assertFalse(supports_pages(dict(row, name="ignored.txt", size=2)))

    def test_visual_search_reuses_embedding_but_not_permissions_or_audio_matches(self):
        media = MultimodalService(self.cfg)
        media.embed = Mock(return_value=validate_embedding([1.] * DIMENSION))
        media.vectors._ensure_collection = Mock()
        client = Mock()
        media.vectors._http = Mock(return_value=client)
        client.post.return_value.json.return_value = {"result": {"groups": []}}
        content = {"content": ["reference"]}
        media.image_search(content, 20, library_ids=[19])
        filters = client.post.call_args.kwargs["json"]["filter"]
        self.assertIn({"key": "source_label", "match": {"value": "视频音轨"}}, filters["must_not"])
        self.assertIn({"key": "library_id", "match": {"any": [19]}}, filters["must"])
        media.image_search(content, 20, "video", [45], [7])
        filters = client.post.call_args.kwargs["json"]["filter"]
        self.assertIn({"key": "library_id", "match": {"any": [45]}}, filters["must"])
        self.assertIn({"key": "file_id", "match": {"any": [7]}}, filters["must"])
        self.assertEqual(media.image_search(content, 20, library_ids=[]), [])
        self.assertEqual(media.embed.call_count, 1)
        self.assertEqual(client.post.call_count, 2)
        self.db.execute("UPDATE files SET kind='video' WHERE id=?", (self.file["id"],))
        hits = [self.hit(source_label="视频音轨", start_time=9), self.hit(source_label="直接视频画面", start_time=1)]
        hits[0]["score"] = .95
        for kind in ("video", "visual"):
            rows = self.search([]).visual_results(hits, kind, 20)["results"]
            self.assertEqual([item["match_time"] for item in rows], [1])

    def test_visual_reference_only_sees_current_authorized_images(self):
        search = self.search([])
        search.multimodal.settings = self.cfg
        image = Path(self.file["path"])
        with patch("app.services.visual_reference.prefer_reference") as refine:
            for hit, libraries in [(self.hit(), []), (self.hit(mtime_ns=1), None),
                                   (self.hit(), [self.library["id"]])]:
                result = search.visual_results([hit], "image", 1, libraries, reference=image)
                ids = [item["id"] for item in refine.call_args.args[1]]
                self.assertEqual(ids, [self.file["id"]] if libraries else [])
                self.assertEqual(result["total"], len(ids))

    def test_media_recall_works_without_caption_or_lexical_hit(self):
        result = self.search([self.hit()]).search("红色雨伞", precise=True)
        self.assertEqual([row["id"] for row in result["results"]], [self.file["id"]])
        self.assertTrue(result["multimodal"])
        self.assertIn("素材语义", result["results"][0]["sources"])
        self.assertEqual(result["results"][0]["multimodal_score"], 0.4)
        self.assertFalse(result["precise"])

    def test_permissions_and_filters_are_checked_after_media_recall(self):
        search = self.search([self.hit()])
        self.assertFalse(search.search("红色雨伞", library_ids=[]) ["results"])
        self.assertFalse(search.search("红色雨伞", file_ids=[]) ["results"])
        self.assertFalse(search.search("红色雨伞", kind="video") ["results"])
        self.assertFalse(search.search("红色雨伞", filter_sql=("f.id = ?", [-1])) ["results"])

    def test_media_first_skips_qwen_for_valid_media_hits(self):
        search=self.search([self.hit()])
        search.ai.settings=replace(self.cfg,embedding_base_url='http://qwen',embedding_model='qwen')
        search.ai.embeddings=Mock(side_effect=AssertionError('Qwen must not delay valid media'))
        result=search.search('红色雨伞',kind='image',library_ids=[self.library['id']],media_first=True)
        self.assertEqual(result['retrieval_strategy'],'media_first')
        self.assertEqual([r['id'] for r in result['results']],[self.file['id']])
        search.ai.embeddings.assert_not_called()

    def test_media_first_overlaps_independent_reads_without_changing_ranking(self):
        search = self.search([self.hit()])
        expected = search.search('红色雨伞', kind='image', media_first=True)
        media_started, lexical_started = threading.Event(), threading.Event()
        original = search._lexical
        def media(*args, **kwargs):
            media_started.set()
            self.assertTrue(lexical_started.wait(2), 'lexical read did not overlap')
            return [self.hit()]
        def lexical(*args, **kwargs):
            lexical_started.set()
            self.assertTrue(media_started.wait(2), 'media read did not overlap')
            return original(*args, **kwargs)
        search.multimodal.search = media
        search._lexical = lexical
        actual = search.search('红色雨伞', kind='image', media_first=True)
        expected.pop('timings_ms'); actual.pop('timings_ms')
        self.assertEqual(actual, expected)

    def test_media_prefetch_saturation_keeps_sequential_fallback(self):
        from app.services.search import _MEDIA_SLOTS
        search = self.search([self.hit()])
        for _ in range(4): self.assertTrue(_MEDIA_SLOTS.acquire(timeout=2))
        try:
            result = search.search('红色雨伞', kind='image', media_first=True)
            self.assertEqual([r['id'] for r in result['results']], [self.file['id']])
        finally:
            for _ in range(4): _MEDIA_SLOTS.release()

    def test_media_prefetch_failure_preserves_qwen_and_lexical_fallback(self):
        search = self.search([])
        search.multimodal.search = Mock(side_effect=RuntimeError('offline'))
        search.ai.settings = replace(self.cfg, embedding_base_url='http://qwen', embedding_model='qwen')
        search.ai.embeddings = Mock(return_value=[[0.1]])
        with self.assertLogs('app.services.search', level='WARNING'):
            result = search.search('IMG_001', kind='image', media_first=True)
        self.assertEqual(result['results'][0]['id'], self.file['id'])
        self.assertEqual(result['retrieval_strategy'], 'hybrid_fallback')
        search.ai.embeddings.assert_called_once()

    def test_media_first_falls_back_to_qwen_on_empty_or_stale_media(self):
        for hits in [[],[self.hit(mtime_ns=1)]]:
            search=self.search(hits)
            search.ai.settings=replace(self.cfg,embedding_base_url='http://qwen',embedding_model='qwen')
            search.ai.embeddings=Mock(return_value=[[0.1]])
            result=search.search('红色雨伞',kind='image',media_first=True)
            self.assertEqual(result['retrieval_strategy'],'hybrid_fallback')
            search.ai.embeddings.assert_called_once()

    def test_media_first_respects_scope_and_disabled_semantic(self):
        search=self.search([self.hit()]);search.ai.embeddings=Mock()
        self.assertFalse(search.search('红色雨伞',kind='image',library_ids=[],media_first=True)['results'])
        search.multimodal.calls.clear()
        search.search('红色雨伞',kind='image',semantic=False,media_first=True)
        self.assertFalse(search.multimodal.calls)
        search.ai.embeddings.assert_not_called()

    def test_stale_media_vectors_are_rejected(self):
        self.assertFalse(self.search([self.hit(mtime_ns=1)]).search("红色雨伞")["results"])
        self.assertFalse(self.search([self.hit(size=1)]).search("红色雨伞")["results"])

    def test_media_failure_preserves_lexical_search(self):
        search = self.search([])
        search.multimodal.search = Mock(side_effect=RuntimeError("offline"))
        result = search.search("IMG_001")
        self.assertEqual(result["results"][0]["id"], self.file["id"])
        self.assertFalse(result["multimodal"])

    def test_fast_mode_does_not_contact_media_model(self):
        search = self.search([self.hit()])
        result = search.search("红色雨伞", semantic=False)
        self.assertFalse(result["results"])
        self.assertTrue(result["multimodal_available"])
        self.assertFalse(search.multimodal.calls)

    def test_embeddings_require_correct_finite_normalized_vectors(self):
        for bad in ([], [0.] * DIMENSION, [math.nan] * DIMENSION, [math.inf] * DIMENSION):
            with self.assertRaises(ValueError):
                validate_embedding(bad)
        self.assertAlmostEqual(sum(x*x for x in validate_embedding([1.] * DIMENSION)), 1)

    def test_indexing_yields_under_low_memory_and_swap(self):
        service = MultimodalService(replace(self.cfg, multimodal_memory_floor_mb=2048,
                                           min_free_swap_bytes=512 * 1024**2))
        with patch('app.services.hardware.memory_runtime') as memory:
            memory.return_value = {'available_bytes':1024**3}
            self.assertEqual(service.wait_reason(), 'low_memory')
            memory.return_value = {'available_bytes':8 * 1024**3,
                                   'swap_total_bytes':1024**3, 'swap_used_bytes':900 * 1024**2}
            self.assertEqual(service.wait_reason(), 'low_swap')
            memory.return_value['swap_used_bytes'] = 0
            self.assertEqual(service.wait_reason(), '')

    def test_index_writes_only_new_collection_and_preserves_source(self):
        service = MultimodalService(self.cfg)
        before = hashlib.sha256(self.cfg.database_path.read_bytes()).hexdigest()
        service.embed = Mock(return_value=validate_embedding([1.] * DIMENSION))
        service.vectors._ensure_collection = Mock()
        service._http = Mock()
        count = service.index_file(self.file)
        self.assertEqual(count, 1)
        self.assertIn(self.cfg.multimodal_collection, service._http.put.call_args.args[0])
        self.assertNotIn("nas_ai_chunks", service._http.put.call_args.args[0])
        self.assertEqual(before, hashlib.sha256(self.cfg.database_path.read_bytes()).hexdigest())
        self.assertEqual(service.status([self.library["id"]])["indexed_files"], 1)
        self.assertEqual(service.status([self.library["id"]])["total_media"], 1)
        self.assertEqual(service.status([])["indexed_files"], 0)
        self.assertEqual(service.status([-1])["indexed_files"], 0)
        self.assertEqual(service.status([-1])["total_media"], 0)

    def test_changed_source_during_inference_is_not_published(self):
        service = MultimodalService(self.cfg)
        service._http = Mock()
        def changed(_):
            Path(self.file["path"]).write_bytes(b"changed")
            return validate_embedding([1.] * DIMENSION)
        service.embed = changed
        with self.assertRaises(ValueError):
            service.index_file(self.file)
        service._http.put.assert_not_called()

    def test_terminal_failure_is_scoped_and_not_a_processable_queue_or_eta(self):
        service=MultimodalService(self.cfg)
        with service._state() as db:
            db.execute('INSERT INTO media_index VALUES (?,?,?,?,?,?,?)',
                       (self.file['id'],service.signature(self.file),'error',0,'','truncated',1))
            db.execute('INSERT INTO retry_state VALUES (?,?,?,?)',(self.file['id'],3,0,1))
            db.execute('INSERT INTO retry_state VALUES (?,?,?,?)',(9999,3,0,1))
        scoped=service.status([self.library['id']])
        self.assertEqual(scoped['terminal_errors'],1)
        self.assertEqual(scoped['processable_pending_files'],0)
        self.assertTrue(scoped['queue_complete']);self.assertFalse(scoped['fully_indexed'])
        self.assertIsNone(scoped['eta_seconds'])
        self.assertEqual(service.status([-1])['terminal_errors'],0)

    def test_changed_source_does_not_inherit_terminal_failure_status(self):
        service=MultimodalService(self.cfg)
        with service._state() as db:
            db.execute('INSERT INTO media_index VALUES (?,?,?,?,?,?,?)',
                       (self.file['id'],'old-signature','error',0,'','truncated',1))
            db.execute('INSERT INTO retry_state VALUES (?,?,?,?)',(self.file['id'],3,0,1))
        status=service.status()
        self.assertEqual(status['errors'],0);self.assertEqual(status['terminal_errors'],0)
        self.assertEqual(status['processable_pending_files'],1)
        self.assertFalse(status['queue_complete']);self.assertFalse(status['error_files'])

    def test_source_path_cannot_escape_library(self):
        service = MultimodalService(self.cfg)
        outside = self.root / "outside.jpg"
        Image.new("RGB", (5, 5)).save(outside)
        with self.assertRaises(ValueError):
            service.source_path({**self.file, "path": str(outside)})

    def test_media_model_uses_search_prefix_and_validates_reply(self):
        service = MultimodalService(self.cfg)
        service._http = Mock()
        service._http.post.return_value.json.return_value = {"data": [{"embedding": [1.] * DIMENSION}]}
        vector = service.query_embedding("红伞")
        request = service._http.post.call_args.kwargs["json"]
        self.assertEqual(request["input"], ["task: search result | query: 红伞"])
        self.assertEqual(len(vector), DIMENSION)
        service.query_embedding("红伞")
        self.assertEqual(service._http.post.call_count, 1)

    def test_query_runtime_isolated_from_media_gate_and_media_endpoint(self):
        service = MultimodalService(replace(self.cfg, multimodal_query_url='http://127.0.0.1:8081'))
        service._http = Mock()
        service._http.post.return_value.json.return_value = {'data': [{'embedding': [1.] * DIMENSION}]}
        with service._gate:
            worker = threading.Thread(target=service.query_embedding, args=('红伞',), daemon=True)
            worker.start(); worker.join(2)
            self.assertFalse(worker.is_alive(), 'query must not wait for media inference')
        self.assertEqual(service._http.post.call_args.args[0], 'http://127.0.0.1:8081/v1/embeddings')
        service.embed({'image_url': 'data:image/png;base64,...'})
        self.assertEqual(service._http.post.call_args.args[0], 'http://127.0.0.1:8080/v1/embeddings')

    def test_long_queries_keep_original_context(self):
        service = MultimodalService(replace(self.cfg, multimodal_query_url='http://127.0.0.1:8081'))
        service._http = Mock()
        service._http.post.return_value.json.return_value = {'data': [{'embedding': [1.] * DIMENSION}]}
        service.query_embedding('场景' * 400)
        self.assertEqual(service._http.post.call_args.args[0], 'http://127.0.0.1:8080/v1/embeddings')

    def test_query_runtime_keeps_endpoint_and_vector_validation(self):
        service = MultimodalService(replace(self.cfg, multimodal_query_url='https://8.8.8.8', allow_cloud_endpoints=False))
        service._http = Mock()
        with self.assertRaises(RuntimeError): service.query_embedding('private query')
        service._http.post.assert_not_called()
        service = MultimodalService(replace(self.cfg, multimodal_query_url='http://127.0.0.1:8081'))
        service._http = Mock()
        service._http.post.return_value.json.return_value = {'data': [{'embedding': [1.] * 1024}]}
        with self.assertRaises(ValueError): service.query_embedding('red')
        self.assertFalse(service._cache)

    def test_filter_indexes_only_add_missing_fields_and_never_touch_points(self):
        from app.services.vectors import VectorStore
        store = VectorStore(self.cfg); client = Mock(); store._http = Mock(return_value=client)
        client.get.return_value.status_code = 200
        client.get.return_value.json.return_value = {'result': {'payload_schema': {'kind': {'data_type': 'keyword'}}}}
        fields = store.ensure_filter_indexes()
        self.assertEqual(set(fields), {'kind', 'library_id', 'file_id'})
        self.assertEqual([c.kwargs['json']['field_name'] for c in client.put.call_args_list], ['library_id', 'file_id'])
        self.assertTrue(all(c.args[0].endswith('/index') and c.kwargs['params']['wait'] == 'true' for c in client.put.call_args_list))
        client.post.assert_not_called(); client.delete.assert_not_called()
        client.put.reset_mock()
        client.get.return_value.json.return_value = {'result': {'payload_schema': {k: {'data_type': v} for k, v in fields.items()}}}
        store.ensure_filter_indexes(); client.put.assert_not_called()

    def test_filter_index_preparation_preserves_absent_and_incompatible_collections(self):
        from app.services.vectors import VectorStore
        store = VectorStore(self.cfg); client = Mock(); store._http = Mock(return_value=client)
        client.get.return_value.status_code = 404
        self.assertEqual(store.ensure_filter_indexes(), {}); client.put.assert_not_called()
        client.get.return_value.status_code = 200
        client.get.return_value.json.return_value = {'result': {'payload_schema': {'kind': {'data_type': 'integer'}}}}
        with self.assertRaises(RuntimeError): store.ensure_filter_indexes()
        client.put.assert_not_called(); client.delete.assert_not_called()

    def test_empty_and_truncated_pcm_are_rejected_before_embedding(self):
        from app.services.media_sampling import validated_audio
        target = self.root / 'sample.wav'
        def wav(count):
            with wave.open(str(target), 'wb') as f:
                f.setnchannels(1); f.setsampwidth(2); f.setframerate(16000)
                f.writeframes(b'\0\0' * count)
        wav(0)
        with self.assertRaisesRegex(ValueError, '过短'): validated_audio(target)
        wav(16000)
        self.assertGreater(len(validated_audio(target)), 32000)
        target.write_bytes(target.read_bytes()[:-2000])
        with self.assertRaisesRegex(ValueError, '不完整'): validated_audio(target)

    def test_audio_end_uses_decoded_length_instead_of_requested_window(self):
        service=MultimodalService(self.cfg)
        def decode(command,**kwargs):
            with wave.open(command[-1], 'wb') as audio:
                audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(16000)
                audio.writeframes(b'\0\0'*16000)
            return Mock(returncode=0)
        with patch('app.services.multimodal.subprocess.run',side_effect=decode):
            segments=list(service.media_inputs({**self.file,'kind':'audio','duration':90},Path(self.file['path']),self.root))
        self.assertEqual([(start,end) for _,_,start,end in segments],[(0,1),(30,31),(60,61)])

    def test_project_reset_respects_shared_exclusions_and_clears_only_eligible_pages(self):
        from app.services.workspaces import WorkspaceService
        from app.services.index_scope import reset_project, scope_page
        from fastapi import HTTPException
        ws = WorkspaceService(self.db)
        owner = self.db.create_user("indexadmin", "Admin", "fixture", "admin", [])["id"]
        pid = ws.create_project("All", "", "#112233", owner, directory=self.library_path.resolve())["id"]
        other = ws.create_project("Secret", "", "#112233", owner, exclude_ai=True)["id"]
        ws.create_asset(other, self.file, None, "Hidden", owner)
        (self.library_path / "open.pdf").write_bytes(b"%PDF")
        scan_library(self.db, self.library, lambda *_: None, lambda: False)
        fid = self.db.fetchone("SELECT id FROM files WHERE name='open.pdf'")["id"]
        service = MultimodalService(self.cfg)
        with service._state() as db:
            for i in (self.file["id"], fid):
                db.execute("INSERT INTO media_index VALUES (?,?,?,?,?,?,?)",(i, "old", "indexing", 9, "pages:100", "", 1))
                db.execute("INSERT INTO retry_state VALUES (?,?,?,?)",(i, 3, 9, 1))
        first, second = scope_page(self.db, "", False, 0, 20)["items"]
        with self.assertRaises(HTTPException):
            reset_project(self.db, service, other, second["revision"])
        self.assertEqual(reset_project(self.db, service, pid, first["revision"]), 1)
        with service._state() as db:
            self.assertEqual(db.execute("SELECT status,points,coverage FROM media_index WHERE file_id=?", (fid,)).fetchone()[:],
                             ("pending",0,""))
            self.assertEqual(db.execute("SELECT file_id FROM retry_state").fetchone()[0], self.file["id"])
        service.embed = Mock()
        self.assertEqual(service.source_path(self.file), Path(self.file['path']))
        with self.assertRaises(InterruptedError):
            service.index_file(self.file)
        service.embed.assert_not_called()

    def test_indexed_reference_verifies_source_model_page_and_vector(self):
        media = MultimodalService(self.cfg)
        media._http = Mock()
        media.vectors._ensure_collection = Mock()
        vector = validate_embedding([1.] * DIMENSION)
        media.embed = Mock(return_value=vector)
        self.assertIsNone(media.indexed_reference(self.file))
        media.index_file(self.file)
        point = media._http.put.call_args.kwargs["json"]["points"][0]
        response = media._http.post.return_value.json
        response.return_value = {"result": [point]}
        self.assertAlmostEqual(media.indexed_reference(self.file)[0], vector[0])
        self.assertEqual(media._http.post.call_args.kwargs["json"]["ids"], [point["id"]])
        self.assertIsNone(media.indexed_reference(self.file, 1))
        self.assertIsNone(media.indexed_reference({**self.file, "mtime_ns": 1}))
        for key in ("file_id", "library_id", "signature", "mtime_ns", "size", "model_revision", "kind", "page_number"):
            response.return_value = {"result": [{**point, "payload": {**point["payload"], key: -1}}]}
            self.assertIsNone(media.indexed_reference(self.file), key)
        for broken in ([], [0.] * DIMENSION, [float("nan")] * DIMENSION, [1e300] * DIMENSION):
            response.return_value = {"result": [{**point, "vector": broken}]}
            self.assertIsNone(media.indexed_reference(self.file))
        response.return_value = {"result": []}
        self.assertIsNone(media.indexed_reference(self.file))
        response.return_value = {"result": [point]}
        with media._state() as db:
            db.execute("UPDATE media_index SET status='pending'")
        self.assertIsNone(media.indexed_reference(self.file))
        media.embed.assert_called_once()

    def test_optional_video_audio_failure_publishes_visual_points_with_warning(self):
        service = MultimodalService(self.cfg)
        video = {**self.file, 'kind':'video'}
        service.media_inputs = Mock(return_value=iter([
            ({'frame':'first'}, '直接视频画面', .1, .1),
            ({'audio':'bad'}, '视频音轨', 0, 30),
        ]))
        service.embed = Mock(side_effect=[validate_embedding([1.] * DIMENSION), ValueError('audio bad')])
        service.vectors._ensure_collection = Mock(); service._http = Mock()
        self.db.execute("UPDATE files SET kind='video' WHERE id=?", (self.file['id'],))
        count = service.index_file(video)
        self.assertEqual(count, 1)
        with service._state() as db:
            self.assertEqual(db.execute('SELECT status,points FROM media_index').fetchone()[:], ('ready',1))
            self.assertIn('音轨向量生成失败', db.execute('SELECT message FROM media_warnings').fetchone()[0])
        status=service.status([self.library['id']])
        self.assertEqual(status['partial_files'],1)
        self.assertEqual(status['errors'],0)
        # Warnings are scoped to visible libraries, not leaked to other members.
        self.assertEqual(service.status([-1]).get('warning_files'), [])
        body=service._http.put.call_args.kwargs['json']
        self.assertEqual(body['points'][0]['payload']['sampling_revision'],'boundary-v3')
        cleanup=service._http.post.call_args.kwargs['json']['filter']
        self.assertEqual(cleanup['must_not'],[{'has_id':[p['id'] for p in body['points']]}])

    def test_image_failure_is_not_silently_promoted_to_ready(self):
        service=MultimodalService(self.cfg)
        service.embed=Mock(side_effect=ValueError('invalid image'))
        service._http=Mock()
        with self.assertRaises(ValueError):service.index_file(self.file)
        service._http.put.assert_not_called()

    def test_boundary_sampling_includes_actual_final_scene(self):
        from app.services.media_sampling import boundary_times
        stamps=boundary_times(34.4344)
        self.assertAlmostEqual(stamps[-1],34.1344)
        for duration in [.01,.1,1,34.4344]:
            self.assertTrue(all(0 <= t < duration for t in boundary_times(duration)))
        self.assertFalse(boundary_times(math.nan))

    def test_video_sampling_stops_at_total_budget(self):
        from app.services.media_sampling import sample_video_frames
        with patch('app.services.media_sampling.time.monotonic',side_effect=[0,0,61]), \
             patch('app.services.media_sampling.subprocess.run',return_value=Mock(returncode=1)) as decode:
            self.assertFalse(sample_video_frames(self.library_path/'video.mp4',self.root,100))
            self.assertEqual(decode.call_count,1)

    @unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg required')
    def test_actual_sampling_reads_opening_and_closing_without_touching_source(self):
        from app.services.media_sampling import sample_video_frames
        source=self.library_path/'two-scenes.mp4'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=red:s=128x128:d=1',
                        '-f','lavfi','-i','color=c=blue:s=128x128:d=1',
                        '-filter_complex','[0:v][1:v]concat=n=2:v=1:a=0[v]',
                        '-map','[v]','-c:v','libx264',str(source)],check=True)
        before=hashlib.sha256(source.read_bytes()).hexdigest()
        frames=sample_video_frames(source,self.root,2,count=2)
        self.assertEqual(len(frames),4)
        with Image.open(frames[0][1]) as img:self.assertGreater(img.getpixel((20,20))[0],200)
        with Image.open(frames[1][1]) as img:self.assertGreater(img.getpixel((20,20))[2],200)
        self.assertEqual(before,hashlib.sha256(source.read_bytes()).hexdigest())

    def test_interrupted_snapshot_does_not_publish_or_expire_recovery_files(self):
        from contextlib import contextmanager
        from app.services.vectors import VectorStore
        store=VectorStore(self.cfg);client=Mock();store._http=Mock(return_value=client)
        client.get.return_value.status_code=200
        client.post.return_value.json.return_value={'result':{'name':'new.snapshot'}}
        @contextmanager
        def stream(*args,**kwargs):
            response=Mock()
            def chunks():
                yield b'partial'
                raise OSError('connection dropped')
            response.iter_bytes.side_effect=chunks
            yield response
        client.stream.side_effect=stream
        directory=self.cfg.vector_backup_dir;directory.mkdir(parents=True,exist_ok=True)
        old=directory/'good.snapshot';old.write_bytes(b'old verified backup')
        with self.assertRaises(OSError):store.create_snapshot(retain=1)
        self.assertEqual(old.read_bytes(),b'old verified backup')
        self.assertFalse((directory/'new.snapshot').exists())
        self.assertFalse((directory/'new.snapshot.part').exists())
        client.delete.assert_not_called()
