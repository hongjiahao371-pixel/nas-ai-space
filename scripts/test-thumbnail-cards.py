"""Exercise card sizing, EXIF orientation and cache reuse on an isolated loopback service."""
import argparse
from collections import Counter
from io import BytesIO
from pathlib import Path
import re
import runpy
import secrets
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def seed(client, library):
    def request(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = request("POST", "/api/auth/bootstrap", json={
        "username": "editor", "display_name": "测试", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    folder = library / "cards"
    folder.mkdir()
    # The red left half must appear above the blue half after a clockwise EXIF rotation.
    with Image.new("RGB", (4096, 3072), "#2354c5") as source:
        source.paste("#e03420", (0, 0, 2048, 3072))
        source.save(folder / "wide.jpg")
        exif = Image.Exif()
        exif[274] = 6
        source.save(folder / "rotated.jpeg", exif=exif)
    Image.new("RGB", (3072, 4096), "#249170").save(folder / "tall.JPG")
    Image.new("RGB", (4096, 3072), "#da9135").save(folder / "warm.jpg")
    Image.new("RGBA", (96, 72), "#c68ad9").save(folder / "tiny.png")
    lid = request("POST", "/api/libraries", json={"name": "Cards", "path": str(folder)})["id"]
    task = request("POST", f"/api/libraries/{lid}/discover")["task_id"]
    for _ in range(200):
        if next(t["status"] for t in request("GET", "/api/tasks") if t["id"] == task) == "completed":
            break
        time.sleep(.1)
    else:
        raise RuntimeError("discovery did not finish")
    files = request("GET", "/api/files?kind=image")["items"]
    names = {f["id"]: f["name"] for f in files}
    assert len(names) == 5, names
    warm_id = next(i for i, name in names.items() if name == "warm.jpg")
    response = client.get(f"/api/files/{warm_id}/thumbnail")
    response.raise_for_status()
    with Image.open(BytesIO(response.content)) as image:
        image.load()
        assert image.size == (640, 480), image.size
    return token, names


def check(browser, client, base, library, dpr, output):
    token, names = seed(client, library)
    cache = library.parent / "data/cache/thumbnails"
    warm, = cache.rglob("*.jpg")
    stamp = warm.stat().st_mtime_ns
    page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=dpr)
    page.set_default_timeout(10000)
    errors, requests = [], Counter()

    def record(request):
        url = urlsplit(request.url)
        match = re.fullmatch(r"/api/files/(\d+)/thumbnail", url.path)
        if match:
            name = names[int(match[1])]
            requests[name, parse_qs(url.query).get("compact") == ["true"]] += 1

    page.on("request", record)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/assets/styles.css")
    page.evaluate("""t => {localStorage.setItem('nasAiToken',t);
        localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
    page.goto(base + "/#search")
    page.locator('#kindFilters [data-kind="image"]').click()
    images = page.locator("#searchResults img[data-thumbnail]")
    expect(images).to_have_count(5)
    assert page.evaluate("devicePixelRatio") == dpr

    def decode():
        page.wait_for_function("""() => {
            const images = [...document.querySelectorAll('#searchResults img[data-thumbnail]')];
            return images.length === 5 && images.every(i=>i.complete && i.naturalWidth);
        }""")
        return images.evaluate_all("""async rows => {
            await Promise.all(rows.map(i=>i.decode()));
            return Object.fromEntries(rows.map(i=>[i.alt, [i.naturalWidth, i.naturalHeight]]));
        }""")

    sizes = decode()
    print("DPR", dpr, "tile", images.first.bounding_box()["width"], "px", sizes, requests)
    width, height = (512, 384) if dpr == 1 else (640, 480)
    assert sizes == {
        "tiny.png": [96, 72], "wide.jpg": [width, height], "tall.JPG": [height, width],
        "rotated.jpeg": [height, width], "warm.jpg": [640, 480],
    }, sizes
    expected = Counter((name, dpr == 1 and name != "tiny.png") for name in names.values())
    assert requests == expected, requests
    assert len(list(cache.rglob("*.jpg"))) == 5 and warm.stat().st_mtime_ns == stamp
    rotated = page.locator('#searchResults img[alt="rotated.jpeg"]')
    top, bottom = rotated.evaluate("""i => {
        const ctx = document.createElement('canvas').getContext('2d');
        ctx.drawImage(i, 0, 0, 60, 80);
        return [20, 60].map(y=>[...ctx.getImageData(30,y,1,1).data]);
    }""")
    assert top[0] > top[2] + 100 and bottom[2] > bottom[0] + 100, (top, bottom)

    def check_crop():
        # A correctly rotated blob can still be clipped by the grid's intrinsic
        # row height. Check the visible card as well as the source pixels.
        screenshot = rotated.locator("..").screenshot(animations="disabled")
        with Image.open(BytesIO(screenshot)) as tile:
            top = tile.getpixel((tile.width // 2, tile.height // 4))
            bottom = tile.getpixel((tile.width // 2, 3 * tile.height // 4))
            assert top[0] > top[2] + 100 and bottom[2] > bottom[0] + 100, (tile.size, top, bottom)

    check_crop()
    if output:
        page.screenshot(path=output / f"{browser.browser_type.name}-dpr{dpr}.png", animations="disabled")
    # Rebuild the DOM through the real list/grid controls. A browser HTTP cache hit
    # would still issue a request event, unlike reusing the authenticated blob.
    for layout in ("list", "grid"):
        page.locator(f'#searchWorkbench [data-wb-layout="{layout}"]').click()
        expect(page.locator("#searchResults .result-" + ("card" if layout == "grid" else "row"))).to_have_count(5)
        assert decode() == sizes
        check_crop()
        assert requests == expected, requests
    print("PASS card sizes, PNG, EXIF pixels and crop, existing 640 reuse, no list/grid refetch")
    if dpr == 1:
        wide = page.locator('#searchResults img[alt="wide.jpg"]')
        page.set_viewport_size({"width": 560, "height": 900})
        wide.scroll_into_view_if_needed()
        resized_width = wide.bounding_box()["width"]
        assert resized_width > 512, resized_width
        expect(wide).to_have_js_property("naturalWidth", 640)
        assert requests["wide.jpg", False] == 1
        print("resized tile", resized_width, "px", requests)
        if output:
            page.screenshot(path=output / f"{browser.browser_type.name}-enlarged.png", animations="disabled")
        page.set_viewport_size({"width": 1440, "height": 900})
        assert decode()["wide.jpg"] == [640, 480]
        assert requests["wide.jpg", True] == requests["wide.jpg", False] == 1
        assert requests["warm.jpg", True] == 1 and not requests["warm.jpg", False], requests
        print("PASS resize, no duplicate request for warmed image, retain full preview when shrinking")
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", required=True)
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        for engine in ([pw.chromium, pw.firefox] if args.firefox else [pw.chromium]):
            browser = engine.launch(**({"executable_path": args.chromium} if engine == pw.chromium else {}))
            try:
                print(engine.name, browser.version)
                for dpr in (2, 1):
                    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp).resolve()) as app:
                        check(browser, *app, dpr, args.output)
            finally:
                browser.close()
