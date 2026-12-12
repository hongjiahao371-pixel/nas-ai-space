"""Exercise watermarked delivery before the first visit, failure recovery and revocation."""
import argparse
from io import BytesIO
import json
from pathlib import Path
import runpy
import secrets
import tempfile
import time
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright


def wait_for(fn, seconds=45):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(.15)
    raise AssertionError("Timed out waiting for delivery")


def verify(client, base, library, browser, output):
    def request(method, url, **kwargs):
        response = client.request(method, url, **kwargs)
        response.raise_for_status()
        return response.json()

    def capture(panel, name):
        if output:
            panel.screenshot(path=output / name)

    token = request("POST", "/api/auth/bootstrap", json={
        "username": "owner", "display_name": "Delivery", "password": secrets.token_urlsafe(28),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = request("POST", "/api/projects", json={"name": "样片交付"})["id"]
    prefix = f"/api/projects/{project}"
    folder = library / "art"
    folder.mkdir()
    good, bad = folder / "main.png", folder / "proof.png"
    Image.new("RGB", (640, 360), "white").save(good)
    original = good.read_bytes()
    bad.write_bytes(b"broken PNG")
    lid = request("POST", "/api/libraries", json={"name": "出样", "path": str(folder)})["id"]
    request("POST", f"/api/libraries/{lid}/discover")

    def files():
        rows = request("GET", f"/api/files?library_id={lid}")["items"]
        return {row["name"]: row["id"] for row in rows} if len(rows) == 2 else None

    ids = wait_for(files)
    for name, title in [("main.png", "主视觉"), ("proof.png", "待修复样张")]:
        request("POST", prefix + "/assets", json={"file_id": ids[name], "title": title})
    page = browser.new_page(viewport={"width": 1280, "height": 880})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base + "/assets/styles.css")
    page.evaluate("""t => {
        localStorage.setItem('nasAiToken', t);
        localStorage.setItem('nasAiOnboardingDismissed','1');
    }""", token)
    page.goto(base + f"/#project?project={project}")
    page.locator("#projectShareButton").click()
    form = page.locator("#shareForm")
    form.locator("[name=name]").fill("品牌发布会 · 第一轮交付")
    form.locator("[name=watermark_text]").fill("QA PROOF")
    form.locator("[name=file_watermark]").check()
    form.locator("[name=can_download]").check()
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(prefix + "/shares")) as created:
        form.locator("button.primary").click()
    share = created.value.json()
    assert share["watermark_task_id"]
    endpoint = f"/api/shares/{share['id']}/watermarks"
    panel = page.locator("#shareWatermarkProgress")
    expect(panel.locator("[data-retry-watermarks]")).to_be_visible(timeout=45000)
    expect(panel).to_contain_text("待修复样张")
    expect(panel).to_contain_text("1 / 2")
    link = page.locator("#shareCreated input").input_value()
    assert urlsplit(link).netloc == urlsplit(base).netloc
    before = request("GET", endpoint)
    assert before["failed"] == before["ready"] == 1 and not before["active"]
    assert request("GET", prefix)["shares"][0]["last_access_at"] is None
    capture(panel, "failed.png")
    page.locator("#shareModal [data-close]").first.click()
    page.goto(base + "/#deliveries")
    page.locator(f"[data-delivery-watermark='{share['id']}']").click()
    details = page.locator("#deliveryWatermarkProgress")
    expect(details).to_contain_text("待修复样张")
    page.set_viewport_size({"width": 390, "height": 820})
    assert page.evaluate("document.documentElement.scrollWidth<=390")
    capture(page.locator("#watermarkModal .modal-card"), "narrow.png")
    guest = browser.new_context()
    public_path = base + "/api/public/shares/" + link.rsplit("/", 1)[-1]
    body = guest.request.post(public_path, data={}).json()
    versions = {asset["title"]: asset["versions"][0] for asset in body["assets"]}
    missing = versions["待修复样张"]
    assert not missing["media_url"] and not missing["download_url"]
    good_download = versions["主视觉"]["download_url"]
    media = guest.request.get(base + good_download)
    assert media.ok and media.body() != original
    assert Image.open(BytesIO(media.body())).convert("L").getextrema()[0] < 170
    Image.new("RGB", (640, 360), "orange").save(bad)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(endpoint)) as retry:
        details.locator("[data-retry-watermarks]").click()
    assert retry.value.status == 202
    expect(details).to_contain_text("2 / 2", timeout=45000)
    expect(details.locator("[data-retry-watermarks]")).to_be_hidden()
    capture(page.locator("#watermarkModal .modal-card"), "ready.png")
    after = request("GET", endpoint)
    assert after["ready"] == after["total"] == 2 and not after["failed"]
    body = guest.request.post(public_path, data={}).json()
    assert all(asset["versions"][0]["watermark_status"] == "ready" for asset in body["assets"])
    assert good.read_bytes() == original
    request("PUT", f"/api/shares/{share['id']}/enabled?enabled=false")
    assert guest.request.get(base + good_download).status == 403
    guest.close()
    assert not errors, errors
    if output:
        (output / "result.json").write_text(json.dumps({
            "before_first_visit": before, "recovered": after, "failed_asset_urls_omitted": True,
            "verified_pixels": True, "mobile_width": 390, "revoked_status": 403,
        }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as folder, private_app(Path(folder)) as server, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        verify(*server, browser, args.output)
        browser.close()
    print("Watermarked files before first visit, manager retry and revoked access verified")
