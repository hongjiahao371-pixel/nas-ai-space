import codecs
import tempfile
import unittest
from pathlib import Path

from app.services.document_preview import MAX_TEXT_BYTES, document_preview, supports_document_preview
from app.services.scanner import file_kind, file_mime


class SourcePreviewTests(unittest.TestCase):
    def test_ts_classification_and_partial_unicode_character(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sample.ts"
            for source in (b"", b"export const count = 2;",
                           "// 开场字幕".encode("utf-16"), b"x" * 8191 + "中".encode()):
                with self.subTest(prefix=source[:10]):
                    path.write_bytes(source)
                    self.assertEqual(file_kind(".ts", path), "document")
                    self.assertEqual(file_mime(path, "document"), "text/plain")
            path.write_bytes((b"\x47\x40\x00\x10" + b"\xff" * 184) * 6)
            self.assertEqual(file_kind(".ts", path), "video")
            self.assertEqual(file_mime(path, "video"), "video/mp2t")
            self.assertFalse(supports_document_preview(path, "video"))
            self.assertTrue(supports_document_preview(path, "document"))
            self.assertEqual(file_kind(".ts"), "video")

    def test_bounded_preview_preserves_chinese_at_byte_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sample.srt"
            text = "开场" + "x" * (MAX_TEXT_BYTES - 7)
            path.write_bytes((text + "画面").encode())
            preview = document_preview(path)
            self.assertTrue(preview["truncated"])
            self.assertEqual(preview["sections"][0]["text"], text)
            for encoding, bom in (("utf-16-be", codecs.BOM_UTF16_BE), ("utf-16-le", codecs.BOM_UTF16_LE)):
                with self.subTest(encoding=encoding):
                    path.write_bytes(bom + "字幕".encode(encoding))
                    self.assertEqual(document_preview(path)["sections"][0]["text"], "字幕")
