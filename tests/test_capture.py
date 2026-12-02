import io
import json
import zipfile
from pathlib import Path
import tempfile
import unittest
from urllib.parse import quote


class CaptureValidationTests(unittest.TestCase):
    def test_capture_installers_include_the_queue_for_the_popup_and_background(self):
        from app.main import download_capture_extension

        for browser in ("chromium", "firefox"):
            with self.subTest(browser=browser):
                prefix = "nas-ai-space-clipper/" if browser == "chromium" else ""
                package = download_capture_extension(browser)
                with zipfile.ZipFile(io.BytesIO(package.body)) as archive:
                    def content(name):
                        return archive.read(prefix + name).decode()

                    manifest = json.loads(content("manifest.json"))
                    self.assertNotIn("host_permissions", manifest)
                    popup = content(manifest["action"]["default_popup"])
                    self.assertLess(popup.index('src="shared.js"'), popup.index('src="upload-queue.js"'))
                    self.assertLess(popup.index('src="upload-queue.js"'), popup.index('src="clipper.js"'))
                    self.assertIn("NASUploadQueue", content("upload-queue.js"))
                    background = manifest["background"]
                    if browser == "firefox":
                        self.assertEqual(background["scripts"], ["shared.js", "upload-queue.js", "worker.js"])
                    else:
                        self.assertIn("importScripts('shared.js', 'upload-queue.js')", content(background["service_worker"]))

    def test_metadata_normalizes_tags_and_rejects_oversized_or_invalid_targets(self):
        from app.services.capture import capture_metadata
        tags, folder = capture_metadata({'x-capture-tags':quote(json.dumps(['  产品  摄影 ', 'Light', 'light'])), 'x-capture-folder':'42'})
        self.assertEqual(tags, ['产品 摄影', 'Light']);self.assertEqual(folder,42)
        for payload in [{'x-capture-tags':'{}'}, {'x-capture-tags':'[42]'}, {'x-capture-tags':json.dumps(['x']*21)},
                        {'x-capture-tags':json.dumps(['x'*41])}, {'x-capture-folder':'-1'}, {'x-capture-folder':'1.5'}]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):capture_metadata(payload)

    def test_standalone_svg_keeps_original_and_rejects_active_or_external_content(self):
        from app.services.capture import validate_capture_svg
        original=b'<svg xmlns="http://www.w3.org/2000/svg" width="60" height="40"><rect width="60" height="40" fill="red"/></svg>'
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'image.svg';path.write_bytes(original);validate_capture_svg(path)
            self.assertEqual(path.read_bytes(),original)
            self.assertEqual(list(Path(directory).iterdir()),[path])
            for body in ['<script>alert(1)</script>', '<image href="file:///etc/passwd"/>',
                         '<rect onload="alert(1)"/>', '<style>rect{fill:url(https://example.com/x)}</style>',
                         '<foreignObject><div>page</div></foreignObject>', '<animate attributeName="href" to="https://example.com"/>',
                         '<?xml-stylesheet href="https://example.com/style.xsl"?>',
                         '<image href="data:image/png;base64,PHN2Zy8+"/>',
                         '<image href="DATA:image/png;base64,PHN2Zy8+"/>']:
                path.write_text('<svg xmlns="http://www.w3.org/2000/svg">'+body+'</svg>')
                with self.subTest(body=body), self.assertRaises(ValueError):validate_capture_svg(path)
