"""Optional offline image classification on a Rockchip NPU.

Decode the original only in the normal Pillow pipeline. A short-lived worker
gets 224x224 RGB pixels, never the original filename or user metadata.
"""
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

from PIL import Image, ImageOps

logger = logging.getLogger("uvicorn.error")
_gate = threading.Lock()
_retry_at = 0.0
_EVENT = {"completed": 0, "failed": 0, "last_inference_ms": None}


def configured() -> bool:
    return (os.environ.get("NAS_AI_RKNN", "off").lower() in {"auto", "on", "true", "1"}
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
    return {389: "大熊猫", 672: "山地自行车", 780: "校车",
            853: "网球", 935: "热狗", 955: "香蕉", 981: "火山"}.get(index, "")


def label_text(item: dict) -> str:
    index = item["class_id"]
    extra = {156: "西施犬", 208: "金毛", 209: "拉布拉多"}.get(index, "")
    return " ".join(filter(None, [category(index), extra, item["label"]]))


def _run(rgb: bytes) -> dict:
    worker = Path(__file__).with_name("rknn_worker.py")
    result = subprocess.run([sys.executable, "-I", "-B", str(worker)], input=rgb,
                            capture_output=True, timeout=8, check=True)
    item = json.loads(result.stdout.splitlines()[-1])
    if (item["backend"] != "rknn" or not 0 <= item["class_id"] <= 1000
            or not 0 <= item["confidence"] <= 1 or not math.isfinite(item["inference_ms"])
            or not isinstance(item["label"], str)):
        raise ValueError("Unexpected RKNN output")
    return item


def classify(path: Path) -> dict | None:
    global _retry_at
    if not configured() or time.monotonic() < _retry_at:
        return None
    try:
        with Image.open(path) as image:
            image.draft("RGB", (224, 224))
            image.thumbnail((448, 448), Image.Resampling.BILINEAR)
            rgb = ImageOps.exif_transpose(image).convert("RGB").resize(
                (224, 224), Image.Resampling.BILINEAR).tobytes()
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
            logger.warning("npu_classify backend=rknn status=fallback reason=%s", type(exc).__name__)
            return None
        _EVENT["completed"] += 1
        _EVENT["last_inference_ms"] = item["inference_ms"]
        logger.info("npu_classify backend=rknn status=ok inference_ms=%s", item["inference_ms"])
        if not item["class_id"] or item["confidence"] < .55:
            return None
        item["keywords"] = label_text(item)
        return item
