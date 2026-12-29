"""Private MobileNet worker. Only 224x224 RGB crosses the process boundary."""
import atexit
import hashlib
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import time
import tempfile

ROOT = Path("/opt/imagenet")
WEIGHT = "c0c3f76d93fa3fd6580652a45618618a220fced18babf65774ed169de0432ad5"
LABEL = "1e3ce2539ea02a81eac8ddc06bb7bfbbc7dfbd1e4e092672284410e8fd73ae57"
FRAME = 224 * 224 * 3
_worker = _socket = None


def available():
    return (os.getenv("NAS_AI_INTEL_CLASSIFIER", "").lower() in {"auto", "on", "true", "1"}
            and (ROOT / "mobilenet.onnx").is_file()
            and any(Path("/dev/dri").glob("renderD*")))


def close():
    global _socket, _worker
    if _socket:
        _socket.close()
        _socket = None
    if _worker:
        try:
            _worker.wait(timeout=.25)
        except subprocess.TimeoutExpired:
            _worker.kill()
            _worker.wait(timeout=2)
        _worker = None


atexit.register(close)


def predict(rgb):
    # Caller serializes via the same lock as the RKNN path. Idle workers exit.
    global _socket, _worker
    if len(rgb) != FRAME:
        raise ValueError("Expected one RGB frame")
    for attempt in range(2):
        try:
            if not _worker or _worker.poll() is not None:
                close()
                _socket, child = socket.socketpair()
                with child:
                    _worker = subprocess.Popen(
                        [sys.executable, "-I", "-B", __file__, str(child.fileno())],
                        pass_fds=(child.fileno(),), stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        env={k: os.environ[k] for k in ("HOME", "PATH", "LD_LIBRARY_PATH",
                             "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS") if k in os.environ})
                _socket.settimeout(55)
            _socket.sendall(rgb)
            data = bytearray()
            while len(data) < 4096:
                block = _socket.recv(4096)
                if not block:
                    raise BrokenPipeError()
                data.extend(block)
                if data.endswith(b"\n"):
                    _socket.settimeout(8)
                    return json.loads(data)
            raise ValueError("Large classification response")
        except (BrokenPipeError, ConnectionResetError):
            close()
            if attempt:
                raise
        except Exception:
            close()
            raise


def serve(channel):
    sys.path.insert(0, "/opt/openvino-python")
    import numpy as np
    import openvino as ov
    model = ROOT / "mobilenet.onnx"
    labels = (ROOT / "labels.txt").read_bytes()
    if hashlib.sha256(model.read_bytes()).hexdigest() != WEIGHT or hashlib.sha256(labels).hexdigest() != LABEL:
        raise ValueError("Unexpected classifier assets")
    labels = labels.decode().splitlines()
    core = ov.Core()
    # Only compiled kernels are cached, and only in this container's private
    # temporary storage. Never import executable blobs from a user media mount.
    cache = Path(tempfile.gettempdir()) / "nas-ai-openvino-125"
    cache.mkdir(mode=0o700, exist_ok=True)
    st = cache.lstat()
    if not cache.is_symlink() and cache.is_dir() and st.st_uid == os.getuid() and not st.st_mode & 0o077:
        core.set_property({"CACHE_DIR": str(cache)})
    compiled = core.compile_model(str(model), "GPU", {"PERFORMANCE_HINT": "LATENCY"})
    devices = compiled.get_property("EXECUTION_DEVICES")
    if not devices or not all(d.split(".")[0] == "GPU" for d in devices):
        raise RuntimeError("Expected Intel GPU execution")
    device = core.get_property("GPU", "FULL_DEVICE_NAME")
    mean = np.array([.485, .456, .406], dtype=np.float32)
    std = np.array([.229, .224, .225], dtype=np.float32)
    while select.select([channel], [], [], 60)[0]:
        pixels = channel.recv(FRAME, socket.MSG_WAITALL)
        if len(pixels) != FRAME:
            break
        start = time.perf_counter()
        x = np.frombuffer(pixels, np.uint8).reshape(224, 224, 3).astype(np.float32)
        inp = ((x / 255 - mean) / std).transpose(2, 0, 1)[None]
        out = compiled([np.ascontiguousarray(inp)])[0].reshape(-1).astype(np.float64)
        if len(out) != 1000 or not np.isfinite(out).all():
            raise ValueError("Invalid logits")
        prob = np.exp(out - out.max())
        prob /= prob.sum()
        idx = int(prob.argmax()) + 1
        item = dict(backend="openvino-gpu", model="mobilenet_v2", class_id=idx,
                    label=labels[idx].split(":",1)[1].split(",")[0].strip(),
                    device=device, confidence=round(float(prob[idx-1]), 5),
                    inference_ms=round((time.perf_counter() - start)*1000, 3))
        add_group(item, [0.0, *prob])
        channel.sendall(json.dumps(item).encode() + b"\n")


def add_group(item, probabilities):
    """For coarse animal questions, sum mutually exclusive breeds in one family."""
    for first, last in ((152, 269), (282, 286)):
        if first <= item["class_id"] <= last:
            item["family_confidence"] = round(float(sum(probabilities[first:last+1])), 5)
            break


if __name__ == "__main__":
    with socket.socket(fileno=int(sys.argv[1])) as stream:
        serve(stream)
