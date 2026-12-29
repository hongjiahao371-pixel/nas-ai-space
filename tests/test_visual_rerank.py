from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from app.config import settings
from app.database import Database
from app.services.scanner import scan_library
from app.services.search import SearchService
from app.services.visual_rerank import split_exclusions


class VisualRerankTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        folder = root / "cards"
        folder.mkdir()
        self.db = Database(root / "source.db")
        self.addCleanup(self.db.close)
        self.db.initialize()
        self.library = self.db.create_library("fixtures", str(folder))
        for n in range(8):
            Image.new("RGB", (48, 48), "red").save(folder / f"card-{n}.jpg")
        scan_library(self.db, self.library, lambda *_: None, lambda: False)
        self.files = self.db.fetchall("SELECT * FROM files ORDER BY name")
        ai = Mock(settings=replace(settings, embedding_base_url="", embedding_model=""))
        self.search = SearchService(self.db, ai, Mock())
        self.media = Mock(enabled=True)
        self.search.multimodal = self.media

    def evidence(self, index, caption="", ocr=""):
        self.db.finish_file_index(self.files[index]["id"], {"text": ocr, "caption": caption}, [])

    def hit(self, index, score, **changes):
        row = self.files[index]
        payload = {k: row[k] for k in ("size", "kind", "library_id", "mtime_ns")}
        payload.update(file_id=row["id"], source_label="直接图片")
        payload.update(changes)
        return {"score": score, "payload": payload}

    def results(self, query, hits, **kwargs):
        self.media.search.return_value = hits
        return self.search.search(query, kind="image", media_first=True, **kwargs)

    def test_identifier_ocr_can_rescue_lower_ranked_image_without_more_model_calls(self):
        self.evidence(0, "编号 OP-49605")
        self.evidence(1, "编号 OP-4960-a")
        self.evidence(2, "这是 OP", "4960")
        self.evidence(3, "编号 OP-4960.99")
        self.evidence(7, "商品标签", "型号 op-4960.")
        hits = [self.hit(i, .42 - .01 * i) for i in range(8)]
        response = self.results("OP-4960", hits, limit=1, precise=True)
        winner, = response["results"]
        self.assertEqual(winner["id"], self.files[7]["id"])
        self.assertEqual(response["visual_reranked"], 1)
        self.assertEqual(winner["multimodal_score"], hits[7]["score"])
        self.assertIn("画面核对", winner["sources"])
        self.assertIn("完整编号", winner["rerank_reason"])
        self.media.search.assert_called_once()
        self.search.ai.rerank.assert_not_called()
        self.search.ai.embeddings.assert_not_called()
        page, = self.results("OP-4960", hits, limit=1, offset=1)["results"]
        self.assertEqual(page["id"], self.files[0]["id"])

    def test_generic_corroboration_breaks_near_ties_only(self):
        self.evidence(1, "猫咪和小狗一起吃饭")
        hits = [self.hit(0, .57), self.hit(1, .56)]
        best, other = self.results("猫 狗", hits)["results"]
        self.assertEqual(best["id"], self.files[1]["id"])
        self.assertEqual(other["score"], hits[0]["score"])
        hits[0]["score"] = .62
        self.assertEqual(self.results("猫 狗", hits)["results"][0]["id"], self.files[0]["id"])

    def test_absent_or_explicitly_negated_caption(self):
        self.evidence(0, "没有小猫")
        self.evidence(2, "grey catfish")
        hits = [self.hit(0, .52), self.hit(1, .51), self.hit(2, .50)]
        a, b, c = self.results("小猫", hits)["results"]
        self.assertEqual(a["id"], self.files[1]["id"])
        self.assertEqual(c["id"], self.files[0]["id"])
        self.assertEqual(self.results("cat", hits)["visual_reranked"], 0)

    def test_exclusions_drop_conflicting_hits_but_keep_uncertain_ones(self):
        self.evidence(0, "白色的小狗和猫")
        self.evidence(1, "白色的狗")
        hits = [self.hit(0, .58), self.hit(1, .51), self.hit(2, .5)]
        names = [r["name"] for r in self.results("白色的狗，不要猫咪", hits)["results"]]
        self.assertEqual(names, ["card-1.jpg", "card-2.jpg", "card-0.jpg"])
        self.assertEqual(split_exclusions("pic-1452 -猫"), ("pic-1452", ["猫"]))
        self.assertEqual(split_exclusions("dog without cat"), ("dog", ["cat"]))
        self.assertEqual(split_exclusions("X-T5"), ("X-T5", []))

    def test_explicit_filename_and_feedback_take_precedence(self):
        self.evidence(1, "型号 JK-5612 card-0.jpg")
        hits = [self.hit(0, .41), self.hit(1, .43)]
        self.assertEqual(self.results("card-0.jpg", hits)["results"][0]["name"], "card-0.jpg")
        self.db.save_feedback(None, self.files[1]["id"], "JK-5612", "irrelevant")
        result = self.results("JK-5612", hits)
        self.assertEqual(result["visual_reranked"], 0)
        self.assertEqual(result["results"][0]["id"], self.files[0]["id"])

    def test_no_media_hits_still_checks_explicit_exclusions_in_lexical_fallback(self):
        self.evidence(0, "灰色的汽车")
        self.evidence(1, "灰色的汽车和猫")
        result = self.results("灰色 汽车 不要猫", [])
        self.assertFalse(result["multimodal"])
        self.assertEqual(result["visual_reranked"], 1)
        self.assertEqual([row["id"] for row in result["results"]], [self.files[i]["id"] for i in [0, 1]])

    def test_scope_intersection_denies_lexical_and_media_hits(self):
        self.evidence(1, "产品", "NX-4242")
        hits = [self.hit(0, .51), self.hit(1, .5)]
        resp = self.results("NX-4242", hits, file_ids=[f["id"] for f in self.files],
                            filter_sql=("f.id=?", [self.files[0]["id"]]))
        self.assertEqual([r["id"] for r in resp["results"]], [self.files[0]["id"]])
        self.assertEqual(self.media.search.call_args.args[-1], [self.files[0]["id"]])
        forced = self.results("NX-4242", hits, file_ids=[self.files[1]["id"]], filter_sql=("1=0", []))
        self.assertEqual(forced["results"], [])
        self.db.execute("UPDATE libraries SET enabled=0 WHERE id=?", (self.library["id"],))
        self.assertFalse(self.results("NX-4242", hits)["results"])

    def test_stale_metadata_or_missing_sources_never_reranked(self):
        self.db.execute("UPDATE files SET status='missing' WHERE id=?", (self.files[0]["id"],))
        hits = [self.hit(0, .61), self.hit(1, .6, mtime_ns=1), self.hit(2, .59, size=1),
                self.hit(3, .58, library_id=9001), self.hit(4, .57, kind="audio")]
        self.assertEqual(self.results("unseen topic", hits)["results"], [])

    def test_unknown_or_audio_text_cannot_disprove_a_visual_hit(self):
        self.evidence(1, "", "人物画外音中的车牌 GX-6352")
        self.db.execute("UPDATE files SET kind='video'")
        self.media.search.return_value = [self.hit(0, .48, kind="video"), self.hit(1, .46, kind="video")]
        rows = self.search.search("GX-6352", kind="video", media_first=True)["results"]
        self.assertEqual(rows[0]["id"], self.files[0]["id"])
        self.assertFalse(any("画面核对" in row["sources"] for row in rows))

    def test_indexed_copy_only_reorders_existing_authorized_prefix(self):
        source, first, copy = self.files[:3]
        self.db.execute("UPDATE files SET quick_hash=? WHERE id IN (?,?)",
                        ("9" * 32, source["id"], copy["id"]))
        hits = [self.hit(1, .97), self.hit(2, .96)]
        with patch.object(Image, "open", side_effect=AssertionError("must not open images")):
            result = self.search.visual_results(hits, "image", 1, exclude_id=source["id"])
        row, = result["results"]
        self.assertEqual(row["id"], copy["id"])
        self.assertEqual(row["score"], .96)
        self.assertIn("相同文件", row["sources"])
        hits[1]["payload"]["mtime_ns"] = 1
        self.assertEqual(self.search.visual_results(hits, "image", 1, exclude_id=source["id"])
                         ["results"][0]["id"], first["id"])
        self.assertEqual(self.search.visual_results(hits, "image", 1, [], source["id"])["results"], [])

    def test_perceptual_match_requires_color_texture_similar_size_and_close_score(self):
        source, first, match = self.files[:3]
        def order(fingerprint, width=120, score=.946):
            self.db.execute("UPDATE files SET perceptual_hash=?, width=120, height=90 WHERE id=?",
                            ("abcdefabcdefa120", source["id"]))
            self.db.execute("UPDATE files SET perceptual_hash=?, width=?, height=90 WHERE id=?",
                            (fingerprint, width, match["id"]))
            row, = self.search.visual_results([self.hit(1, .96), self.hit(2, score)], "visual", 1,
                                               exclude_id=source["id"])["results"]
            return row["id"]
        self.assertEqual(order("abcde7abcdefa121"), match["id"])
        for code in ("abcde7abcdefd12f", "000000000000a120", "invalid"):
            self.assertEqual(order(code), first["id"])
        self.assertEqual(order("abcde7abcdefa121", width=180), first["id"])
        self.assertEqual(order("abcde7abcdefa121", score=.88), first["id"])

    def test_hash_confirmation_rejects_placeholders_or_conflicting_full_hashes(self):
        source, first, other = self.files[:3]
        for quick, hashes in (("unknown", ["", ""]), ("a" * 32, ["a" * 64, "b" * 64])):
            for item, digest in zip([source, other], hashes):
                self.db.execute("UPDATE files SET quick_hash=?,content_hash=? WHERE id=?",
                                (quick, digest, item["id"]))
            row, = self.search.visual_results([self.hit(1, .96), self.hit(2, .95)], "image", 1,
                                               exclude_id=source["id"])["results"]
            self.assertEqual(row["id"], first["id"])
