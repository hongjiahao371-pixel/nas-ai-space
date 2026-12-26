"""Use an isolated app to test preview recovery, admin diagnostics and optional real restarts."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import runpy
import secrets
import tempfile
import time

import httpx
from PIL import Image
from playwright.sync_api import sync_playwright, expect

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
endpoint = "/api/operations/history"


def read(client):
    response = client.get(endpoint)
    response.raise_for_status()
    assert "no-store" in response.headers["Cache-Control"]
    return response.json()


def display(browser, base, token, engine, output):
    page = browser.new_page(viewport={"width": 1360, "height": 930})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(base + "/assets/styles.css")
    page.evaluate("token => localStorage.setItem('nasAiToken', token)", token)
    page.goto(base + "/#operations")
    box = page.locator("#runtimeHistory")
    box.locator("summary").click()
    expect(box.locator("#runtimeSamples tbody tr").first).to_be_visible()
    expect(box).to_contain_text("修复 1 次")
    with page.expect_download() as pending:
        box.locator("#downloadRuntime").click()
    exported = json.loads(pending.value.path().read_bytes())
    assert exported["current"]["repaired"] == 1
    assert not any(s in json.dumps(exported) for s in (token, "private-fixture", "runtime-member"))
    if output:
        box.screenshot(path=output / (engine + "-desktop.png"))
    page.set_viewport_size({"width": 390, "height": 844})
    page.route("**" + endpoint, lambda route: route.fulfill(status=503, json={"detail": "稍后重试"}), times=1)
    box.locator("#refreshRuntime").click()
    expect(box.locator("#runtimeMessage")).to_contain_text("稍后重试")
    expect(box.locator("#downloadRuntime")).to_be_disabled()
    box.locator("#refreshRuntime").click()
    expect(box.locator("#downloadRuntime")).to_be_enabled()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert box.locator("#runtimeSamples").evaluate("el => el.scrollWidth <= el.clientWidth")
    if output:
        box.locator("summary").evaluate("el => el.scrollIntoView({block: 'start', behavior:'instant'})")
        box.screenshot(path=output / (engine + "-mobile.png"))
    assert not errors, errors
    page.close()
    print("PASS", engine, "download, privacy, responsive view, error recovery", flush=True)


def run(work, args):
    owner = {"username": "runtime-admin", "password": secrets.token_urlsafe(22)}
    member = {"username": "runtime-member", "password": secrets.token_urlsafe(22)}
    with private_app(work) as (client, base, lib):
        assert client.get(endpoint).status_code == 401
        auth = client.post("/api/auth/bootstrap", json={**owner, "display_name": "Owner"})
        auth.raise_for_status()
        token = auth.json()["token"]
        client.headers["Authorization"] = "Bearer " + token
        client.post("/api/users", json={**member, "display_name": "Member"}).raise_for_status()
        with httpx.Client(base_url=base, trust_env=False) as guest:
            result = guest.post("/api/auth/login", json=member)
            result.raise_for_status()
            assert guest.get(endpoint, headers={"Authorization": "Bearer " + result.json()["token"]}).status_code == 403
        image = io.BytesIO()
        Image.new("RGBA", (2310, 1530), (32, 105, 202, 255)).save(image, "PNG")
        upload = client.post("/api/uploads", content=image.getvalue(), headers={"X-Filename": "private-fixture.png"})
        upload.raise_for_status()
        fid = upload.json()["file"]["id"]
        path = f"/api/files/{fid}/thumbnail"

        def fetch(_):
            response = client.get(path)
            response.raise_for_status()
            with Image.open(io.BytesIO(response.content)) as im:
                im.load()
                assert im.format == "JPEG" and max(im.size) == 640
            return response.content

        first = fetch(0)
        cache, = (work / "data/cache/thumbnails").glob("*/*.jpg")
        cache.write_bytes(first[:100])
        with ThreadPoolExecutor(max_workers=6) as pool:
            assert all(data == first for data in pool.map(fetch, range(args.requests)))
        report = read(client)
        assert report["current"]["repaired"] == 1 and report["current"]["hits"] >= args.requests - 1
        assert report["current"]["failed"] == 0
        print("PASS owner, anonymous, member, concurrent requests", args.requests, "one repair", flush=True)
        if args.restart:
            deadline = time.monotonic() + 90
            while not read(client)["samples"]:
                assert time.monotonic() < deadline
                time.sleep(1)
            samples = read(client)["samples"]
        with sync_playwright() as pw:
            for engine in (["chromium", "firefox"] if args.firefox else ["chromium"]):
                browser = getattr(pw, engine).launch(executable_path=args.chromium if engine == "chromium" else None)
                try:
                    display(browser, base, token, engine, args.output)
                finally:
                    browser.close()

    if args.restart:
        lib.rename(work / "first-fixtures")
        with private_app(work) as (client, base, _):
            result = client.post("/api/auth/login", json=owner)
            result.raise_for_status()
            client.headers["Authorization"] = "Bearer " + result.json()["token"]
            report = read(client)
            assert report["samples"] == samples
            assert report["current"]["started"] > samples[-1]["started"]
            assert client.get(path).content == first
            assert client.get(f"/api/files/{fid}/content").content == image.getvalue()
            print("PASS actual timed sample and clean process restart, previous history, preview and original", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--requests", type=int, default=24)
    parser.add_argument("--restart", action="store_true", help="Wait for real maintenance tick and restart service")
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), args)
