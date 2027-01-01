"""Render the store icon using the UGREEN smooth corner template and Chromium.

The SVG template comes from the official developer download. A reviewed digest
is required before using a new template. No external artwork is embedded.
"""
import argparse
from hashlib import sha256
from html import escape
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from PIL import Image
from playwright.sync_api import sync_playwright


TEMPLATE = "https://developer.ugnas.com/cn/icon_template.zip"
DIGEST = "090e6db895a46499b68edd6a7dfa65d311e48ec74288898258d1da19ee42093d"
HERE = Path(__file__).resolve().parent


def render(archive: Path, target: Path, chromium: str | None) -> None:
    data = archive.read_bytes()
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError("Unexpected UGREEN template revision")
    with ZipFile(BytesIO(data)) as file:
        shape = ElementTree.fromstring(file.read("icon_template.svg"))
    assert shape.get("viewBox") == "0 0 64 64"
    curve = escape(shape.find(".//{http://www.w3.org/2000/svg}path").attrib["d"])
    # The nominal outline is a half unit at 64 points. Clip the fill and
    # stroke to the official silhouette, maintaining half a unit inside.
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"
          viewBox="0 0 64 64">
      <defs>
        <clipPath id="outline"><path d="{curve}"/></clipPath>
      </defs>
      <g clip-path="url(#outline)">
        <rect width="64" height="64" fill="#FAFAFA"/>
        <path d="{curve}" fill="none" stroke="#000" stroke-width="1" stroke-opacity=".08"/>
        <g stroke-linecap="round" stroke-linejoin="round" stroke-width="3.3" stroke="#2549C5">
          <path d="M32 10.5L50 21.5V42.5L32 53.5L14 42.5V21.5Z" fill="none"/>
          <path d="M14 21.5L32 32.5L50 21.5M32 10.5V32.5M32 32.5V53.5" fill="none"/>
        </g>
      </g>
    </svg>"""
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chromium)
        page = browser.new_page(viewport={"width": 256, "height": 256})
        page.set_content(f"<!doctype html><body style='margin:0'>{svg}</body>")
        raw = page.screenshot(omit_background=True)
        browser.close()
    with Image.open(BytesIO(raw)) as image:
        assert image.size == (256, 256) and image.format == "PNG" and image.mode == "RGBA"
        assert len(raw) < 100_000
        assert image.getpixel((0, 0))[3] == 0
        assert image.getpixel((128, 5)) == (250, 250, 250, 255)
        assert 224 <= image.getpixel((128, 1))[0] <= 235
    target.write_bytes(raw)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template", type=Path, help=TEMPLATE)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path, default=HERE / "icon.png")
    args = parser.parse_args()
    render(args.template, args.output, args.chromium)
