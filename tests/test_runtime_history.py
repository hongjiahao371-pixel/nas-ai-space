import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.services import runtime_history


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = SimpleNamespace(data_dir=Path(tmp.name))
        self.database = Mock()
        self.database.fetchall.return_value = [{"status": "pending", "n": 3}]
        self.history = runtime_history.RuntimeHistory(self.settings, self.database)
        self.start = self.history.started

    def test_io_pressure_distinguishes_zero_from_missing_or_invalid(self):
        for value, expected in (("0.00", 0), ("74.91", 7491), ("101", None), ("NaN", None)):
            sample = f"some avg10=1.00 avg60={value} total=80\nfull avg60=25.20"
            with patch.object(Path, "read_text", return_value=sample):
                self.assertEqual(runtime_history._io_wait(), expected)
        with patch.object(Path, "read_text", side_effect=FileNotFoundError):
            self.assertIsNone(runtime_history._io_wait())

    def test_seven_days_restart_and_no_write_on_read(self):
        self.assertEqual(self.history.report()["samples"], [])
        self.assertFalse(self.history.path.exists())
        for i in range(174):
            with patch("time.time", return_value=self.start + 3600*i):
                self.history.record()
        with patch("time.time", return_value=self.start + 3600*173):
            self.history.record()
            self.assertEqual(len(self.history.report()["samples"]), 168)
            restarted = runtime_history.RuntimeHistory(self.settings, self.database)
            restarted.record()
            rows = restarted.report()["samples"]
            self.assertEqual(len(rows), 168)
            self.assertEqual(rows[-1]["pending"], 3)
            self.assertNotEqual(rows[-1]["started"], rows[-2]["started"])
        with patch("time.time", return_value=self.start + 3600*342):
            self.assertFalse(self.history.report()["samples"])

    def test_corrupt_and_untrusted_entries_never_returned(self):
        path = self.history.path
        for text in ("{bad", "[]" + " " * runtime_history.LIMIT, "null", '[["bad"]]'):
            path.write_text(text)
            self.assertFalse(self.history.report()["samples"])
        row = self.history.current()
        path.write_text(json.dumps([dict(row, path="private"), dict(row, rss="secret"),
                                    dict(row, free=-1), dict(row, io_wait="secret"), row]))
        self.assertEqual(self.history.report()["samples"], [row])
        self.history.record()
        self.assertNotIn("private", path.read_text())
        self.assertNotIn("secret", path.read_text())

    def test_disk_failure_does_not_break_later_sampling(self):
        self.history.record()
        previous = self.history.path.read_bytes()
        with patch("os.replace", side_effect=OSError("full")), self.assertLogs(runtime_history.logger, "WARNING"):
            self.history.record()
        self.assertTrue(self.history.report()["history_unavailable"])
        self.assertEqual(self.history.path.read_bytes(), previous)
        self.history.record()
        self.assertFalse(self.history.report()["history_unavailable"])
        self.assertEqual(list(self.history.path.parent.iterdir()), [self.history.path])
