"""Run the pinned 224x224 RGB classifier outside the web process (native driver)."""
import ctypes as C
import hashlib
import json
import math
from pathlib import Path
import sys
import time

MODEL_SHA = "381dae3b7038a98b10f6ec9dcdbb094a49247341856fb294e692ef518218fcfb"
LABEL_SHA = "1e3ce2539ea02a81eac8ddc06bb7bfbbc7dfbd1e4e092672284410e8fd73ae57"


class Input(C.Structure):
    _fields_ = [("index", C.c_uint32), ("buf", C.c_void_p), ("size", C.c_uint32),
                ("passthrough", C.c_uint8), ("dtype", C.c_int), ("fmt", C.c_int)]


class Output(C.Structure):
    _fields_ = [("want_float", C.c_uint8), ("prealloc", C.c_uint8),
                ("index", C.c_uint32), ("buf", C.c_void_p), ("size", C.c_uint32)]


def verified(path, digest):
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != digest:
        raise ValueError(f"Invalid RKNN asset: {path.name}")
    return content


def infer(pixels, root=Path("/opt/rknn")):
    if len(pixels) != 224 * 224 * 3:
        raise ValueError("Expected one RGB frame")
    model = verified(root / "mobilenet_v1.rknn", MODEL_SHA)
    labels = verified(root / "labels.txt", LABEL_SHA).decode().splitlines()
    lib = C.CDLL("/opt/lib/librknnrt.so")
    context = C.c_uint64()
    def check(rc):
        if rc != 0:
            raise RuntimeError(f"RKNN status {rc}")
    check(lib.rknn_init(C.byref(context), C.c_char_p(model), len(model), 0, None))
    try:
        rgb = C.create_string_buffer(pixels)
        data = Input(0, C.addressof(rgb), len(pixels), 0, 3, 1)  # uint8 NHWC
        check(lib.rknn_inputs_set(context, 1, C.byref(data)))
        output = Output(1, 0, 0, None, 0)
        start = time.monotonic()
        check(lib.rknn_run(context, None))
        check(lib.rknn_outputs_get(context, 1, C.byref(output), None))
        try:
            if not output.buf or output.size != 1001 * C.sizeof(C.c_float):
                raise ValueError(f"Unexpected output {output.size}")
            scores = list((C.c_float * 1001).from_address(output.buf))
        finally:
            lib.rknn_outputs_release(context, 1, C.byref(output))
        ms = round((time.monotonic() - start) * 1000, 2)
    finally:
        lib.rknn_destroy(context)
    if not all(math.isfinite(v) for v in scores):
        raise ValueError("Non-finite RKNN output")
    idx = max(range(len(scores)), key=scores.__getitem__)
    score = scores[idx]
    if min(scores) < 0 or not .97 <= sum(scores) <= 1.03:
        scores = [math.exp(v - score) for v in scores]
    total = sum(scores)
    scores = [p / total for p in scores]
    score = scores[idx]
    family = sum(scores[152:270]) if 152 <= idx <= 269 else sum(scores[282:287]) if 282 <= idx <= 286 else 0.0
    label = labels[idx].split(":", 1)[1].split(",")[0].strip()
    return {"backend": "rknn", "model": "mobilenet_v1", "class_id": idx,
            "label": label, "family_confidence": round(family, 5), "confidence": round(score, 4), "inference_ms": ms}


if __name__ == "__main__":
    print(json.dumps(infer(sys.stdin.buffer.read(224 * 224 * 3 + 1))), flush=True)
