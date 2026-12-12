"""Verify watermark editing, confirmation and ticket revocation in separate browser contexts."""
import argparse
from io import BytesIO
import json
from pathlib import Path
import runpy
import secrets
import tempfile

from PIL import Image
from playwright.sync_api import expect, sync_playwright


def verify(client, base, browser, output):
    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        assert response.is_success, f"Local service returned {response.status_code}"
        return response.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "owner", "display_name": "制片人", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = api("POST", "/api/projects", json={"name": "品牌摄影"})["id"]
    prefix = f"/api/projects/{project}"
    image = BytesIO()
    Image.new("RGB", (640, 360), "white").save(image, format="PNG")
    file = api("POST", "/api/uploads", headers={"X-Filename": "proof.png"}, content=image.getvalue())["file"]
    asset = api("POST", prefix + "/assets", json={"file_id": file["id"], "title": "封面样稿"})
    share = api("POST", prefix + "/shares", json={
        "asset_id": asset["id"], "version_id": asset["cover_version_id"], "name": "封面样稿 · 客户确认",
        "file_watermark": True, "can_download": True, "watermark_text": "FIRST STAMP",
        "watermark_position": "tl", "watermark_scale": 36,
    })
    sid = share["id"]
    settings, progress = f"/api/shares/{sid}/settings", f"/api/shares/{sid}/watermarks"
    before = api("GET", settings)
    page = browser.new_page(viewport={"width": 1280, "height": 1060})
    guest = browser.new_page(viewport={"width": 1024, "height": 768})
    errors, patches = [], []
    for tab in (page, guest):
        tab.on("pageerror", lambda error: errors.append(error.name))
    page.on("request", lambda req: patches.append(True) if req.method == "PATCH" and req.url.endswith(settings) else None)
    page.goto(base + "/assets/styles.css")
    page.evaluate("""t => {localStorage.setItem('nasAiToken', t);
                   localStorage.setItem('nasAiOnboardingDismissed', '1')}""", token)
    page.goto(base + "/#deliveries")
    manage = page.locator(f'[data-delivery-settings="{sid}"]')
    modal = page.locator("#deliverySettingsModal")
    form = modal.locator("#deliverySettingsForm")
    text = form.locator("[name=watermark_text]")
    position = form.locator("[name=watermark_position]")
    save = form.locator("button.primary")
    close = modal.locator("[data-close]")
    panel = modal.locator("#settingsWatermarkProgress")

    def capture(name):
        if output:
            private = modal.locator("#deliveryVerify[open] input, #deliveryVerify[open] img")
            page.screenshot(path=output / f"{name}.png", mask=[private], animations="disabled")

    def check_ready(label, side):
        expect(text).to_have_value(label)
        expect(position).to_have_value(side)
        expect(panel).to_contain_text("文件水印已就绪 · 1 / 1", timeout=45000)
        expect(panel.locator("progress")).to_have_js_property("value", 1)
        expect(modal.locator("#deliveryVerify")).to_be_visible()
        report = api("GET", progress)
        assert report["ready"] == report["total"] == 1 and not report["failed"]
        return {key: report[key] for key in ("total", "ready", "pending", "failed")}

    def inspect_guest(stage, side):
        with guest.expect_response(lambda r: r.request.method == "POST" and "/api/public/shares/" in r.url) as visit:
            guest.goto(base + share["url"])
        assert visit.value.status == 200
        version = visit.value.json()["assets"][0]["versions"][0]
        assert version["watermark_status"] == "ready"
        tickets = [base + version[key] for key in ("media_url", "download_url")]
        photo = guest.locator(".public-asset-stage img")
        expect(photo).to_have_js_property("naturalWidth", 640)
        assert photo.evaluate("img => img.currentSrc") == tickets[0]
        if output:
            photo.screenshot(path=output / f"guest-{stage}.png")
        copies = [guest.request.get(ticket) for ticket in tickets]
        assert all(response.status == 200 for response in copies)
        assert copies[0].body() == copies[1].body() != image.getvalue()
        gray = Image.open(BytesIO(copies[0].body())).convert("L")
        corners = [(0, 0, 320, 180), (320, 180, 640, 360)]
        dark = [sum(gray.crop(box).histogram()[:150]) for box in corners]
        assert dark[side] > 100 and dark[1 - side] == 0, dark
        return tickets, dark

    manage.click()
    check_ready("FIRST STAMP", "tl")
    old, first = inspect_guest("before", 0)
    text.fill("UNSAVED")
    position.select_option("br")
    close.click()
    manage.click()
    check_ready("FIRST STAMP", "tl")
    capture("reopened")
    text.fill("FINAL STAMP")
    position.select_option("br")
    save.click()
    expect(page.locator("#dialogTitle")).to_contain_text("重新生成文件水印")
    capture("confirm")
    page.locator("#dialogCancel").click()
    expect(page.locator("#dialogModal")).to_be_hidden()
    expect(text).to_have_value("FINAL STAMP")
    assert not patches and api("GET", settings)["revision"] == before["revision"]
    kept = [guest.request.get(ticket).status for ticket in old]
    assert kept == [200, 200]

    # Wait for the new progress request so the previous 1/1 cannot satisfy this check.
    save.click()
    with page.expect_response(lambda r: r.url.endswith(progress)) as refresh, \
            page.expect_response(lambda r: r.request.method == "PATCH" and r.url.endswith(settings)) as changed:
        page.locator("#dialogConfirm").click()
    assert changed.value.status == 200 and changed.value.json()["watermark_reprocessing"]
    assert refresh.value.status == 200 and len(patches) == 1
    first_refresh = refresh.value.json()
    if not first_refresh["ready"]:
        assert first_refresh["active"] and first_refresh["pending"] == 1
        capture("preparing")
    revoked = [guest.request.get(ticket).status for ticket in old]
    assert revoked == [403, 403]
    final = check_ready("FINAL STAMP", "br")
    capture("updated")
    _, last = inspect_guest("after", 1)
    close.click()
    page.set_viewport_size({"width": 390, "height": 932})
    manage.click()
    check_ready("FINAL STAMP", "br")
    assert modal.locator(".modal-card").evaluate("el => el.scrollWidth <= el.clientWidth")
    if output:
        expect(page.locator("#toast.show")).to_be_hidden()
    capture("mobile")
    assert not errors, errors
    if output:
        (output / "result.json").write_text(json.dumps({
            "reopened_without_saving": True, "cancelled_ticket_status": kept,
            "confirmed_patches": len(patches), "revoked_ticket_status": revoked,
            "dark_pixels_top_left_bottom_right": {"before": first, "after": last},
            "first_refresh": {key: first_refresh[key] for key in final},
            "progress": final, "mobile_width": 390, "page_errors": errors,
        }, indent=2) + "\n")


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
        verify(server[0], server[1], browser, args.output)
        browser.close()
    print("PASS: reopened settings, cancelled and confirmed changes, verified new image and revoked old tickets")
