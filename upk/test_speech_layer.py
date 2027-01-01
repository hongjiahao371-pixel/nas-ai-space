from pathlib import Path
import base64
import csv
import hashlib
import io
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from upk.store import speech_layer as layer


class SpeechPackaging(unittest.TestCase):
    ORIGINAL = b"import av\n"

    def make_layer(self, root, *, libs=True):
        path = root / "layer.tar"
        files = {
            layer.ROOT + "av/__init__.py": b"old",
            layer.ROOT + "av-18.0.0.dist-info/METADATA": b"Name: av",
            layer.MODULE: self.ORIGINAL,
            layer.META: b"Name: faster-whisper\nRequires-Dist: av>=11\nRequires-Dist: numpy\n",
            layer.RECORD: b"faster_whisper/audio.py,,\nfaster_whisper-1.2.1.dist-info/METADATA,,\n",
            layer.ROOT + "faster_whisper-1.2.1.dist-info/LICENSE": b"original notice",
            layer.ROOT + "faster_whisper/__pycache__/audio.cpython-311.pyc": b"old bytecode",
        }
        if libs:
            files[layer.ROOT + "av.libs/libavcodec.so"] = b"old codec"
        with tarfile.open(path, "w") as tar:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return path

    def test_files_removed_in_original_layer(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(layer, "ORIGINAL", hashlib.sha256(self.ORIGINAL).hexdigest()):
            path = self.make_layer(Path(tmp))
            with tarfile.open(layer.filter_layer(path)) as tar:
                names = tar.getnames()
                self.assertFalse(any(layer.is_pyav(name) or name.endswith(".pyc") for name in names))
                self.assertEqual(tar.extractfile(layer.MODULE).read(), layer.LOCAL.read_bytes())
                meta = tar.extractfile(layer.META).read()
                self.assertNotIn(b"av>=", meta)
                self.assertIn(b"Requires-Dist: numpy", meta)
                self.assertEqual(tar.extractfile(next(n for n in names if n.endswith("/LICENSE"))).read(), b"original notice")
                record = tar.extractfile(layer.RECORD).read().decode()
                for name, checksum, size in csv.reader(io.StringIO(record)):
                    data = tar.extractfile(layer.ROOT + name).read()
                    self.assertEqual(int(size), len(data))
                    self.assertEqual(checksum, "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("="))

    def test_changed_input_needs_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "Unrecognized"):
                layer.filter_layer(self.make_layer(Path(tmp)))
            with patch.object(layer, "ORIGINAL", hashlib.sha256(self.ORIGINAL).hexdigest()):
                with self.assertRaisesRegex(ValueError, "Unexpected speech"):
                    layer.filter_layer(self.make_layer(Path(tmp), libs=False))
