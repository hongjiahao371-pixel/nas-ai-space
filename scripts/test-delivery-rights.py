"""Exercise a producer and an unprivileged visitor on the same link, including a paused upload."""
import argparse
import io
import runpy
import secrets
import sqlite3
import tempfile
import time
from pathlib import Path

import httpx
from PIL import Image
from playwright.sync_api import expect, sync_playwright


def seed(client):
    def create(path, **kwargs):
        response = client.post(path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = create("/api/auth/bootstrap", json={
        "username": "producer", "password": secrets.token_urlsafe(24), "display_name": "制片",
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = create("/api/projects", json={"name": "海岸摄影"})["id"]
    root = f"/api/projects/{project}"
    data = io.BytesIO()
    Image.new("RGB", (640, 360), "#296680").save(data, "PNG", compress_level=0)
    image = data.getvalue()
    source = create("/api/uploads", headers={"X-Filename": "private-name.png"}, content=image)
    asset = create(root + "/assets", json={"title": "海湾 · 初选", "file_id": source["file"]["id"]})
    link = create(root + "/shares", json={"name": "客户选片", "can_comment": True, "can_download": True,
                  "visible_fields": ["rating", "description", "metadata"], "editable_fields": ["rating"]})
    return token, link, asset["id"], image


def verify(client, base, work, chrome, output):
    token, link, aid, image = seed(client)
    sid = link["id"]
    api = "/api/public/shares/" + link["token"]
    settings = f"/api/shares/{sid}/settings"
    before = client.get(settings).json()

    def photo(tab, name):
        if output:
            expect(tab.locator("#toast")).to_have_css("opacity", "0")
            output.mkdir(exist_ok=True, parents=True)
            tab.screenshot(path=output / (name + ".png"))

    with sync_playwright() as pw, httpx.Client(base_url=base, trust_env=False, timeout=30) as public:
        browser = pw.chromium.launch(executable_path=chrome)
        manager = browser.new_page(viewport={"width": 1280, "height": 950})
        guest = browser.new_page(viewport={"width": 390, "height": 844})
        errors = []
        for tab in (guest, manager):
            tab.on("pageerror", lambda e: errors.append(str(e)))
            tab.set_default_timeout(6500)
        manager.goto(base + "/assets/styles.css")
        manager.evaluate("""t=>{localStorage.setItem("nasAiToken",t);
                            localStorage.setItem("nasAiOnboardingDismissed","1")}""", token)
        manager.goto(base + "/#deliveries")
        manager.locator(f'[data-delivery-id="{sid}"] [data-delivery-settings]').click()
        form = manager.locator("#deliverySettingsForm")
        rights = form.locator("#deliveryRights")
        expect(rights).to_be_visible()
        guest.goto(base + link["url"])
        download = guest.locator(".public-download a")
        expect(download).to_be_visible()
        old_url = download.get_attribute("href")
        assert public.get(old_url).content == image
        editor = guest.locator(".public-field-editor")
        editor.locator("summary").click()
        editor.locator("select").select_option("5")
        editor.locator("button").click()
        expect(editor.locator("button")).to_be_hidden()
        assert client.get(f"/api/assets/{aid}").json()["rating"] == 5
        editor.locator("summary").click()
        editor.locator("select").select_option("2")
        response = public.post(api + "/comments", json={"guest_name": "客户", "body": "选这张", "asset_id": aid})
        assert response.status_code == 201
        cid = response.json()["id"]
        for key in ("can_download", "can_comment"):
            rights.locator(f"[name={key}]").uncheck()
        for key in ("rating", "description", "metadata"):
            rights.locator(f"[name=access_{key}]").select_option("hide")
        rights.locator("[name=access_status]").select_option("view")
        rights.scroll_into_view_if_needed()
        photo(manager, "rights")
        save = form.locator(".primary")
        save.click()
        expect(manager.locator("#dialogBody")).to_contain_text("关闭下载原文件")
        manager.locator("#dialogCancel").click()
        assert client.get(settings).json()["revision"] == before["revision"]
        save.click()
        folder = work / "data/comment-attachments"

        def slow_file():
            yield image[:65536]
            until = time.monotonic() + 4
            while not any(f.stat().st_size for f in folder.glob("*.part")):
                assert time.monotonic() < until, "server did not stream upload"
                time.sleep(.03)
            with manager.expect_response(lambda r: r.url.endswith(settings) and r.request.method == "PATCH") as saved:
                manager.locator("#dialogConfirm").click()
            assert saved.value.status == 200
            yield image[65536:]

        upload = public.post(f"{api}/comments/{cid}/attachments", headers={"X-Filename": "draft.png"},
                             content=slow_file())
        assert upload.status_code == 409 and "权限" in upload.text, upload.status_code
        assert not list(folder.iterdir())
        db = sqlite3.connect((work / "data/nas-ai-space.db").as_uri() + "?mode=ro", uri=True)
        try:
            assert not db.execute("SELECT 1 FROM comment_attachments WHERE comment_id=?", (cid,)).fetchone()
        finally:
            db.close()
        assert public.get(old_url).status_code == 403
        with guest.expect_response(lambda r: r.request.method == "PATCH") as result:
            editor.locator("button").click()
        assert result.value.status == 409
        expect(guest.locator("#publicAssets")).to_contain_text("权限已变更")
        expect(guest.locator(".public-asset")).to_have_count(0)
        photo(guest, "stale")
        guest.locator("[data-refresh-rights]").click()
        expect(guest.locator(".public-asset")).to_have_count(1)
        expect(guest.locator(".public-comment-list")).to_contain_text("选这张")
        expect(guest.locator(".public-field-editor, [data-public-comment-form], .public-download a")).to_have_count(0)
        photo(guest, "restricted")
        assert client.get(f"/api/assets/{aid}").json()["rating"] == 5
        manager.set_viewport_size({"width": 360, "height": 810})
        expect(manager.locator("#deliverySettingsSummary")).to_contain_text("不可下载")
        rights.locator("[name=access_rating]").select_option("edit")
        rights.locator("[name=can_download]").check()
        rights.scroll_into_view_if_needed()
        assert rights.evaluate("el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().right<=innerWidth")
        photo(manager, "mobile-rights")
        save.click()
        expect(manager.locator("#dialogBody")).to_contain_text("允许下载原文件")
        manager.locator("#dialogConfirm").click()
        expect(manager.locator("#deliverySettingsSummary")).to_contain_text("可下载原件")
        guest.reload()
        expect(download).to_be_visible()
        assert public.get(download.get_attribute("href")).content == image
        assert public.get(old_url).status_code == 403
        expect(guest.locator("[data-public-comment-form]")).to_have_count(0)
        editor.locator("summary").click()
        expect(editor.locator("select")).to_have_value("5")
        photo(guest, "reopened")
        assert not errors, errors
        print(browser.version, "guest rating, cancel, in-flight attachment rollback, stale form, mobile regrant passed")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, url, _):
        verify(client, url, Path(tmp), args.chromium, args.output)
