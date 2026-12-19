"""Run both Linux inference modes from an offline ZIP in a disposable directory."""
import argparse
import base64
import struct
import zlib
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import urllib.request

import media_cache

ROOT = Path(__file__).resolve().parents[1]


def embedding(content):
    body = {"input": [content], "model": "embeddinggemma2", "encoding_format": "float"}
    request = urllib.request.Request("http://127.0.0.1:8080/v1/embeddings",
        data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=100) as response:
        vector = json.load(response)["data"][0]["embedding"]
    assert len(vector) == 768 and all(map(math.isfinite, vector))
    length = math.sqrt(sum(x*x for x in vector))
    assert length > 0
    return [x / length for x in vector]


def similarity(a,b):
    return sum(x*y for x,y in zip(a,b))


def photo(color):
    # Generate two solid RGB test patterns without installing imaging libraries.
    def chunk(tag, data):
        return struct.pack(">I",len(data)) + tag + data + struct.pack(">I",zlib.crc32(tag+data))
    rgb = bytes((255,0,0)) if color == "red" else bytes((0,0,255))
    header = struct.pack(">2I5B",384,384,8,2,0,0,0)
    pixels = zlib.compress((bytes(1)+rgb*384)*384)
    data = bytes.fromhex("89504e470d0a1a0a") + chunk(b"IHDR",header) + chunk(b"IDAT",pixels) + chunk(b"IEND", b"")
    url = "data:image/png;base64," + base64.b64encode(data).decode()
    return {"content": [{"type":"image_url", "image_url":{"url":url}}]}


class ZipStream:
    def __init__(self, archive, items):
        self.archive = archive
        self.pending = iter(items)
        self.file = None

    def read(self, size):
        while True:
            if not self.file:
                item = next(self.pending, None)
                if not item:
                    return b""
                self.file = self.archive.open(item["name"])
            chunk = self.file.read(size)
            if chunk:
                return chunk
            self.file.close()
            self.file = None


def test(root, mode):
    code = """import runpy,sys
from pathlib import Path
project=Path(sys.argv[1])
runpy.run_path(str(project/'docker/prepare-multimodal.py'))['main'](
    Path(sys.argv[2]), project/'deploy/embeddinggemma2-manifest.json')"""
    with (root / "log").open("wb") as log:
        proc = subprocess.Popen([sys.executable, "-c", code, str(ROOT), str(root)],
            env={**os.environ, "NAS_AI_MEDIA_MODE":mode},stdout=log,stderr=log)
        try:
            for _ in range(120):
                if proc.poll() is not None:
                    raise RuntimeError((root/"log").read_text()[-1000:])
                try:
                    with urllib.request.urlopen("http://127.0.0.1:8080/health",timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(1)
            else:
                raise TimeoutError("Model failed to start")
            if mode == "query":
                return [embedding("solid " + color + " background") for color in ("red","blue")]
            return [embedding(photo(color)) for color in ("red","blue")]
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    items = media_cache.inventory(args.bundle)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with media_cache.bundle(args.bundle,items) as archive:
            media_cache.receive(root,items,ZipStream(archive,items))
        print("PASS",platform.machine(),"offline install")
        images = test(root,"full")
        queries = test(root,"query")
        scores = [[round(similarity(q,im),5) for im in images] for q in queries]
        print("Red/blue similarities", scores)
        assert scores[0][0]>scores[0][1] and scores[1][1]>scores[1][0]
        print("PASS photo + text retrieval, 768 dimensions")
