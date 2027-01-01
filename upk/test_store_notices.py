import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

with patch.object(sys, 'path', [str(Path(__file__).resolve().parent), *sys.path]):
    from store import notices, notices_audit


class NoticesTest(unittest.TestCase):
    def test_both_architectures_include_same_text_and_correct_binaries(self):
        results = []
        for arch in notices.ARCHES:
            files = dict(notices.payload(arch))
            meta = json.loads(files.pop(notices.DEST + 'manifest.json'))
            self.assertEqual(meta['architecture'], arch)
            self.assertEqual(len(files), 11)
            for path, data in files.items():
                self.assertEqual(path, notices.DEST + Path(path).name)
                self.assertEqual(hashlib.sha256(data).hexdigest(), meta['notice_sha256'][Path(path).name])
            self.assertEqual(set(meta['overlay_packages']), notices.OCR_PACKAGES)
            self.assertEqual(meta['model_files']['weights/' + notices.PROJECTOR]['license'], 'NOASSERTION')
            self.assertIn('visual_projector_redistribution', meta['pending_reviews'])
            self.assertIn('corresponding_source_delivery', meta['pending_reviews'])
            self.assertEqual(len(meta['model_files']), 16)
            results.append((files, meta))
        self.assertEqual(results[0][0], results[1][0])
        for name in ('base_images', 'qdrant', 'llama_cpp'):
            self.assertNotEqual(results[0][1][name], results[1][1][name])

    def test_unreviewed_inputs_fail(self):
        for arch, hardware in [('amd64', True), ('mips', False)]:
            with self.assertRaises(ValueError):
                dict(notices.payload(arch, hardware=hardware))
        for table in (notices.LICENSES, notices.INPUTS):
            key = next(iter(table))
            change = (key, '0' * 64) if table is notices.LICENSES else '0' * 64
            with patch.dict(table, {key: change}), self.assertRaisesRegex(ValueError, 'review changed'):
                dict(notices.payload('amd64'))

    def test_outside_files_cannot_be_bundled(self):
        with tempfile.TemporaryDirectory() as d, patch.object(notices, 'ROOT', Path(d).resolve()):
            (Path(d) / 'link').symlink_to(Path(__file__).resolve())
            with self.assertRaises(ValueError):
                notices._read('link')
            with self.assertRaises(ValueError):
                notices._read('missing')

    def test_corresponding_sources_and_face_models_match_tree(self):
        for resource, expected in notices_audit.SOURCE_ARCHIVES.items():
            source = resource.removeprefix('app/').replace('usr/local/share/nas-ai-space/', 'third_party/')
            with (notices.ROOT / source).open('rb') as f:
                self.assertEqual(notices_audit._sha(f), expected)
        for name, (_, digest, _) in notices.FACES.items():
            with (notices.ROOT / 'models' / name).open('rb') as f:
                self.assertEqual(notices_audit._sha(f), digest)

    def test_layer_scan_checks_previous_and_new_copies(self):
        audit = notices_audit.Inventory('arm64')
        file = notices.DEST + 'LICENSE'
        data = dict(notices.payload('arm64'))[file]
        audit.entry('app', file, io.BytesIO(b'x'), 1)
        audit.entry('app', file, io.BytesIO(data), len(data))
        audit.entry('app', 'opt/rknn/labels.txt', io.BytesIO(), 0)
        audit.entry('app', 'extra.onnx', io.BytesIO(), 0)
        issues = audit.result()['errors']
        self.assertIn('digest mismatch: ' + file, issues)
        self.assertIn('unlisted artifact: extra.onnx', issues)
        self.assertIn('hardware component: opt/rknn', issues)
        self.assertIn('missing: offline.zip', issues)

    def test_runtime_archive_must_match_architecture(self):
        audit = notices_audit.Inventory('arm64')
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as z:
            z.writestr('llama-b11480-bin-ubuntu-x64.tar.gz', b'wrong')
        data.seek(0)
        with self.assertRaisesRegex(ValueError, 'bad runtime'):
            audit.entry('models', 'offline.zip', data, len(data.getvalue()))

    def test_source_version_does_not_inherit_binary_suffix(self):
        packages = (b'Package: tool\nStatus: install ok installed\nSource: toolset (1:2.0)\n'
                    b'Version: 1:2.0+b3\n\nPackage: ignored\nStatus: deinstall ok config-files\n')
        row, = notices_audit._packages(packages, ubuntu=False)
        self.assertEqual(row['source_version'], '1:2.0')
        self.assertEqual(row['version'], '1:2.0+b3')
        self.assertTrue(row['lookup'].endswith('/toolset/1%3A2.0'))


if __name__ == '__main__':
    unittest.main()
