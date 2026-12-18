"""Check edits and owner-supplied link recovery against a real temporary service."""
import argparse
import runpy
import secrets
import tempfile
from pathlib import Path

import cv2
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
    for i, title in enumerate(("A · 灯塔", "B · 日落", "C · 海岸")):
        source = api("POST", "/api/uploads", headers={"X-Filename": f"cut-{i}.txt"}, content=title.encode())
        api("POST", root + "/assets", json={"title": title, "file_id": source["file"]["id"]})

    def share(name, **kwargs):
        return api("POST", root + "/shares", json={"name": name, **kwargs})

    code = secrets.token_hex(5)
    first = share("海岸初选", access_code=code, can_comment=False, visible_fields=["rating", "description"],
                  editable_fields=["rating"])
    other = share("内部选片")
    sid = first["id"]
    path = f"/api/shares/{sid}/settings"
    before = api("GET", path)
    assert before["active"] and before["asset_count"] == 3
    if output:
        output.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width": 1365, "height": 920})
        page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
        errors, external = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.context.on("request", lambda req: external.append(True) if req.url.startswith("https://review.example") else None)
        page.goto(base + "/assets/styles.css")
        page.evaluate("""t => {localStorage.setItem('nasAiToken', t);
                       localStorage.setItem('nasAiOnboardingDismissed', '1')}""", token)
        page.goto(base + "/#deliveries")
        row = page.locator(f'[data-delivery-id="{sid}"]')
        modal = page.locator("#deliverySettingsModal")
        form = modal.locator("#deliverySettingsForm")
        result = modal.locator("#deliveryVerified")
        verify_form = modal.locator("#deliveryVerifyForm")
        name = form.locator("[name=name]")
        close = modal.locator("[data-close]")
        manage = row.locator("[data-delivery-settings]")
        manage.click()
        expect(name).to_have_value("海岸初选")
        info = modal.locator("#deliverySettingsSummary")
        for text in ["整个项目", "3 项", "需访问码", "不可评论", "评级", "不可下载"]:
            expect(info).to_contain_text(text)
        expect(modal.locator("#removeDelivery")).to_be_hidden()
        if output:
            page.screenshot(path=output / "settings.png")
        # Another manager changes the same share. A stale form must not win.
        api("PATCH", path, json={"name": "异地制片已更新", "revision": before["revision"]})
        name.fill("旧表单")
        form.locator(".primary").click()
        expect(modal.locator("#deliverySettingsStatus")).to_contain_text("刷新")
        modal.locator("#reloadDeliverySettings").click()
        expect(name).to_have_value("异地制片已更新")
        name.fill("海岸终审")
        form.locator("[name=layout]").select_option("grid")
        form.locator("[name=sort]").select_option("name")
        form.locator(".primary").click()
        expect(row.locator("b").first).to_have_text("海岸终审")
        after = api("GET", path)
        assert after == {**before, "name": "海岸终审", "layout": "grid", "sort": "name", "revision": after["revision"]}
        modal.locator("#deliveryVerify > summary").click()
        original = verify_form.locator("[name=original]")
        origin = verify_form.locator("[name=share_origin]")
        submit = verify_form.locator("button")
        original.fill(base + other["url"])
        submit.click()
        expect(modal.locator("#deliveryVerifyStatus")).to_contain_text("不匹配")
        expect(result).to_be_hidden()
        original.fill(base + first["url"] + "?invalid=1")
        submit.click()
        expect(modal.locator("#deliveryVerifyStatus")).to_contain_text("不要包含参数")
        original.fill(base + first["url"])
        origin.fill("https://review.example")
        submit.click()
        expect(result).to_be_visible()
        target = "https://review.example" + first["url"]
        assert result.locator("input").input_value() == target
        with page.expect_download() as download:
            result.locator("a[download]").click()
        assert cv2.QRCodeDetector().detectAndDecode(cv2.imread(str(download.value.path())))[0] == target
        result.locator("#copyVerifiedLink").click()
        assert page.evaluate("navigator.clipboard.readText()") == target
        page.evaluate("navigator.clipboard.writeText('')")
        with page.expect_popup() as opened:
            result.locator("[data-preview]").click()
        guest = opened.value
        expect(guest.locator("#publicAccessForm")).to_be_visible()
        assert guest.url == base + first["url"] and not external
        expect(guest.locator(".public-asset")).to_have_count(0)
        guest.locator("#publicAccessForm input").fill(code)
        guest.locator("#publicAccessForm button").click()
        expect(guest.locator("#publicShareTitle")).to_have_text("海岸终审")
        expect(guest.locator(".public-grid h2")).to_have_text(["A · 灯塔", "B · 日落", "C · 海岸"])
        expect(guest.locator("[data-public-comment-form]")).to_have_count(0)
        if output:
            guest.screenshot(path=output / "guest.png")
        guest.close()
        origin.fill(base)
        expect(result).to_be_hidden()
        assert result.locator("input").input_value() == ""
        submit.click()
        expect(result).to_be_visible()
        page.set_viewport_size({"width": 320, "height": 720})
        assert modal.locator(".modal-card").evaluate("el=>el.scrollWidth <= el.clientWidth")
        if output:
            page.screenshot(path=output / "mobile.png", mask=[original, result.locator("input"), result.locator("img")])
        close.click()
        assert not original.input_value() and not result.locator("input").input_value()
        assert not result.locator("img").get_attribute("src") and not result.locator("[data-preview]").get_attribute("href")
        assert page.evaluate("t => !JSON.stringify([localStorage, sessionStorage]).includes(t)", first["token"])
        page.set_viewport_size({"width": 1365, "height": 920})
        row.locator("[data-toggle-delivery]").click()
        page.locator("#dialogConfirm").click()
        expect(row).to_contain_text("已关闭")
        manage.click()
        remove = modal.locator("#removeDelivery")
        expect(remove).to_be_visible()
        expect(modal.locator("#deliveryVerify")).to_be_hidden()
        remove.click()
        page.locator("#dialogCancel").click()
        assert not api("GET", path)["enabled"]
        remove.click()
        page.locator("#dialogConfirm").click()
        expect(row).to_have_count(0)
        assert client.get(path).status_code == 404
        assert client.post("/api/public/shares/" + first["token"], json={"access_code": code}).status_code == 404
        assert len(api("POST", "/api/public/shares/" + other["token"], json={})["assets"]) == 3
        # Preview a new link even when the destination host is not reachable.
        page.goto(base + f"/#project?project={project}")
        page.locator("#projectShareButton").click()
        creator = page.locator("#shareForm")
        creator.locator("[name=name]").fill("新建预览")
        creator.locator("[name=share_origin]").fill("https://review.example")
        creator.locator("button.primary").click()
        created = page.locator("#shareCreated")
        with page.expect_popup() as opened:
            created.locator("[data-preview]").click()
        expect(opened.value.locator("#publicShareTitle")).to_have_text("新建预览")
        opened.value.close()
        page.locator("#shareModal [data-close]").click()
        assert not created.locator("input").input_value() and not created.locator("[data-preview]").get_attribute("href")
        assert not errors and not external, errors
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, url, _):
        verify(client, url, args.chromium, args.output)
    print("Link verification, QR download, access code, preview, concurrency, settings and deletion passed")
