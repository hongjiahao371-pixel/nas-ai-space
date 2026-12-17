"""Exercise staff playback in an isolated app using Playwright and FFmpeg."""

import argparse
import hashlib
from pathlib import Path
import runpy
import secrets
import subprocess
import tempfile
import time

import httpx
from playwright.sync_api import sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def exercise(work, client, base, lib, browser, screenshots):
    def request(method, url, **kwargs):
        response = client.request(method, url, **kwargs)
        response.raise_for_status()
        return response.json()

    token = request("POST", "/api/auth/bootstrap", json={
        "username": "quality-user", "display_name": "测试", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    client.cookies.clear()
    source = lib / "同步播放.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
        "testsrc2=size=3840x2160:rate=12:duration=5", "-f", "lavfi", "-i", "sine=duration=5",
        "-c:v", "libx264", "-threads", "3", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", str(source),
    ], check=True, timeout=60)
    original = hashlib.sha256(source.read_bytes()).digest()
    library = next((item for item in request("GET", "/api/libraries") if item["path"] == str(lib)), None)
    library = library or request("POST", "/api/libraries", json={"name": "画质", "path": str(lib)})
    request("POST", f"/api/libraries/{library['id']}/discover")
    for _ in range(120):
        items = request("GET", f"/api/files?library_id={library['id']}")["items"]
        file_id = next((f["id"] for f in items if f["name"] == source.name), None)
        if file_id:
            break
        time.sleep(.2)
    assert file_id
    project = request("POST", "/api/projects", json={"name": "审阅"})["id"]
    asset = request("POST", f"/api/projects/{project}/assets", json={"file_id": file_id, "title": source.stem})
    version = asset["cover_version_id"]
    ticket = request("POST", f"/api/asset-versions/{version}/ticket")
    with httpx.Client(base_url=base, trust_env=False) as guest:
        for path in (f"asset-versions/{version}", f"files/{file_id}"):
            assert guest.post(f"/api/{path}/playback/480p", params={
                "revision": ticket["playback_revision"], "prepare": True,
            }).status_code in (401, 403)

    page = browser.new_page()
    page.goto(base + "/assets/styles.css")
    page.evaluate("""token => {
        localStorage.setItem('nasAiToken', token);
        localStorage.setItem('nasAiOnboardingDismissed', '1');
    }""", token)
    for surface, route, host, stage in (
        ("library", f"/#library?file={file_id}", "#filePlayback", "#filePreview"),
        ("project", f"/#project?project={project}&asset={asset['id']}", "#reviewPlayback", "#reviewCanvas"),
    ):
        page.goto("about:blank")
        page.goto(base + route)
        video = page.locator(stage + " video")
        select = page.locator(host + " select")

        def expect_height(height):
            page.wait_for_function("""([selector,h]) => {
                const v=document.querySelector(selector);
                return v && v.videoHeight===h && v.readyState>=2 && !v.seeking;
            }""", arg=[stage + " video", height], timeout=45000)

        expect_height(2160)
        video.evaluate("v=>{v.muted=true; v.currentTime=1.5; v.playbackRate=1.25}")
        expect_height(2160)
        if surface == "library":
            page.locator(host + " button").click()
            # Choose a new quality during preparation and cancel the switch.
            select.select_option("480p")
            select.select_option("standard")
            expect_height(2160)
        for height in (1080, 720, 480, 2160):
            select.select_option("standard" if height == 2160 else f"{height}p")
            expect_height(height)
            assert video.evaluate("v=>v.paused && v.playbackRate===1.25 && Math.abs(v.currentTime-1.5)<.03")
        video.evaluate("v=>v.play()")
        select.select_option("720p")
        expect_height(720)
        page.wait_for_function("s=>document.querySelector(s).currentTime>1.8", arg=stage + " video")
        assert video.evaluate("v=>!v.paused && v.playbackRate===1.25")
        video.evaluate("v=>v.pause()")
        if screenshots:
            screenshots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=screenshots / f"4k-{surface}.png")
            page.set_viewport_size({"width": 390, "height": 844})
            select.scroll_into_view_if_needed()
            assert select.is_visible()
            page.screenshot(path=screenshots / f"mobile-{surface}.png")
            page.set_viewport_size({"width": 1280, "height": 720})
        print(surface, "4K / 1080p / 720p / 480p, paused and playing OK", flush=True)
    tasks = [task for task in request("GET", "/api/tasks") if task["type"] == "library_media_proxy"]
    assert len(tasks) == 3, len(tasks)
    assert hashlib.sha256(source.read_bytes()).digest() == original
    copies = list((work / "data/cache/library-media").rglob("*.mp4"))
    assert len(copies) == 3
    print("Three renders, source unchanged, guest blocked")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as service, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            exercise(Path(tmp), *service, browser, args.screenshots)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
