"""Compare first and repeat image searches on a disposable loopback service.

Run this same script in both checkouts using the same local model and Qdrant.
The background entries exercise index size, not the relevance of real photos.
"""
import argparse
import json
import os
from pathlib import Path
import random
import runpy
import secrets
import statistics
import sys
import tempfile
import time
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
private_app = runpy.run_path(str(ROOT / "scripts/test-audio-review-cues.py"))["private_app"]


def fixtures(folder):
    rng = random.Random(642)
    for i in range(12):
        size = [(960, 640), (1080, 1920), (4032, 3024)][i // 4]
        image = Image.frombytes("RGB", (128, 96), rng.randbytes(128 * 96 * 3)).resize(size)
        draw = ImageDraw.Draw(image)
        w, h = size
        for j in range(1, 8):
            x, y = rng.randrange(w), rng.randrange(h)
            draw.ellipse((x, y, x + w // j, y + h // j), fill=tuple(rng.randbytes(3)))
        image.save(folder / f"photo-{i:02}.jpg", quality=93)


def background(db, url, count, sample):
    # Keep synthetic file IDs distinct from all the query images.
    rng = random.Random(643)
    with httpx.Client(trust_env=False, timeout=30) as client:
        for start in range(0, count, 200):
            records = []
            for i in range(start, min(count, start + 200)):
                name = f"background-{i:05}.jpg"
                records.append({**sample, "name": name, "relative_path": name,
                                "path": str(Path(sample["path"]).with_name(name)), "inode": i})
            ids = db.upsert_files(records, finalize=False)
            points = []
            for fid, _ in ids:
                metadata = {key: sample[key] for key in ("kind", "size", "mtime_ns", "library_id")}
                points.append({"id": fid, "vector": [rng.randint(-99, 99) for _ in range(768)],
                               "payload": {**metadata, "file_id": fid, "source_label": "直接图片"}})
            client.put(url + "/points?wait=true", json={"points": points}).raise_for_status()


def measure(work, args, collection):
    from app.config import Settings
    from app.database import Database
    from app.services.multimodal import MultimodalService
    from app.services.scanner import scan_library

    env = dict(NAS_AI_MULTIMODAL_ENABLED="true", NAS_AI_MULTIMODAL_URL=args.model,
               NAS_AI_MULTIMODAL_QUERY_URL="", NAS_AI_MULTIMODAL_COLLECTION=collection,
               NAS_AI_QDRANT_URL=args.qdrant, NAS_AI_QDRANT_COLLECTION=collection + "_text")
    with private_app(work, extra_env=env) as (client, _, library):
        def api(method, path, **kwargs):
            r = client.request(method, path, timeout=90, **kwargs)
            r.raise_for_status()
            return r.json()

        token = api("POST", "/api/auth/bootstrap", json={
            "username": "benchmark", "display_name": "测速", "password": secrets.token_urlsafe(24)})["token"]
        client.headers["Authorization"] = "Bearer " + token
        client.cookies.clear()
        folder = library / "photos"
        folder.mkdir()
        fixtures(folder)
        info = api("POST", "/api/libraries", json={"path": str(folder), "name": "测速"})
        with patch.dict(os.environ, {**env, "NAS_AI_DATA_DIR": str(work / "data"),
                                     "NAS_AI_SCAN_ROOT": str(library)}, clear=True):
            cfg = Settings.from_env()
        db = Database(cfg.database_path)
        service = MultimodalService(cfg)
        scan_library(db, db.get_library(info["id"]), lambda *_: None, lambda: False)
        rows = db.fetchall("SELECT * FROM files WHERE library_id=? ORDER BY name", [info["id"]])
        assert len(rows) == 12
        for row in rows:
            points = service.index_file(row)
            assert points == 1
        url = f"{args.qdrant}/collections/{collection}"
        background(db, url, args.background, rows[0])
        count = httpx.post(url + "/points/count", json={"exact": True}, trust_env=False).raise_for_status()
        assert count.json()["result"]["count"] == len(rows) + args.background
        results = []
        for row in rows:
            times = []
            rankings = []
            for _ in range(2):
                start = time.perf_counter()
                data = api("GET", f"/api/files/{row['id']}/visual-similar?kind=image&limit=6")
                times.append(round((time.perf_counter() - start) * 1000, 2))
                assert data["multimodal"] and len(data["results"]) == 6
                rankings.append([(r["name"], round(r["score"], 6)) for r in data["results"]])
            assert rankings[0] == rankings[1] and all(n != row["name"] for n, _ in rankings[0])
            print(row["name"], *times, flush=True)
            results.append(dict(name=row["name"], first_ms=times[0], repeat_ms=times[1], hits=rankings[0]))
        for key in ("first_ms", "repeat_ms"):
            print(key, "median", statistics.median(r[key] for r in results))
        args.output.write_text(json.dumps({"background": args.background, "results": results}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--qdrant", required=True)
    parser.add_argument("--background", type=int, default=10000)
    parser.add_argument("--output", required=True, type=Path)
    opts = parser.parse_args()
    if not 0 <= opts.background <= 100000 or any(urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1")
                                               for url in (opts.model, opts.qdrant)):
        parser.error("Use loopback services and 0 to 100000 background entries")
    label = "test_similar_" + secrets.token_hex(12)
    with tempfile.TemporaryDirectory() as temp:
        try:
            measure(Path(temp).resolve(), opts, label)
        finally:
            for suffix in ("", "_text"):
                response = httpx.delete(f"{opts.qdrant}/collections/{label}{suffix}", trust_env=False)
                if response.status_code != 404:
                    response.raise_for_status()
