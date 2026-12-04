import hashlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile
from unittest.mock import patch

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import FloatObject, NameObject, RectangleObject
from reportlab.pdfgen.canvas import Canvas

from app.services.share_watermarks import WatermarkCopy, render_watermark


@unittest.skipUnless(shutil.which("pdftoppm"), "Poppler required")
class WatermarkPdfTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "proof.pdf"
        stream = io.BytesIO()
        canvas = Canvas(stream, pagesize=(180, 240))
        for text in ("First page", "Second page"):
            canvas.drawString(20, 100, text)
            canvas.showPage()
        canvas.save()
        writer = PdfWriter()
        for page in PdfReader(stream).pages:
            writer.add_page(page)
        page = writer.pages[1]
        page.cropbox = RectangleObject((10, 20, 160, 220))
        page.rotate(90)
        page[NameObject("/UserUnit")] = FloatObject(1.5)
        writer.add_attachment("team.txt", b"Internal note")
        writer.write(self.source)

    def request(self, kind):
        ext = ".zip" if kind == "pdf_pages" else ".pdf"
        return WatermarkCopy(self.source, self.root / ("marked" + ext), kind, "REVIEW", "key", "", "tl", 40)

    def test_download_and_view_only_contain_the_same_visible_pages(self):
        original = hashlib.sha256(self.source.read_bytes()).digest()
        download = self.request("native_pdf")
        review = self.request("pdf_pages")
        render_watermark(download)
        render_watermark(review)
        with download.destination.open("rb") as stream, ZipFile(review.destination) as pages:
            pdf = PdfReader(stream)
            self.assertEqual(len(pdf.pages), 2)
            self.assertFalse(pdf.attachments)
            self.assertEqual(pages.namelist(), ["1.jpg", "2.jpg"])
            for idx, size in enumerate([(180, 240), (300, 225)]):
                page = pdf.pages[idx]
                self.assertEqual((page.mediabox.width, page.mediabox.height), size)
                self.assertFalse(page.extract_text())
                resources = list(page["/Resources"]["/XObject"].values())
                self.assertEqual(len(resources), 1)
                jpeg = pages.read(f"{idx + 1}.jpg")
                self.assertEqual(jpeg, resources[0].get_object().get_data())
                with Image.open(io.BytesIO(jpeg)) as image:
                    self.assertEqual(image.size, (size[0] * 2, size[1] * 2))
                    self.assertLess(max(image.getpixel((14, 14))), 150)
                    self.assertGreater(min(image.getpixel((image.width - 14, 14))), 230)
        self.assertEqual(original, hashlib.sha256(self.source.read_bytes()).digest())

    def test_view_only_ticket_returns_one_marked_image(self):
        from app.main import workspace_media
        from fastapi import HTTPException

        copy = self.request("pdf_pages")
        render_watermark(copy)
        entry = (str(copy.destination), "image/jpeg", "proof.pdf", 0, False, "", 1, 1, "", False, None, 2)
        with patch("app.main._workspace_media_entry", return_value=(entry, {})), ZipFile(copy.destination) as archive:
            for number in (1, 2):
                response = workspace_media("test", page=number)
                self.assertEqual(response.media_type, "image/jpeg")
                self.assertEqual(response.body, archive.read(f"{number}.jpg"))
            for number in (0, 3):
                with self.assertRaises(HTTPException) as rejected:
                    workspace_media("test", page=number)
                self.assertEqual(rejected.exception.status_code, 404)

    def test_cancelled_render_is_retryable(self):
        copy = self.request("pdf_pages")
        with self.assertRaises(InterruptedError):
            render_watermark(copy, lambda: any(self.root.glob(".work-*/raster.png")))
        self.assertFalse(copy.destination.exists())
        self.assertFalse(list(self.root.glob(".work-*")))
        render_watermark(copy)
        with ZipFile(copy.destination) as archive:
            self.assertEqual(archive.namelist(), ["1.jpg", "2.jpg"])

    def test_empty_and_encrypted_inputs_leave_no_partial_copy(self):
        for encrypted in (False, True):
            writer = PdfWriter()
            if encrypted:
                writer.add_blank_page(width=100, height=100)
                writer.encrypt("test-only")
            writer.write(self.source)
            for kind in ("pdf_pages", "native_pdf"):
                with self.subTest(kind=kind, encrypted=encrypted):
                    copy = self.request(kind)
                    with self.assertRaises(ValueError):
                        render_watermark(copy)
                    self.assertFalse(copy.destination.exists())
