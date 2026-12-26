"""Verify public downloads after an actual app restart and changes to versions and access."""
import argparse
import io
from pathlib import Path
import runpy
import secrets
import subprocess
import tempfile
import time
from urllib.parse import urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def upload(client, color):
    image = io.BytesIO()
    Image.new("RGB", (640, 360), color).save(image, "PNG")
    response = client.post("/api/uploads", headers={"X-Filename":"product.png"}, content=image.getvalue())
    response.raise_for_status()
    return response.json()["file"]["id"], image.getvalue()


def hold_download(page, endpoint, link):
    # Delay only consumption of the real response. Let the browser handle the
    # actual requests and subsequent download, including the native video stream.
    page.evaluate("""endpoint => {
        const send = window.fetch;
        window.fetch = async (...args) => {
            if (new URL(args[0], location.href).href !== endpoint) return send(...args);
            window.fetch = send;
            const response = await send(...args);
            await new Promise(resolve => window.heldDownload = {resolve, ok:response.ok});
            return response;
        };
    }""", endpoint)
    link.click()
    expect(link).to_have_attribute("aria-busy", "true")
    deadline = time.monotonic() + 10
    while not page.evaluate("!!window.heldDownload"):
        assert time.monotonic() < deadline
        page.wait_for_timeout(25)
    assert page.evaluate("window.heldDownload.ok")
    return lambda: page.evaluate("window.heldDownload.resolve(); delete window.heldDownload")


