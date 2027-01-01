"""Validate listing files and the evidence from capture.py for the NAS store build."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import yaml
from PIL import Image


HERE = Path(__file__).resolve().parent


def verify(directory=None):
    project = yaml.safe_load((HERE.parent / "project.yaml").read_text(encoding="utf-8"))
    copy = json.loads((HERE / "listing.json").read_text(encoding="utf-8"))
    assert copy["app_id"] == project["app_id"]
    assert copy["version"] == project["version"]
    assert [copy["product"]] == project["product_series"] == ["nasync"]
    assert sorted(copy["architectures"]) == sorted(project["support_arch"]) == ["amd64", "arm64"]
    assert set(copy["locales"]) == {"zh-CN", "en-US"}
    for lang, description in copy["locales"].items():
        assert description["name"] == project["i18n"][lang]["name"] == "NAS AI Space"
        for field in ("summary", "description", "release_notes", "review_notes"):
            assert description[field].strip(), (lang, field)
        assert str(project["port"]) in description["description"]
        assert "CPU" in description["description"]
        assert "Docker" in description["description"]
    icon = HERE / "icon.png"
    with Image.open(icon) as image:
        assert image.mode == "RGBA" and image.size == (256, 256) and image.format == "PNG"
        assert icon.stat().st_size < 100_000
        assert all(image.getpixel((x, y))[3] == 0 for x in (0, 255) for y in (0, 255))
        assert image.getpixel((128, 5)) == (250, 250, 250, 255)
        assert 224 <= image.getpixel((128, 1))[0] <= 235
        image.load()
    entries = copy["screenshots"]
    filenames = [name for name, _, _ in entries]
    assert len(filenames) == len(set(filenames)) == 5
    assert all(zh.strip() and en.strip() for _, zh, en in entries)
    print("Verified store project metadata, localized copy, icon and captions.")
    if directory is None:
        return
    evidence = json.loads((directory / "evidence.json").read_text(encoding="utf-8"))
    assert evidence["entry"] == "store_boot.create_app" and evidence["choice"] == "local"
    assert evidence["media"] == 20 and evidence["errors"] == [] and evidence["unauthenticated"] == 401
    assert evidence["guest"] == {"ratings": 3, "comments": 1, "downloads": False, "revoked": 404}
    assert [item["file"] for item in evidence["images"]] == filenames
    assert {p.name for p in directory.iterdir()} == set(filenames) | {"evidence.json"}
    assert len({item["sha256"] for item in evidence["images"]}) == len(filenames)
    for item in evidence["images"]:
        path = directory / item["file"]
        assert path.resolve().parent == directory.resolve() and not path.is_symlink()
        assert sha256(path.read_bytes()).hexdigest() == item["sha256"]
        assert path.stat().st_size == item["bytes"]
        with Image.open(path) as image:
            assert image.format == "PNG" and list(image.size) == evidence["viewport"]
            image.load()
            assert not image.getexif()
    print("Verified 5 original browser PNGs, hashes, sizes, store entry and guest review checks.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path)
    args = parser.parse_args()
    verify(args.directory)
