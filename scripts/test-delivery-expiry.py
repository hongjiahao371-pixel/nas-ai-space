"""Check a real expiring customer link, including a browser with a skewed wall clock."""
import argparse
import runpy
import secrets
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def verify(client, base, chrome, output):
    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "producer", "password": secrets.token_urlsafe(24), "display_name": "制片",
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = api("POST", "/api/projects", json={"name": "海岸摄影"})["id"]
    root = f"/api/projects/{project}"
    source = api("POST", "/api/uploads", headers={"X-Filename": "brief.txt"}, content=b"cut")["file"]["id"]
    asset = api("POST", root + "/assets", json={"title": "夏日海岸", "file_id": source})

    def share(name, deadline=None, download=False):
        return api("POST", root + "/shares", json={
            "name": name, "asset_id": asset["id"], "can_download": download,
            "expires_at": deadline.isoformat() if deadline else None,
        })

    if output:
        output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width": 1365, "height": 920})
        customer = browser.new_context()
        guest = customer.request
        view = customer.new_page()
        view.on("pageerror", lambda error: errors.append(str(error)))
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base + "/assets/styles.css")
        page.evaluate("""t => {localStorage.setItem('nasAiToken', t);
                       localStorage.setItem('nasAiOnboardingDismissed', '1')}""", token)
        now = datetime.now(timezone.utc)
        page.clock.set_fixed_time(now + timedelta(days=90))
        view.clock.set_fixed_time(now - timedelta(days=90))
        permanent = share("长期审阅")
        future = share("下月定稿", now + timedelta(days=30))
        short = share("临时选片", datetime.now(timezone.utc) + timedelta(seconds=9), download=True)

        def access(item):
            return guest.post(base + "/api/public/shares/" + item["token"], data={}).status

        def row(item):
            return page.locator(f'[data-delivery-id="{item["id"]}"]')

        def toggle(item):
            return row(item).locator("[data-toggle-delivery]")

        page.goto(base + "/#deliveries")
        summary = page.locator("#deliverySummary")
        expect(summary).to_contain_text("3 个正在生效")
        expect(summary.locator("strong").nth(1)).to_have_text("1")
        assert access(short) == 200
        view.goto(base + short["url"])
        expect(view.locator("#publicShareTitle")).to_have_text("临时选片")
        expect(view.locator("#publicAssets .public-asset")).to_have_count(1)
        expect(view.locator("#publicAssets .public-download a")).to_have_count(1)
        row(short).locator("[data-delivery-settings]").click()
        page.locator("#deliveryVerify summary").click()
        original = page.locator("#deliveryVerifyForm [name=original]")
        original.fill(base + short["url"])
        page.locator("#deliveryVerifyForm button").click()
        expect(page.locator("#deliveryVerified")).to_be_visible()
        expect(row(short)).to_contain_text("已启用")
        expect(row(short)).to_contain_text("已过期", timeout=16000)
        expect(view.locator("#publicAssets")).to_contain_text("分享已过期")
        expect(view.locator("#publicAssets .public-asset, #publicAssets a, #publicAssets iframe")).to_have_count(0)
        expect(view.locator("#publicShareTitle")).to_have_text("素材审阅")
        expect(view.locator("#publicShareDescription")).to_be_empty()
        expect(page.locator("#deliveryVerify")).to_be_hidden()
        assert not original.input_value() and not page.locator("#deliveryVerified input").input_value()
        assert not page.locator("#deliveryVerified img").get_attribute("src")
        if output:
            view.screenshot(path=output / "guest-expired.png")
        page.locator("#deliverySettingsModal [data-close]").click()
        expect(summary).to_contain_text("2 个正在生效")
        expect(summary.locator("strong").nth(1)).to_have_text("0")
        expect(row(short).locator("[data-delivery-watermark],[data-edit-share-cloud]")).to_have_count(0)
        assert access(short) == 404 and access(future) == access(permanent) == 200
        if output:
            page.locator("#view-deliveries").screenshot(path=output / "expired.png")
        toggle(short).click()
        page.locator("#dialogCancel").click()
        expect(toggle(short)).to_have_text("关闭链接")
        toggle(short).click()
        page.locator("#dialogConfirm").click()
        expect(row(short)).to_contain_text("已过期 · 已关闭")
        expect(toggle(short)).to_have_count(0)
        path = f'/api/shares/{short["id"]}/enabled?enabled=true'
        assert client.put(path).status_code == 409 and access(short) == 404
        toggle(future).click()
        page.locator("#dialogConfirm").click()
        expect(summary).to_contain_text("1 个正在生效")
        assert access(future) == 404
        toggle(future).click()
        expect(summary).to_contain_text("2 个正在生效")
        assert access(future) == 200
        page.reload()
        expect(row(short)).to_contain_text("已过期 · 已关闭")
        expect(row(permanent)).to_contain_text("长期有效")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.locator("#view-deliveries").evaluate("el => el.scrollWidth <= el.clientWidth")
        if output:
            page.locator("#view-deliveries").screenshot(path=output / "closed-mobile.png")
        row(short).locator("[data-open-project-delivery]").click()
        expect(page.locator("#shareForm")).to_be_visible()
        expect(page.locator('#shareForm [name="scope"]')).to_have_value("asset")
        expect(page.locator('#shareForm [name="asset_id"]')).to_have_value("")
        assert len(api("GET", root)["shares"]) == 3 and not errors, errors
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, url, _):
        verify(client, url, args.chromium, args.output)
    print("Delivery expiry, clock skew, active counts, close and fresh link scope verified")
