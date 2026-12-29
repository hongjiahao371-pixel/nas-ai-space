"""Optional offline classification on a Rockchip NPU or Intel GPU.

Decode the original only in the normal Pillow pipeline. A short-lived worker
gets 224x224 RGB pixels, never the original filename or user metadata.
"""
import io
import re
import json
import logging
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import threading
import time

from app.services import intel_classifier
from PIL import Image, ImageOps

logger = logging.getLogger("uvicorn.error")
_gate = threading.Lock()
_retry_at = 0.0
_EVENT = {"completed": 0, "failed": 0, "last_inference_ms": None}


def configured() -> bool:
    return intel_classifier.available() or (os.environ.get("NAS_AI_RKNN", "off").lower() in {"auto", "on", "true", "1"}
            and platform.machine().lower() in {"arm64", "aarch64"}
            and all(Path(path).is_file() for path in (
                "/opt/lib/librknnrt.so", "/opt/rknn/mobilenet_v1.rknn", "/opt/rknn/labels.txt")))


def status() -> dict:
    return dict(_EVENT, configured=configured(), cooling_down=time.monotonic() < _retry_at)


def category(index: int) -> str:
    for first, last, name in (
        (1, 7, "鱼类"), (8, 25, "鸟类"), (81, 101, "鸟类"), (152, 269, "狗 犬"),
        (282, 286, "猫"), (390, 398, "鱼类"),
    ):
        if first <= index <= last:
            return name
    return {389: "大熊猫", 415: "背包", 437: "旅行车", 441: "啤酒瓶", 488: "手机",
            505: "咖啡杯", 509: "键盘", 529: "电话", 532: "电子表", 560: "折叠椅",
            621: "笔记本电脑", 651: "麦克风", 672: "山地自行车", 674: "鼠标",
            721: "药瓶", 733: "相机", 743: "打印机", 752: "赛车", 760: "相机", 766: "摇椅",
            771: "跑鞋", 780: "校车", 818: "跑车", 827: "秒表", 830: "有轨电车",
            837: "太阳镜", 838: "太阳镜", 852: "电视机", 899: "水瓶", 908: "葡萄酒瓶",
            853: "网球", 935: "热狗", 955: "香蕉", 981: "火山"}.get(index, "")


def label_text(item: dict) -> str:
    index = item["class_id"]
    extra = {156: "西施犬", 208: "金毛", 209: "拉布拉多"}.get(index, "")
    return " ".join(filter(None, [category(index), extra, item["label"]]))


def _run(rgb: bytes) -> dict:
    if intel_classifier.available():
        item = intel_classifier.predict(rgb)
        expected = "openvino-gpu"
    else:
        expected = "rknn"
        worker = Path(__file__).with_name("rknn_worker.py")
        result = subprocess.run([sys.executable, "-I", "-B", str(worker)], input=rgb,
                                capture_output=True, timeout=8, check=True)
        item = json.loads(result.stdout.splitlines()[-1])
    if (item["backend"] != expected or not 0 <= item["class_id"] <= 1000
            or not 0 <= item["confidence"] <= 1 or not math.isfinite(item["inference_ms"])
            or not 0 <= item.get("family_confidence", 0) <= 1
            or not isinstance(item["label"], str)):
        raise ValueError("Unexpected classifier output")
    return item


def _predict(path, *, coarse=False, center=False) -> dict | None:
    global _retry_at
    if not configured() or time.monotonic() < _retry_at:
        return None
    try:
        with Image.open(path) as image:
            image.draft("RGB", (224, 224))
            image.thumbnail((448, 448), Image.Resampling.BILINEAR)
            src = ImageOps.exif_transpose(image).convert("RGB")
            if center:
                src = ImageOps.fit(src, (224, 224), method=Image.Resampling.BILINEAR, bleed=.06)
            rgb = src.resize((224, 224), Image.Resampling.BILINEAR).tobytes()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    with _gate:
        if time.monotonic() < _retry_at:
            return None
        try:
            item = _run(rgb)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError) as exc:
            _retry_at = time.monotonic() + 60
            _EVENT["failed"] += 1
            logger.warning("image_classify status=fallback reason=%s", type(exc).__name__)
            return None
        _EVENT["completed"] += 1
        _EVENT["last_inference_ms"] = item["inference_ms"]
        _EVENT["last_backend"] = item["backend"]
        _EVENT["device"] = item.get("device", "Rockchip NPU")
        logger.info("image_classify backend=%s status=ok inference_ms=%s", item["backend"], item["inference_ms"])
        if not item["class_id"] or (not coarse and item["confidence"] < .55):
            return None
        item["keywords"] = label_text(item)
        return item


def classify(path: Path) -> dict | None:
    return _predict(path)


_CATEGORY = re.compile(
    r"(?:这张|这个|这幅|这)?(?:图片|照片|图|画面)?(?:上|中|里|中的|里的|的)?(?:主要|主要的)?"
    r"(?:(?:动物|物体|物品|东西)(?:是什么|是哪种|是什么类别)|(?:有|是)(?:什么|哪种)(?:动物|物体|物品|东西))"
    r"[？?，,。 ]*(?:请?只(?:回答|说|输出)(?:动物|物体|物品)?(?:类别|种类|名称))?[。！!？? ]*"
)


def quick_answer(data: bytes, question: str) -> str:
    """Only answer unambiguous, coarse classification requests. Never infer a breed."""
    if not _CATEGORY.fullmatch(question.strip()):
        return ""
    item = _predict(io.BytesIO(data), coarse=True)
    if not item:
        return ""
    name = category(item["class_id"]).split(" ")[0]
    animal = name in {"猫", "狗", "大熊猫", "鱼类", "鸟类"}
    if not name or ("动物" in question and not animal):
        return ""
    family = item.get("family_confidence", 0) if name in ("猫","狗") else 0
    if item["confidence"] < .80 and (family < .88 or item["confidence"] < .18):
        # An uncertain top label must agree with a second, square crop.
        if max(family, item["confidence"]) < .65 or item["confidence"] < .25:
            return ""
        other = _predict(io.BytesIO(data), coarse=True, center=True)
        if not other or category(other["class_id"]).split(" ")[0] != name:
            return ""
        evidence = max(other["confidence"], other.get("family_confidence", 0))
        # An exact fine-grained match on both views is stronger evidence
        # than two different breeds mapping to the same broad family.
        exact = (other["class_id"] == item["class_id"] and item["confidence"] >= .60
                 and other["confidence"] >= .50 and min(evidence, family) >= .70)
        if evidence < .80 and not exact:
            return ""
    return name


def prepare_intel():
    """Compile kernels off the request path, without counting a user prediction."""
    if not intel_classifier.available():
        return
    with _gate:
        try:
            _run(bytes(224 * 224 * 3))
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("image_classify warmup unavailable: %s", type(exc).__name__)
