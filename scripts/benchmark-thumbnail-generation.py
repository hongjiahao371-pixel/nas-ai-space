"""Generate a batch of JPEG thumbnails in a fresh disposable cache.

Run this script from each checkout's root with the same input files. With
--card the older renderer still uses its default full size. Neither reading
the manifest nor verifying the output JPEGs is included in the timer.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import inspect
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace

from PIL import Image

sys.path.insert(0, str(Path.cwd()))
from app.services import thumbnails
from app.services.extractors import create_thumbnail


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photos", nargs="*", type=Path)
    parser.add_argument("--manifest", type=Path, help="JSON array of objects with a path field")
    parser.add_argument("--card", nargs=2, type=int, metavar=("WIDTH", "HEIGHT"))
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=2)
    args = parser.parse_args()
    paths = args.photos
    if args.manifest:
        paths.extend(Path(item["path"]) for item in json.loads(args.manifest.read_text(encoding="utf-8")))
    if not paths or len(set(p.resolve() for p in paths)) != len(paths):
        parser.error("provide one or more distinct JPEG files")
    if any(not p.is_file() or p.suffix.lower() not in {".jpg", ".jpeg"} for p in paths):
        parser.error("all inputs must be JPEG files")
    if args.card and not all(1 <= n <= 512 for n in args.card):
        parser.error("card dimensions must be between 1 and 512 physical pixels")
    options = {}
    if args.card and "box" in inspect.signature(thumbnails.cached).parameters:
        options = {"compact": True, "box": tuple(args.card)}
    with tempfile.TemporaryDirectory() as folder:
        settings = SimpleNamespace(cache_dir=Path(folder), thumbnail_size=640)

        def generate(path):
            return thumbnails.cached(settings, {"path": str(path)}, 640, "image", create_thumbnail, **options)

        start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            results = list(pool.map(generate, paths))
        elapsed = time.perf_counter() - start
        edges = []
        for path in results:
            with Image.open(path) as image:
                image.load()
                if image.format != "JPEG" or max(image.size) > 640:
                    raise RuntimeError("invalid thumbnail")
                edges.append(max(image.size))
        if thumbnails.metrics()["generated"] != len(paths):
            raise RuntimeError("unexpected cache reuse")
        print(json.dumps({"ms": round(elapsed * 1000, 1), "workers": args.workers,
                          "images": len(edges), "long_edges": edges}))


if __name__ == "__main__":
    main()
