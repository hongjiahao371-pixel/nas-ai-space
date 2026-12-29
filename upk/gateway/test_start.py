"""Run with python3 -B -m unittest discover -s upk/gateway."""
import hashlib
import io
import json
from pathlib import Path
import runpy
import shutil
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile


REPO = Path(__file__).resolve().parents[2]
load = runpy.run_path(str(Path(__file__).with_name("start.py")))["prepare_runtime"]


class OfflineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copyfile(REPO / "docker/prepare-multimodal.py", self.root / "prepare.py")
        self.manifest = json.loads((REPO / "deploy/embeddinggemma2-manifest.json").read_bytes())
        self.zip = self.root / "offline.zip"

    def build(self, arch, machine, extra=False, **overrides):
        header = b"\x7fELF\x02\x01" + bytes(12) + machine.to_bytes(2, "little")
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w:gz") as tar:
            item = tarfile.TarInfo("runtime/llama-server")
            item.size = len(header)
            tar.addfile(item, io.BytesIO(header))
        payload = output.getvalue()
        spec = self.manifest["runtimes"][arch]
        spec["sha256"] = hashlib.sha256(payload).hexdigest()
        if "size" in spec:
            spec["size"] = len(payload)
        spec.update(overrides)
        (self.root / "manifest.json").write_text(json.dumps(self.manifest))
        with zipfile.ZipFile(self.zip, "w") as bundle:
            bundle.writestr(spec["url"].rsplit("/", 1)[-1], payload)
            if extra:
                bundle.writestr("weights/model.gguf", b"duplicate")

    def launch(self, cpu):
        with patch("platform.machine", return_value=cpu), patch(
            "urllib.request.urlopen", side_effect=AssertionError("Network attempted")
        ):
            return load(self.root, self.zip, self.root)

    def test_both_native_architectures(self):
        for arch, cpu, machine in [("arm64", "aarch64", 183), ("amd64", "x86_64", 62)]:
            with self.subTest(arch=arch):
                self.build(arch, machine)
                target = self.launch(cpu)
                self.assertTrue((target / "llama-server").is_file())
                self.assertFalse(list(self.root.glob("*.tar.gz")))

    def test_rejects_wrong_bundle_or_extra_assets(self):
        self.build("amd64", 62)
        with self.assertRaisesRegex(ValueError, "Expected only"):
            self.launch("aarch64")
        self.build("arm64", 183, extra=True)
        with self.assertRaisesRegex(ValueError, "Expected only"):
            self.launch("aarch64")

    def test_verifies_size_digest_and_native_executable(self):
        self.build("arm64", 183, size=1)
        with self.assertRaisesRegex(ValueError, "size"):
            self.launch("aarch64")
        self.build("amd64", 62, sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "digest"):
            self.launch("x86_64")
        self.assertFalse(list(self.root.glob("runtime-*")))
        self.build("amd64", 183)
        with self.assertRaisesRegex(ValueError, "amd64"):
            self.launch("x86_64")
