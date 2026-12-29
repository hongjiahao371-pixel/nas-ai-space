"""Offline routing and OCR. The installed OCR smoke test uses independent fixtures."""
from __future__ import annotations

import base64
import io
import shutil
import subprocess
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, ImageFont

from app.config import settings
from app.services import rknn, vision_router as router
from app.services.extractors import _prepared_name, caption_upgrade_content, index_file
from app.services.local_ai import LocalAIClient


def sample() -> Image.Image:
    image = Image.new("RGB", (920, 470), "#fafbfd")
    draw = ImageDraw.Draw(image)
    for i, value in enumerate(["ZJ-1728", "NW-2864", "BC-7319", "LS-2384"]):
        y = 45 + 95*i
        draw.rectangle((12, y, 895, y + 75), fill="white", outline="#bbbbbb")
        draw.text((54, y + 21), f"PART {i+11}", fill="black", font=ImageFont.load_default(size=22))
        draw.text((534 + i * 20, y + 22), value, fill="black", font=ImageFont.load_default(size=17))
    return image


def encode(image):
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def make_cell(word, confidence=95, box=(10, 50, 100, 65)):
    return router._Cell(box, word, confidence)


class VisionRouterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = replace(settings, vision_model="test", vision_base_url="http://127.0.0.1:8080",
                           embedding_base_url="", cache_dir=self.root)
        self.ai = LocalAIClient(self.cfg)

    def test_profile_hint_survives_resize_and_no_path_components(self):
        name = _prepared_name(Path("dir/Screen_042.heif"))
        self.assertEqual(name, "Screen_042.jpg")
        self.assertEqual(router._profile(sample(), name), "screenshot")
        self.assertEqual(router._profile(sample(), "扫描001.jpg"), "document")
        self.assertEqual(router._profile(sample(), "IMG_0123.jpg"), "screenshot")
        product = Image.new("RGB", (960, 600), "white")
        ImageDraw.Draw(product).rectangle((250, 55, 730, 565), fill="navy")
        self.assertEqual(router._profile(product, "IMG_0123.jpg"), "product")
        self.assertEqual(router._profile(Image.linear_gradient("L").convert("RGB"), ""), "photo")

    def test_color_is_a_literal_pixel_answer_only_for_simple_solid_cases(self):
        im = Image.new("RGB", (256, 256), "cyan")
        with patch.object(self.ai, "_post_json") as post:
            self.assertEqual(self.ai.analyze_image(encode(im), "主色是什么？"), "青色")
            self.assertEqual(self.ai.last_vision_route()["engine"], "pixels")
            post.assert_not_called()
        self.assertFalse(router.recognize(im, question="请输出主色的 HEX").answer)
        im.putpixel((25, 25), (0, 0, 0))
        self.assertFalse(router.recognize(im, question="主色是什么？").answer)

    def test_product_description_keeps_the_scene_and_uses_the_product_prompt(self):
        image = Image.new("RGB", (740, 600), "white")
        ImageDraw.Draw(image).rectangle((210, 55, 520, 565), fill="purple")
        response = Mock()
        response.json.return_value = {"choices": [{"message": {"content": "白底上的紫色包装盒。"}}]}
        with patch.object(self.ai, "_post_json", return_value=response) as post, \
                patch.object(router, "_run_ocr") as read:
            answer = self.ai.analyze_image(encode(image), "描述图片里的包装")
            self.assertIn("紫色", answer)
            self.assertEqual(self.ai.last_vision_route()["kind"], "product")
            self.assertIn("实物和包装", post.call_args.args[1]["messages"][0]["content"])
            read.assert_not_called()

    def test_nontext_question_avoids_ocr_and_sensitive_data_stays_local(self):
        with patch.object(router, "_run_ocr") as read, patch.object(rknn, "quick_answer", return_value="猫"):
            self.assertEqual(self.ai.analyze_image(encode(sample()), "这张图的主要动物是什么？"), "猫")
            self.assertEqual(self.ai.last_vision_route()["engine"], "classifier")
            read.assert_not_called()
        self.assertNotIn("猫", str(self.ai.last_vision_route()))
        results = []
        thread = threading.Thread(target=lambda: results.append(self.ai.last_vision_route()))
        thread.start()
        thread.join()
        self.assertEqual(results, [{}])
        with self.assertRaises(ValueError):
            self.ai.analyze_image(b"invalid", "请读取商品编号")
        self.assertEqual(self.ai.last_vision_route(), {})

    def test_label_boundaries_and_ambiguity(self):
        target = make_cell("ZX-3682")
        rows = [[make_cell("PART 1"), make_cell("DN-3027")], [make_cell("PART 10"), target]]
        for query in ["PART 10 的编号", "What is the code for part 10?", "请抄录 PART10 的货号"]:
            self.assertIs(router._target(rows, query, "code"), target)
        for query in ["PART 19 的编号", "请给出编号", "PART 1 和 PART 10 的编号"]:
            self.assertIsNone(router._target(rows, query, "code"))
        self.assertIsNone(router._target(rows[:1], "未找到的项目对应的编号", "code"))
        self.assertFalse(router._field("比较编号与金额"))
        self.assertFalse(router._field("把时间转换到 UTC"))
        self.assertFalse(router._value("25:61", "time"))
        self.assertFalse(router._value("12:54 13:12", "time"))
        self.assertFalse(router._value("2026-10-01", "code"))
        self.assertEqual(router._value("型号：NX-6314", "code"), "NX-6314")

    def test_time_and_currency_without_extra_vision_request(self):
        rows = [[make_cell("金额"), make_cell("¥63.55")], [make_cell("离场"), make_cell("18:05")]]
        questions = (("提取金额，不含货币单位", "63.55"), ("只输出离场时间", "18:05"))
        with patch.object(router, "_regions", return_value=rows), patch.object(router, "_read"), \
                patch.object(router.shutil, "which", return_value="tesseract"), patch.object(self.ai, "_post_json") as post:
            for question, expected in questions:
                self.assertEqual(self.ai.analyze_image(encode(sample()), question), expected)
                self.assertEqual(self.ai.last_vision_route(),
                                 dict(kind="screenshot", engine="tesseract", focused=True, second_pass=False))
            post.assert_not_called()

    def test_unique_but_unrelated_number_is_not_a_match(self):
        sku = [[make_cell("STORE"), make_cell("ABC")],
               [make_cell("ITEM"), make_cell("Laptop")],
               [make_cell("SKU"), make_cell("65789")]]
        details = [[make_cell("MODEL"), make_cell("LC-2256")],
                   [make_cell("PRICE"), make_cell("39.50")]]
        for rows, question in ((sku, "请告诉我实付金额，没写就回答未知"),
                               (sku, "只回答订单号，没有请回复未知"),
                               (details, "请问发票编号是多少？"),
                               (details, "请只回复税额金额，若没有税额则回答未知。"),
                               ([[make_cell("MODEL: LC-2256")]], "请给出订单号"),
                               ([[make_cell("SKU"), make_cell("65789")]], "商品价格是多少？")):
            with self.subTest(question=question):
                self.assertIsNone(router._target(rows, question, router._field(question)))
        self.assertIs(router._target(details, "请读出 PRICE 对应的价格", "price"), details[1][1])

    def test_isolated_unlabeled_value_keeps_the_fast_path(self):
        for question, sample_value, expected in (("请读出单号", "NW-8426", "NW-8426"),
                                                 ("价格是多少？", "¥ 99.50", "¥ 99.50"),
                                                 ("商品金额是多少？", "129.30", "129.30"),
                                                 ("型号是什么？", "型号：ZX-2654", "ZX-2654"),
                                                 ("这上面的时间是几点？", "21:55", "21:55")):
            plan = router._answer_field(router.Plan("document"), sample().convert("L"),
                                        [[make_cell(sample_value)]], question, router._field(question))
            self.assertEqual(plan.answer, expected)
            self.assertEqual(plan.engine, "tesseract")
        self.assertFalse(router._field("这张图上的型号是什么颜色印刷的？"))
        self.assertFalse(router._field("订单号在哪里？"))

    @unittest.skipUnless(shutil.which("tesseract"), "Tesseract optional on development hosts")
    def test_installed_ocr_does_not_treat_a_sku_as_money(self):
        im = Image.new("RGB", (650, 500), "white")
        draw = ImageDraw.Draw(im)
        for i, row in enumerate((("STORE", "ABC"), ("ITEM", "Laptop"), ("SKU", "65789"))):
            for x, word in zip((32, 348), row):
                draw.text((x, 60+i*72), word, font=ImageFont.load_default(size=24), fill="black")
        plan = router.recognize(im, question="请告诉我实付金额，没写就回答未知")
        self.assertEqual(plan.engine, "vision")
        self.assertIsNone(plan.crop)
        self.assertFalse(plan.answer)

    def test_small_field_gets_only_one_recheck(self):
        rows = [[make_cell("BOX 7"), make_cell("TQ-9156", 60, (120, 50, 170, 56))]]

        def check(_image, cells, _height, english):
            self.assertTrue(english)
            self.assertEqual(len(cells), 1)
            cells[0].text, cells[0].confidence = "TQ-9156", 79

        with patch.object(router, "_read", side_effect=check) as retry:
            plan = router._answer_field(router.Plan("product"), sample().convert("L"), rows, "BOX 7 的型号", "code")
            self.assertEqual(plan.answer, "TQ-9156")
            self.assertTrue(plan.second_pass)
            self.assertTrue(plan.focused)
            retry.assert_called_once()

    def test_disagreement_invokes_vision_on_crop_without_text_injection(self):
        rows = [[make_cell("BOX 8"), make_cell("TQ-7156", 49, (120, 50, 170, 56))]]

        def check(_image, cells, height, **_kwargs):
            if len(cells) == 1:
                cells[0].text, cells[0].confidence = "TQ-7158", 65

        response = Mock()
        response.json.return_value = {"choices": [{"message": {"content": "未知"}}]}
        with patch.object(router, "_regions", return_value=rows), patch.object(router, "_read", side_effect=check) as read, \
                patch.object(router.shutil, "which", return_value="tesseract"), \
                patch.object(self.ai, "_post_json", return_value=response) as post:
            self.assertEqual(self.ai.analyze_image(encode(sample()), "请读出 BOX 8 的型号"), "未知")
            self.assertEqual(read.call_count, 2)
            self.assertTrue(self.ai.last_vision_route()["second_pass"])
            self.assertEqual(self.ai.last_vision_route()["engine"], "vision")
            data = post.call_args.args[1]["messages"][1]["content"]
            self.assertNotIn("TQ-", data[0]["text"])
            crop = base64.b64decode(data[1]["image_url"]["url"].split(",")[1])
            with Image.open(io.BytesIO(crop)) as view:
                self.assertLess(view.height, sample().height)
                self.assertFalse(view.getexif())

    def test_missing_ocr_and_timeout_fall_back_and_release_the_slot(self):
        with patch.object(router.shutil, "which", return_value=None):
            self.assertEqual(router.recognize(sample(), question="抄录").engine, "vision")
        with patch.object(router.shutil, "which", return_value="tesseract"), \
                patch.object(router.subprocess, "run", side_effect=subprocess.TimeoutExpired("tesseract", 6)) as run:
            plan = router.recognize(sample(), question="抄录")
            self.assertEqual(plan.engine, "vision")
            self.assertEqual(run.call_args.args[0][1:3], ["stdin", "stdout"])
            self.assertEqual(run.call_args.kwargs["env"]["OMP_THREAD_LIMIT"], "1")
            self.assertTrue(router._OCR_LANE.acquire(blocking=False))
            router._OCR_LANE.release()

    def test_indexing_preserves_manual_caption_and_gpu_and_npu_metadata(self):
        path = self.root / "asset.png"
        Image.new("RGB", (300, 200), "blue").save(path)
        item = {"path": str(path), "size": path.stat().st_size, "kind": "image", "extension": ".png"}
        with patch.object(rknn, "classify") as classifier, patch.object(self.ai, "caption_image") as model:
            manual = dict(item, manual_caption="人工描述", metadata_json='{"vision_route": {"kind": "solid"}}')
            indexed, _ = index_file(manual, self.cfg, self.ai)
            self.assertEqual(indexed["caption"], "人工描述")
            _, metadata, _ = caption_upgrade_content(manual, self.ai, path)
            self.assertNotIn("vision_route", metadata)
            model.assert_not_called()
            classifier.assert_not_called()
        for backend, engine in (("openvino-gpu", "gpu"), ("rknn", "npu")):
            prediction = {"backend": backend, "keywords": "sample"}
            with patch.object(rknn, "classify", return_value=prediction):
                indexed, chunks = index_file(item, self.cfg, self.ai)
            self.assertEqual(indexed["metadata"][engine + "_classification"], prediction)
            self.assertEqual(indexed["metadata"]["vision_route"]["engine"], "pixels")
            self.assertTrue(any(chunk["source_label"].startswith(engine.upper()) for chunk in chunks))

    def test_pdf_and_screenshot_keep_rows_and_suppress_unrelated_visual_calls(self):
        path = self.root / "screenshot.png"
        sample().save(path)
        rows = [[make_cell("SIZE"), make_cell("61.25")], [make_cell("STYLE"), make_cell("BC-334")],
                [make_cell("TIME"), make_cell("09:25")]]
        with patch.object(router, "_regions", return_value=rows), patch.object(router, "_read"), \
                patch.object(router.shutil, "which", return_value="tesseract"), patch.object(self.ai, "_post_json") as post:
            self.assertIn("SIZE  61.25\nSTYLE  BC-334\nTIME  09:25", self.ai.ocr_document_page(path, 1))
            self.assertIn("STYLE  BC-334", self.ai.caption_image(path))
            post.assert_not_called()

    @unittest.skipUnless(shutil.which("tesseract"), "Tesseract is optional on development hosts")
    def test_installed_local_ocr_finds_nonfixed_row_and_rejects_missing_label(self):
        langs = subprocess.run(["tesseract", "--list-langs"], capture_output=True, timeout=6).stdout.splitlines()
        if b"eng" not in langs:
            self.skipTest("English OCR data is not installed")
        page = sample()
        hit = router.recognize(page, question="请读出 PART 13 的编号")
        self.assertEqual(hit.answer, "BC-7319")
        self.assertTrue(hit.focused)
        miss = router.recognize(page, question="请读出 PART 98 的编号")
        self.assertEqual(miss.engine, "vision")
        self.assertFalse(miss.focused)
        self.assertFalse(miss.answer)
