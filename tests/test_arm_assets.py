"""Tiny, fully offline ARM asset verification fixtures."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile


REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("arm_assets", REPO / "scripts/prepare-arm-models.py")
arm = importlib.util.module_from_spec(SPEC)
with patch.object(sys, "path", [str(REPO / "scripts"), *sys.path]):
    SPEC.loader.exec_module(arm)


def checksum(data):
    return hashlib.sha256(data).hexdigest()


class AssetsTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.runtime = Path(root.name)
        self.weights = self.runtime / "weights"
        self.whisper = self.runtime / "whisper"
        self.weights.mkdir()
        self.whisper.mkdir()
        for name in ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt"):
            (self.whisper / name).write_bytes(b"{}" if name.endswith(".json") else b"speech")
        qwen = {}
        for name in arm.QWEN:
            body = b"GGUF" + name.encode()
            (self.weights / name).write_bytes(body)
            qwen[name] = checksum(body)
        self.assets = arm.assets("arm64")
        self.files = {}
        for item in self.assets:
            data = item["name"].encode()
            item.update(size=len(data), sha256=checksum(data))
            self.files[item["name"]] = data
        self.first, self.second = [self.weights / name for name in self.files if name.endswith(".gguf")]
        self.archive()
        for mocked in (patch.object(arm, "QWEN", qwen), patch.object(arm, "assets", return_value=self.assets)):
            mocked.start()
            self.addCleanup(mocked.stop)

    def archive(self):
        with zipfile.ZipFile(self.runtime / "offline.zip", "w") as bundle:
            for name, data in self.files.items():
                bundle.writestr(name, data)

    def test_installs_only_weights_then_verifies_in_place(self):
        with patch("urllib.request.urlopen") as network:
            report = arm.prepare(self.runtime)
            self.assertEqual(set(report["installed"]), {self.first.name, self.second.name})
            self.assertEqual(report["whisper_sha256"]["model.bin"], checksum(b"speech"))
            self.assertEqual(set(report["zip_verified"]), set(self.files))
            before = {p: (p.stat().st_ino, p.stat().st_mtime_ns) for p in self.weights.iterdir()}
            self.assertEqual(len(before), 6)
            self.assertEqual(arm.prepare(self.runtime)["installed"], [])
            self.assertEqual(before, {p: (p.stat().st_ino, p.stat().st_mtime_ns) for p in self.weights.iterdir()})
            network.assert_not_called()
        self.second.unlink()
        self.assertEqual(arm.prepare(self.runtime)["installed"], [self.second.name])
        self.assertEqual(self.second.read_bytes(), self.files[self.second.name])
        self.assertEqual(self.first.stat().st_ino, before[self.first][0])

    def test_same_size_corruption_in_any_member_leaves_nothing_staged(self):
        for name, original in self.files.items():
            with self.subTest(member=name):
                self.files[name] = b"?" * len(original)
                self.archive()
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    arm.prepare(self.runtime)
                self.assertEqual({p.name for p in self.weights.iterdir()}, set(arm.QWEN))
                self.files[name] = original

    def test_does_not_clobber_mismatched_or_concurrently_created_files(self):
        self.second.write_bytes(b"?" * len(self.files[self.second.name]))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            arm.prepare(self.runtime)
        self.assertFalse(self.first.exists())
        self.assertEqual(self.second.read_bytes(), b"?" * len(self.files[self.second.name]))
        self.second.unlink()
        link = os.link

        def concurrent_create(source, target):
            target.write_bytes(b"locally managed")
            link(source, target)

        with patch.object(arm.os, "link", side_effect=concurrent_create), self.assertRaises(ValueError):
            arm.prepare(self.runtime)
        self.assertEqual(self.first.read_bytes(), b"locally managed")
        self.assertFalse(self.second.exists())

    def test_symlink_extra_zip_entry_and_traversal_are_rejected(self):
        self.first.symlink_to(self.runtime / "outside")
        with self.assertRaises(ValueError):
            arm.prepare(self.runtime)
        self.assertFalse((self.runtime / "outside").exists())
        self.first.unlink()
        self.files["../unexpected"] = b"unexpected"
        self.archive()
        with self.assertRaises(ValueError):
            arm.prepare(self.runtime)
        self.assertFalse((self.runtime / "unexpected").exists())
        self.assertFalse(self.first.exists())

    def test_requires_whisper_and_all_four_pinned_qwen_files(self):
        (self.whisper / "vocabulary.txt").unlink()
        with self.assertRaisesRegex(ValueError, "vocabulary"):
            arm.prepare(self.runtime)
        (self.whisper / "vocabulary.json").write_text("[]")
        (self.whisper / "tokenizer.json").write_text("broken")
        with self.assertRaisesRegex(ValueError, "tokenizer"):
            arm.prepare(self.runtime)
        (self.whisper / "tokenizer.json").write_text("{}")
        for name in arm.QWEN:
            with self.subTest(weight=name):
                path = self.weights / name
                original = path.read_bytes()
                path.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    arm.prepare(self.runtime)
                self.assertEqual(path.read_bytes(), b"changed")
                self.assertFalse(self.first.exists())
                path.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
