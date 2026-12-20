"""Verify the customer handoff text on a disposable NAS. Capture instead of replacing the user's clipboard."""
import argparse
import runpy
import secrets
import tempfile
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect, sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def verify(client, base, options):
    def api(method, url, **kwargs):
        result = client.request(method, url, **kwargs)
        result.raise_for_status()
        return result.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "review-owner", "display_name": "制片", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = api("POST", "/api/projects", json={"name": "海岸拍摄"})["id"]
    root = f"/api/projects/{project}"
    preview = BytesIO()
    Image.new("RGB", (600, 400), "#296987").save(preview, format="PNG")
    source = api("POST", "/api/uploads", headers={"X-Filename": "private.png"}, content=preview.getvalue())["file"]["id"]
    asset = api("POST", root + "/assets", json={"title": "内部标题", "file_id": source})
    with sync_playwright() as pw:
        engines = ["firefox"] if options.firefox_only else ["chromium"] + (["firefox"] if options.firefox else [])
        for engine in engines:
            browser = pw.firefox.launch() if engine == "firefox" else pw.chromium.launch(executable_path=options.chromium)
            page = browser.new_page(viewport={"width": 1365, "height": 920}, timezone_id="Asia/Shanghai")
            errors = []
            page.set_default_timeout(20000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("request", lambda r: errors.append("unexpected non-local request")
                    if not r.url.startswith((base + "/", "data:", "blob:")) else None)
            page.add_init_script("""
                window.notes = [];
                Object.defineProperty(navigator, 'clipboard', {value: {writeText: async text => {
                    if (window.manualCopy) throw new Error('Manual copy only');
                    notes.push(text);
                }}});
                document.execCommand = () => false;
            """)
            page.goto(base + "/assets/styles.css")
            page.evaluate("""token=>{localStorage.setItem('nasAiToken',token);
                              localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
            page.goto(base + f"/#project?project={project}")
            page.locator("#projectShareButton").click()
            form = page.locator("#shareForm")
            name = form.locator("[name=name]")
            name.fill("海岸客户审阅")
            code = secrets.token_hex(8)
            form.locator("[name=access_code]").fill(code)
            form.locator("[name=share_origin]").fill("https://192.168.10.22:8844")
            form.locator("[name=expires_at]").fill("2099-09-21T12:30")
            form.locator('[name=visible_fields][value=rating]').check()
            form.locator('[name=editable_fields][value=rating]').check()
            with page.expect_response(lambda r: r.url.endswith(root + "/shares") and r.request.method == "POST") as saved:
                form.locator("button.primary").click()
            share = saved.value.json()
            box = page.locator("#shareCreated")
            copy = box.locator("[data-copy-note]")
            box.locator("#copyShareLink").click()
            assert page.evaluate("notes[0]") == share["public_url"]
            copy.click()
            page.wait_for_function("() => notes.length === 2")
            message = page.evaluate("notes[1]")
            assert all(t in message for t in ["海岸客户审阅", share["public_url"], "访问码将单独发送",
                "2099", "12:30", "GMT+8", "可评论", "不可下载", "可打星选片", "局域网", "VPN"])
            assert all(t not in message for t in [code, "内部标题", "private.png"])
            assert not page.evaluate("v=>JSON.stringify([localStorage,sessionStorage]).includes(v)", code)
            page.evaluate("window.manualCopy=true")
            copy.click()
            manual = box.locator("[data-share-note]")
            expect(manual).to_be_visible()
            assert manual.input_value() == message
            def capture(container, filename, link_token, extra):
                if not options.output:
                    return
                container.scroll_into_view_if_needed()
                # Keep the real customer text visible while redacting its bearer token.
                control = container.locator("[data-share-note]")
                text = control.input_value()
                control.evaluate("(el,v)=>{el.value=v;el.blur()}", text.replace(link_token, "…"))
                try:
                    page.screenshot(path=options.output / f"{filename}-{engine}.png", mask_color="#64748b",
                                    mask=[container.locator("input"), container.locator("img"), extra])
                finally:
                    control.evaluate("(el,v)=>{el.value=v}", text)

            capture(box, "share-note", share["token"], form.locator("[name=access_code]"))
            name.fill("修改分享名称")
            expect(box).to_be_hidden()
            assert not manual.input_value() and not box.locator("input").input_value()
            page.locator("#shareModal [data-close]").first.click()
            print(engine, "PASS new link, clipboard payload, timezone, LAN, private data, manual fallback, invalidation")

            def new_link(**kwargs):
                return api("POST", root + "/shares", json={"name": "定稿查看", "asset_id": asset["id"],
                    "version_id": asset["cover_version_id"], "can_comment": False, "can_download": True, **kwargs})

            def recover(link):
                page.goto(base + "/#deliveries")
                page.locator(f'[data-delivery-id="{link["id"]}"] [data-delivery-settings]').click()
                page.locator("#deliveryVerify > summary").click()
                panel = page.locator("#deliveryVerifyForm")
                panel.locator("[name=original]").fill(base + link["url"])
                panel.locator("[name=share_origin]").fill("https://review.example")
                panel.locator("button").click()
                expect(result).to_be_visible()
                return panel

            locked = new_link()
            result = page.locator("#deliveryVerified")
            note = result.locator("[data-copy-note]")
            panel = recover(locked)
            page.set_viewport_size({"width": 360, "height": 800})
            page.evaluate("window.manualCopy=true")
            note.click()
            manual = result.locator("[data-share-note]")
            expect(manual).to_be_visible()
            message = manual.input_value()
            assert all(t in message for t in ["https://review.example" + locked["url"], "未设置到期时间",
                                               "指定版本 V1", "不可评论", "可下载原文件"])
            assert all(t not in message for t in ["选片", "访问码", "局域网", base])
            assert result.evaluate("el=>el.scrollWidth<=el.clientWidth")
            capture(result, "share-note-narrow", locked["token"], panel.locator("[name=original]"))
            panel.locator("[name=share_origin]").fill(base)
            expect(result).to_be_hidden()
            panel.locator("button").click()
            note.click()
            expect(page.locator("#toast")).to_contain_text("本机地址")
            expect(manual).to_be_hidden()
            panel.locator("[name=share_origin]").fill("https://review.example")
            panel.locator("button").click()
            expect(result).to_be_visible()
            settings = f"/api/shares/{locked['id']}/settings"
            requests = []
            page.route("**" + settings, lambda route: requests.append(route))
            with page.expect_request("**" + settings):
                note.click()
            page.locator("#deliverySettingsForm [name=can_download]").uncheck()
            expect(result).to_be_hidden()
            requests.pop().continue_()
            page.unroute("**" + settings)
            assert not manual.input_value()
            panel.locator("button").click()
            expect(result).to_be_visible()
            api("PATCH", settings, json={"revision": api("GET", settings)["revision"], "name": "不同的交付名称"})
            note.click()
            expect(result).to_be_hidden()
            expect(page.locator("#toast")).to_contain_text("设置已变更")
            assert not manual.input_value()
            print(engine, "PASS verified URL, version, download, mobile, loopback, in-flight edit, changed revision")

            page.locator("#deliverySettingsModal [data-close]").first.click()
            stamped = new_link(file_watermark=True, watermark_text="客户审阅")
            page.reload()
            recover(stamped)
            page.evaluate("window.manualCopy=true")
            note.click()
            expect(manual).to_be_visible()
            assert "可下载水印副本" in manual.input_value() and "可下载原文件" not in manual.input_value()
            print(engine, "PASS watermarked download wording and ready copies")

            page.locator("#deliverySettingsModal [data-close]").first.click()
            # Leave headroom for reloading the whole dashboard on slow CI machines.
            live = new_link(expires_at=(datetime.now(timezone.utc) + timedelta(seconds=28)).isoformat())
            page.reload()
            recover(live)
            page.evaluate("window.manualCopy=true")
            note.click()
            expect(manual).to_be_visible()
            expect(result).to_be_hidden(timeout=35000)
            assert not manual.input_value() and not result.locator("input").input_value()
            assert not errors, errors
            print(engine, "PASS automatic expiry and cleanup, local-only requests")
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--firefox-only", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work, private_app(Path(work)) as (client, base, library):
        verify(client, base, args)
