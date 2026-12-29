import contextlib
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


evaluate = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/evaluate-quality.py"))


class QualityEvaluationTests(unittest.TestCase):
    @staticmethod
    def client(*names):
        return Mock(request=Mock(return_value=({"results": [{"name": n} for n in names]}, .005)))

    def test_unlabelled_or_conflicting_search_is_not_a_hit(self):
        client = self.client("unrelated.jpg")
        cases = [{"query": "test", **options} for options in (
            {}, {"expected_any": "not-a-list"}, {"expected_any": [None, " ", ""]},
            {"expected_any": ["a"], "expect_empty": True}, {"forbidden_top1": ["other.jpg"]},
        )]
        reports, times = evaluate["evaluate_search"](client, cases)
        client.request.assert_not_called()
        self.assertEqual(times, [])
        for r in reports:
            self.assertTrue(r["invalid_labels"])
            self.assertFalse(r["passed"])
            self.assertIsNone(r["rank"])
            self.assertEqual(r["reciprocal_rank"], 0)

    def test_top5_is_independent_of_top_k_and_exact_matches_have_boundaries(self):
        client = self.client("aa-110.jpg", "copy-aa-11.jpg", "aa-11.jpg")
        row, = evaluate["evaluate_search"](client, [{
            "query": "aa-11", "expected_exact": ["AA-11.jpg"], "top_k": 1, "limit": 1,
            "forbidden_top1": ["110"], "media_first": True,
        }])[0]
        self.assertFalse(row["passed"])
        self.assertTrue(row["forbidden_top1_hit"])
        self.assertEqual((row["hit_at_1"], row["hit_at_5"], row["recall_at_k"]), (0, 1, 0))
        self.assertIn("limit=5", client.request.call_args.args[1])
        self.assertIn("media_first=true", client.request.call_args.args[1])

    def test_negative_never_grants_a_positive_rank(self):
        for client, expected in ((self.client(), True), (self.client("unexpected"), False)):
            row, = evaluate["evaluate_search"](client, [{"query": "absent", "expect_empty": True}])[0]
            self.assertEqual(row["passed"], expected)
            self.assertNotEqual(row["false_positive"], expected)
            self.assertIsNone(row["rank"])
            self.assertEqual(row["recall_at_k"], 0)

    def test_unlabelled_answer_is_not_grounded(self):
        client = Mock(request=Mock(return_value=({"sources": [{"name": "x"}], "answer": "yes [1]"}, .01)))
        report, = evaluate["evaluate_ask"](client, [{"question": "yes?"}])[0]
        self.assertFalse(report["passed"])
        self.assertFalse(report["source_hit"])
        self.assertTrue(report["invalid_labels"])

    def run_quality(self, cases, responses):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cases.json"
            path.write_text(json.dumps(cases), encoding="utf-8")
            output = io.StringIO()
            with patch.dict(os.environ, NAS_AI_API_TOKEN="local-mock"), \
                    patch.object(sys, "argv", ["quality", str(path)]), \
                    contextlib.redirect_stdout(output), \
                    patch.object(evaluate["Client"], "request", side_effect=responses):
                result = evaluate["main"]()
        report = json.loads(output.getvalue())
        self.assertEqual(result, int(not report["accepted"]))
        return report

    def test_separate_denominators_and_invalid_label_release_gate(self):
        cases = {"thresholds": {"min_pass_rate": 0}, "search": [
            {"query": "a", "expected_any": ["cat"]},
            {"query": "b", "expect_empty": True},
        ]}
        hits = [({"results": [{"name": "cat.jpg"}]}, .014), ({"results": []}, .004)]
        result = self.run_quality(cases, hits)
        self.assertTrue(result["accepted"])
        summary = result["summary"]
        for key in ("positive_queries", "negative_queries", "search_hit_at_1", "search_hit_at_5", "search_mrr"):
            self.assertEqual(summary[key], 1)
        self.assertEqual(summary["false_positives"], 0)
        self.assertIsNone(summary["ask_pass_rate"])
        cases["search"].append({"query": "unlabelled"})
        result = self.run_quality(cases, hits)
        self.assertFalse(result["accepted"])
        self.assertEqual(result["summary"]["invalid_labels"], 1)
        self.assertFalse(self.run_quality({}, [])["accepted"])
