"""Verify file viewer navigation against loopback library and search results.

Real media and responses, with deterministic time/page annotations added to
the search response. Does not require embedding, OCR or speech services.
"""
import argparse
import re
from pathlib import Path
import runpy
import secrets
import subprocess
import tempfile
import time

from PIL import Image
from playwright.sync_api import expect, sync_playwright


def verify(client, base, lib, browser, output):
    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "navigator", "display_name": "素材管理", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    colors = [Image.new("RGB", (240, 180), x) for x in ("#345678", "#785632")]
    colors[0].save(lib / "nav-book.pdf", save_all=True, append_images=colors[1:])
    colors[0].save(lib / "nav-photo.png")
    (lib / "nav-script.txt").write_text("Short film", encoding="utf-8")
    model = runpy.run_path(str(Path(__file__).with_name("test-motion-preview.py")))["animated_glb"]
    (lib / "model.glb").write_bytes(model())
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=480x270:rate=15:duration=4", "-c:v", "libx264", "-threads", "1",
                    "-pix_fmt", "yuv420p", str(lib / "nav-film.mp4")], check=True)
    library = next((item for item in api("GET", "/api/libraries") if item["path"] == str(lib)), None)
    library = library or api("POST", "/api/libraries", json={"name": "素材", "path": str(lib)})
    api("POST", f"/api/libraries/{library['id']}/discover")
    deadline = time.monotonic() + 60
    while True:
        files = {item["id"]: item["name"] for item in api("GET", f"/api/files?library_id={library['id']}")["items"]}
        if len(files) == 6:
            break
        assert time.monotonic() < deadline, files
        time.sleep(.2)
    print("Discovered", sorted(files.values()), flush=True)
    page = browser.new_page(viewport={"width": 1440, "height": 970})
    page.set_default_timeout(20000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base + "/assets/styles.css")
    page.evaluate("""t=>{localStorage.setItem('nasAiToken',t);
        localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
    page.goto(base + "/#library")
    rows = page.locator("#libraryResults [data-file]")
    expect(rows).to_have_count(6)
    ids = rows.evaluate_all("rows=>rows.map(r=>Number(r.dataset.file))")
    title = page.locator("#fileName")
    prev, nxt = page.locator("#previousFile"), page.locator("#nextFile")
    active = page.locator("#filePosition")
    close = page.locator("#fileModal [data-close]")
    rows.first.locator("h3").dblclick()
    expect(title).to_have_text(files[ids[0]])
    expect(prev).to_be_disabled()
    expect(active).to_have_text("1 / 6")
    page.keyboard.press("ArrowRight")
    expect(title).to_have_text(files[ids[1]])
    tags = page.locator("#fileTags")
    tags.fill("广告")
    tags.press("ArrowLeft")
    expect(active).to_have_text("2 / 6")
    nxt.click()
    expect(page.locator("#dialogModal")).to_be_visible()
    page.keyboard.press("ArrowRight")
    page.locator("#dialogCancel").click()
    expect(tags).to_have_value("广告")
    expect(title).to_have_text(files[ids[1]])
    page.locator("#saveFileTags").click()
    expect(page.locator("#toast")).to_contain_text("标签已保存")
    nxt.click()
    expect(title).to_have_text(files[ids[2]])
    page.locator("#manualCaption").fill("草稿")
    prev.click()
    page.locator("#dialogConfirm").click()
    expect(title).to_have_text(files[ids[1]])
    expect(tags).to_have_value("广告")
    expect(page.locator("#manualCaption")).to_have_value("")
    # Hold an older response until the viewer has already loaded the newer selection.
    stalled = []
    url = base + f"/api/files/{ids[2]}"
    page.route(url, lambda route: stalled.append(route))
    nxt.click()
    deadline = time.monotonic() + 15
    while not stalled:
        assert time.monotonic() < deadline
        page.wait_for_timeout(20)
    nxt.click()
    expect(title).to_have_text(files[ids[3]])
    with page.expect_response(url):
        stalled[0].continue_()
    page.unroute(url)
    page.wait_for_timeout(250)
    expect(title).to_have_text(files[ids[3]])
    nxt.click()
    nxt.click()
    expect(title).to_have_text(files[ids[-1]])
    expect(nxt).to_be_disabled()
    page.keyboard.press("ArrowLeft")
    expect(title).to_have_text(files[ids[-2]])
    close.click()
    print("Library grid, boundaries, keyboard, drafts and delayed response OK", flush=True)
    delayed = []
    failed = []

    def small_pages(route):
        url = re.sub(r"limit=60\b", "limit=2", route.request.url)
        if "offset=2" in url and not failed:
            failed.append(url)
            route.fulfill(status=503, json={"detail": "稍后重试"})
        elif "offset=4" in url:
            delayed.append((route, url))
        else:
            route.continue_(url=url)

    page.route("**/api/files?*", small_pages)
    page.reload()
    expect(rows).to_have_count(2)
    page.locator("#libraryCriteria summary").click()
    formats = page.locator("#libraryCriteria [data-media-field=file_extensions]")
    formats.fill(".png")
    formats.press("Tab")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("nav-photo.png")
    page.locator("#libraryCriteria button").click()
    expect(rows).to_have_count(2)
    if output:
        page.screenshot(path=output / "library-filters.png")
    page.locator("#libraryCriteria summary").click()
    rows.last.locator("h3").dblclick()
    expect(active).to_have_text("2 / 2+")
    tags.fill("新草稿")
    nxt.click()
    expect(page.locator("#toast")).to_contain_text("稍后重试")
    expect(active).to_have_text("2 / 2+")
    expect(tags).to_have_value("新草稿")
    nxt.click()
    page.locator("#dialogCancel").click()
    expect(tags).to_have_value("新草稿")
    expect(active).to_have_text("2 / 4+")
    nxt.click()
    page.locator("#dialogConfirm").click()
    expect(active).to_have_text("3 / 4+")
    nxt.click()
    expect(active).to_have_text("4 / 4+")
    nxt.click()
    expect(active).to_have_text("加载中…")
    close.click()
    assert len(delayed) == 1
    delayed[0][0].continue_(url=delayed[0][1])
    expect(rows).to_have_count(6)
    expect(page.locator("#fileModal")).to_be_hidden()
    page.unroute("**/api/files?*", small_pages)
    print("Library format, page retry, drafts, cancel and late response after closing OK", flush=True)
    page.locator('#libraryWorkbench [data-wb-layout="list"]').click()
    rows.nth(2).click()
    page.locator("#libraryWorkbench [data-inspector-detail]").click()
    expect(active).to_have_text("3 / 6")
    close.click()
    page.set_viewport_size({"width": 390, "height": 844})
    rows.nth(2).click()
    expect(active).to_have_text("3 / 6")
    nxt.click()
    expect(title).to_have_text(files[ids[3]])
    assert page.locator("#fileNavigation").evaluate("el=>el.scrollWidth<=el.clientWidth && el.clientHeight<=48")
    if output:
        page.screenshot(path=output / "file-mobile.png")
    close.click()
    page.set_viewport_size({"width": 1440, "height": 970})
    rows.filter(has_text="model.glb").dblclick()
    slider = page.locator("#filePreview .model-clips input")
    expect(slider).to_be_visible()
    slider.press("ArrowRight")
    expect(title).to_have_text("model.glb")
    canvas = page.locator("#filePreview canvas").element_handle()
    (prev if prev.is_enabled() else nxt).click()
    expect(title).not_to_have_text("model.glb")
    assert canvas.evaluate("el=>!el.isConnected")
    close.click()

    def matches(route):
        response = route.fetch()
        data = response.json()
        data["results"].sort(key=lambda r: r["name"])
        for item in data["results"]:
            if item["name"] == "nav-film.mp4":
                item["match_time"] = 1.75
            if item["name"] == "nav-book.pdf":
                item["match_page"] = 2
        route.fulfill(response=response, json=data)

    page.route("**/api/search?*", matches)
    page.goto(base + "/#search")
    page.locator("#mainSearchInput").fill("nav")
    page.locator("#mainSearchInput").press("Enter")
    results = page.locator("#searchResults .result-row")
    expect(results).to_have_count(4)
    results.nth(2).dblclick()
    expect(title).to_have_text("nav-photo.png")
    prev.click()
    expect(title).to_have_text("nav-film.mp4")
    video = page.locator("#filePreview video")
    page.wait_for_function("()=>Math.abs(document.querySelector('#filePreview video')?.currentTime-1.75)<.15")
    video.press("ArrowLeft")
    expect(active).to_have_text("2 / 4")
    transcript = page.locator("#manualTranscript")
    transcript.fill("校正")
    prev.click()
    page.locator("#dialogCancel").click()
    expect(transcript).to_have_value("校正")
    transcript.fill("")
    player = video.element_handle()
    video.evaluate("v=>{v.muted=true;return v.play()}")
    prev.click()
    expect(title).to_have_text("nav-book.pdf")
    assert player.evaluate("v=>v.paused && !v.isConnected && !v.hasAttribute('src')")
    page_number = page.locator("#documentPages input")
    expect(page_number).to_have_value("2")
    page_number.press("ArrowRight")
    expect(active).to_have_text("1 / 4")
    if output:
        page.screenshot(path=output / "file-document.png")
    nxt.click()
    expect(page.locator("#documentPages")).to_be_hidden()
    page.wait_for_function("()=>Math.abs(document.querySelector('#filePreview video')?.currentTime-1.75)<.15")
    if output:
        page.wait_for_function("()=>document.querySelector('#filePreview video')?.readyState>=2")
        page.screenshot(path=output / "file-video.png")
    close.click()
    page.goto(base + f"/#library?file={ids[2]}")
    expect(title).to_have_text(files[ids[2]])
    expect(page.locator("#fileModal")).to_be_visible()
    expect(page.locator("#fileNavigation")).to_be_hidden()
    page.keyboard.press("ArrowRight")
    expect(title).to_have_text(files[ids[2]])
    close.click()
    assert not errors, errors
    print("Inspector, 390px list, search annotations at 1.75s and page 2, focused controls, playback disposal, direct link OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    expect.set_options(timeout=20000)
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as service, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium, args=["--enable-unsafe-swiftshader"])
        verify(*service, browser, args.output)
        browser.close()