def exercise(work, browser, name, output):
    owner = {"username":"manager", "password":secrets.token_urlsafe(24)}
    errors, received = [], []
    page = browser.new_page(viewport={"width":1024,"height":890})
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("download", lambda file: received.append(file))
    page.set_default_timeout(12000)
    with private_app(work) as (client, original, library):
        def post(path, **fields):
            result = client.post(path, json=fields)
            result.raise_for_status()
            return result.json()

        token = post("/api/auth/bootstrap", display_name="管理员", **owner)["token"]
        client.headers["Authorization"] = "Bearer " + token
        client.cookies.clear()
        pid = post("/api/projects", name="产品摄影")["id"]
        file_id, first = upload(client, "#306762")
        asset = post(f"/api/projects/{pid}/assets", file_id=file_id, title="夏季产品色卡")
        aid = asset["id"]
        def share(**fields):
            return post(f"/api/projects/{pid}/shares", name="新品交付", can_download=True,
                        can_comment=True, asset_id=aid, **fields)

        original_link = share(access_code="092148")
        locked = share(version_id=asset["cover_version_id"])
        stamped = share(file_watermark=True, watermark_text="DRAFT")
        deadline = time.monotonic() + 30
        while not client.get(f"/api/shares/{stamped['id']}/watermarks").json()["ready"]:
            assert time.monotonic() < deadline
            time.sleep(.2)
        page.goto(original + original_link["url"])
        page.locator("#publicAccessForm input").fill("092148")
        page.locator("#publicAccessForm button").click()
        button = page.locator(".public-download a")
        expect(button).to_be_visible()
        draft = page.locator("[data-public-comment-form] [name=body]")
        draft.fill("先核对下载，不清空我的草稿")
        old_ticket = button.get_attribute("href")
        assert client.get(old_ticket).content == first
    library.rename(work / "prior-library")
    with private_app(work, bind_port=urlsplit(original).port) as (client, base, _):
        assert base == original
        client.headers["Authorization"] = "Bearer " + client.post("/api/auth/login", json=owner).json()["token"]
        client.cookies.clear()
        assert client.get(old_ticket).status_code == 404
        with page.expect_download() as download:
            button.click()
        assert download.value.path().read_bytes() == first
        assert old_ticket != button.get_attribute("href")
        expect(draft).to_have_value("先核对下载，不清空我的草稿")
        assert page.url == original + original_link["url"]
        if output:
            page.screenshot(path=output / f"{name}-download.png")
        print(name, "PASS restart, expired ticket, password, draft and original bytes")

        file_id, second = upload(client, "#d44c30")
        client.post(f"/api/assets/{aid}/versions", json={"file_id":file_id, "label":"调整颜色"}).raise_for_status()
        button.click()
        expect(page.locator("#toast")).to_contain_text("交付版本已变更")
        expect(draft).to_have_value("先核对下载，不清空我的草稿")
        assert len(received) == 1
        page.goto(base + locked["url"])
        with page.expect_download() as download:
            button.click()
        assert download.value.path().read_bytes() == first
        client.put(f"/api/shares/{locked['id']}/enabled?enabled=false").raise_for_status()
        button.click()
        expect(page.locator("#publicAssets")).to_contain_text("已关闭")
        assert len(received) == 2
        print(name, "PASS changed current version refused, pinned original and disabled link")

        path = f"/api/public/shares/{stamped['token']}"
        deadline = time.monotonic() + 30
        while not client.post(path, json={}).json()["assets"][0]["versions"][0]["download_url"]:
            assert time.monotonic() < deadline
            time.sleep(.3)
        page.goto(base + stamped["url"])
        expect(button).to_contain_text("带水印")
        with page.expect_download() as download:
            button.click()
        watermarked = download.value.path().read_bytes()
        assert watermarked not in (first, second)
        with Image.open(io.BytesIO(watermarked)) as im:
            assert im.size == (640,360) and im.convert("L").getextrema()[0] < im.convert("L").getextrema()[1]
        settings = f"/api/shares/{stamped['id']}/settings"
        rev = client.get(settings).json()["revision"]
        client.patch(settings, json={"revision":rev, "watermark_text":"REVISED"}).raise_for_status()
        button.click()
        expect(page.locator("#toast")).to_contain_text("水印设置已变更")
        assert len(received) == 3 and not errors, errors
        print(name, "PASS watermarked pixels, changed watermark refused, zero page errors")

        # A customer's hostname can differ from the origin used by the manager.
        # Exercise this locally so data never leaves the machine.
        origin = base.replace("127.0.0.1", "localhost")
        fid, third = upload(client, "#289c84")
        other = post(f"/api/projects/{pid}/assets", file_id=fid, title="配套色卡")
        whole = post(f"/api/projects/{pid}/shares", name="整组", can_download=True,
                     can_view_versions=True, share_origin=origin)
        assert origin != base and whole["public_url"] == origin + whole["url"]
        page.goto(whole["public_url"])
        expect(button).to_have_count(2)
        item = page.locator(f'[data-public-asset="{aid}"]')
        peer = page.locator(f'[data-public-asset="{other["id"]}"]')

        def download_original(card, expected):
            link = card.locator(".public-download a")
            expect(link).to_have_text("下载原文件")
            with page.expect_download() as sent:
                link.click()
            assert sent.value.url.startswith(origin + "/api/")
            assert sent.value.path().read_bytes() == expected
            assert page.url == whole["public_url"]

        download_original(item, second)
        item.locator(f'[data-public-version="{asset["cover_version_id"]}"]').click()
        download_original(item, first)
        download_original(peer, third)
        print(name, "PASS custom origin, whole project, current and selected history, other asset exact bytes")
        endpoint = origin + "/api/public/shares/" + whole["token"]
        resume = hold_download(page, endpoint, item.locator(".public-download a"))
        item.locator('[data-public-version][aria-pressed="false"]').click()
        item.locator(f'[data-public-version="{asset["cover_version_id"]}"]').click()
        resume()
        expect(item.locator(".public-download a")).to_have_text("下载原文件")
        if output:
            page.screenshot(path=output / f"{name}-whole.png")
        stale = peer.locator(".public-download a").get_attribute("href")
        settings = f"/api/shares/{whole['id']}/settings"
        rev = client.get(settings).json()["revision"]
        rights = dict(can_comment=True, can_download=False, visible_fields=[], editable_fields=[])
        client.patch(settings, json={"revision":rev, "permissions":rights}).raise_for_status()
        assert client.get(stale).status_code == 403
        peer.locator(".public-download a").click()
        expect(page.locator("#publicAssets")).to_contain_text("访客权限已变更")
        page.locator("[data-refresh-rights]").click()
        expect(item).to_be_visible()
        expect(button).to_have_count(0)
        assert len(received) == 6 and not errors, errors
        print(name, "PASS version round trip cancels pending download, revoked permission and stale ticket blocked")

        # A real ProRes proxy finishes while the original download check is pending.
        movie = work / "review.mov"
        subprocess.run([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi",
            "-i", "testsrc2=size=320x180:rate=25:duration=2",
            "-c:v", "prores_ks", "-threads", "1", "-pix_fmt", "yuv422p10le", str(movie),
        ], check=True)
        uploaded = client.post("/api/uploads", headers={"X-Filename":movie.name}, content=movie.read_bytes())
        uploaded.raise_for_status()
        video = post(f"/api/projects/{pid}/assets", file_id=uploaded.json()["file"]["id"], title="广告短片")
        recording = post(f"/api/projects/{pid}/shares", name="成片", asset_id=video["id"], can_download=True)
        page.goto(base + recording["url"])
        expect(page.locator("[data-auto-preview]")).to_be_visible()
        ticket = button.get_attribute("href")
        resume = hold_download(page, base + "/api/public/shares/" + recording["token"], button)
        expect(page.locator(".public-asset-stage video")).to_be_visible(timeout=30000)
        assert ticket != button.get_attribute("href")
        expect(button).to_have_attribute("aria-busy", "true")
        button.click()  # A second click must not start another download.
        if output:
            page.screenshot(path=output / f"{name}-pending.png")
        with page.expect_download() as saved:
            resume()
        assert saved.value.path().read_bytes() == movie.read_bytes()
        expect(button).to_have_text("下载原文件")
        assert len(received) == 7 and not errors, errors
        print(name, "PASS real ProRes preview auto-refresh during authorization, exactly one original MOV download")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        for engine in ["chromium"] + (["firefox"] if args.firefox else []):
            browser = pw.firefox.launch() if engine == "firefox" else pw.chromium.launch(executable_path=args.chromium)
            try:
                with tempfile.TemporaryDirectory() as work:
                    exercise(Path(work), browser, engine, args.output)
            finally:
                browser.close()
