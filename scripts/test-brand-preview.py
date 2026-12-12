"""Check brand editing, previews and share snapshots against a private loopback app."""
import argparse
import base64
import io
import json
import runpy
import secrets
import tempfile
from pathlib import Path

import httpx
from PIL import Image, ImageDraw
from playwright.sync_api import expect, sync_playwright


def sample(fmt, color, length=0):
    out = io.BytesIO()
    logo = Image.new("RGB", (90, 90), color)
    draw = ImageDraw.Draw(logo)
    draw.polygon([(17, 62), (44, 16), (57, 37), (42, 62)], fill="white")
    draw.polygon([(47, 62), (60, 43), (73, 62)], fill="white")
    if fmt == "JPEG":
        logo = Image.new("RGB", (900, 450), color)
        draw = ImageDraw.Draw(logo)
        draw.ellipse((610, 52, 740, 182), fill="#f4cb9e")
        draw.polygon([(0, 246), (235, 78), (410, 208), (568, 129), (900, 298),
                      (900, 450), (0, 450)], fill="#426787")
        draw.polygon([(0, 270), (150, 215), (418, 339), (792, 165), (900, 223),
                      (900, 450), (0, 450)], fill="#15495a")
    options = {}
    if fmt == "GIF":
        options = dict(save_all=True, append_images=[Image.new("RGB", logo.size, "red")], duration=80, loop=0)
    logo.save(out, fmt, **options)
    return {"name": "studio." + fmt.lower(), "mimeType": "image/" + fmt.lower(),
            "buffer": out.getvalue().ljust(length, b"\0")}


def verify(client, base, chrome, output):
    def post(path, **kw):
        response = client.post(path, **kw)
        response.raise_for_status()
        return response.json()

    token = post("/api/auth/bootstrap", json={
        "username": "owner", "display_name": "Owner", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    member = {"username": "member", "display_name": "Member", "password": secrets.token_urlsafe(24)}
    post("/api/users", json=member)
    url = "/api/branding/workspace"
    preview = "/api/branding/preview"
    with httpx.Client(base_url=base, trust_env=False) as visitor:
        for path, method in [(preview, visitor.post), (url, visitor.put)]:
            assert method(path, json={}).status_code == 401
        auth = visitor.post("/api/auth/login", json=member).json()
        visitor.headers["Authorization"] = "Bearer " + auth["token"]
        assert visitor.post(preview, json={}).status_code == 403
        assert visitor.put(url, json={}).status_code == 403

    original = client.get(url).json()
    project = post("/api/projects", json={"name": "工作室"})["id"]
    route = f"/api/projects/{project}/shares"
    image = sample("PNG", "#6b44c5")
    file = post("/api/uploads", headers={"X-Filename": image["name"]}, content=image["buffer"])["file"]
    post(f"/api/projects/{project}/assets", json={"file_id": file["id"], "title": "Proof"})
    old = post(route, json={"name": "旧链接"})
    gif = sample("GIF", "#0d8578", 1024 * 1024)
    jpeg = sample("JPEG", "#202d58", 512 * 1024)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width": 1240, "height": 920})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.set_default_timeout(9000)
        page.goto(base + "/assets/styles.css")
        page.evaluate("""token => {
            localStorage.setItem('nasAiToken', token);
            localStorage.setItem('nasAiOnboardingDismissed', '1');
        }""", token)
        page.goto(base + "/#operations")
        open_brand = page.locator("#openWorkspaceBranding")
        form = page.locator("#workspaceBrandingForm")
        draft = form.locator("#workspaceBrandingPreview")
        save = form.locator("button.primary")
        status = form.locator("#brandPreviewStatus")
        logos = draft.locator("[data-brand-preview=logo]")
        name = form.locator("[name=name]")
        logo = form.locator("[name=logo]")
        poster = form.locator("[name=poster]")
        remove = form.locator("[name=remove_logo]")

        def screenshot(node, name):
            if output:
                node.screenshot(path=output / (name + ".png"))

        def upload(field, data):
            expect(field).to_be_visible()
            with page.expect_response(lambda response: response.url.endswith(preview)) as response:
                field.set_input_files(data)
            assert response.value.ok
            expect(save).to_be_enabled()

        open_brand.click()
        expect(draft.locator("[data-brand-default]")).to_be_visible()
        logo.set_input_files(sample("PNG", "blue", 1024 * 1024 + 1))
        expect(status).to_contain_text("1 MB")
        expect(save).to_be_disabled()
        upload(logo, gif)
        poster.set_input_files(sample("PNG", "red", 512 * 1024 + 1))
        expect(status).to_contain_text("512 KB")
        expect(save).to_be_disabled()
        upload(poster, jpeg)
        name.fill("远山影像工作室")
        form.locator("[name=color]").fill("#0d8578")
        expect(draft.locator("[data-brand-name]")).to_have_text(["远山影像工作室"] * 3)
        expected = logos.first.get_attribute("src")
        for item in logos.all():
            expect(item).to_be_visible()
            expect(item).to_have_attribute("src", expected)
        with Image.open(io.BytesIO(base64.b64decode(expected.split(",")[1]))) as result:
            assert result.format == "PNG" and result.n_frames == 1
            assert result.getpixel((2, 2)) == (13, 133, 120, 255)
        assert client.get(url).json() == original
        screenshot(page.locator("#workspaceBrandingModal .modal-card"), "desktop")
        page.set_viewport_size({"width": 390, "height": 844})
        assert form.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        screenshot(draft, "mobile")
        page.set_viewport_size({"width": 1240, "height": 920})
        save.click()
        expect(form).not_to_be_visible()
        expect(page.locator("#workspaceBrandLogo")).to_have_attribute("src", expected)
        brand = client.get(url).json()
        assert brand["logo"] == expected and brand["color"] == "#0d8578"
        assert brand["poster"].startswith("data:image/jpeg;base64,")
        login = browser.new_page()
        login.goto(base)
        expect(login.locator("#loginBrandLogo")).to_have_attribute("src", expected)
        expect(login.locator("#loginBrandPoster")).to_be_visible()
        screenshot(login.locator("#loginBrand"), "login")
        inherited = post(route, json={"name": "品牌链接"})
        guest = browser.new_page()
        guest.goto(base + inherited["url"])
        expect(guest.locator("#publicBrandLogo")).to_have_attribute("src", expected)
        expect(guest.locator("#publicBrand")).to_have_text(brand["name"])
        screenshot(guest.locator(".public-share-head"), "customer")
        open_brand.click()
        upload(logo, image)
        assert logos.first.get_attribute("src") != expected
        remove.check()
        expect(logos.first).to_be_hidden()
        remove.uncheck()
        expect(logos.first).to_have_attribute("src", expected)
        name.fill("不保存")
        page.keyboard.press("Escape")
        expect(form).to_be_hidden()
        assert client.get(url).json() == brand
        open_brand.click()
        expect(name).to_have_value(brand["name"])
        upload(logo, image)
        save.click()
        expect(form).to_be_hidden()
        assert client.get(url).json()["logo"] != expected
        open_brand.click()
        remove.check()
        form.locator("[name=remove_poster]").check()
        save.click()
        expect(form).to_be_hidden()
        expect(page.locator("#workspaceBrandLogo")).to_be_hidden()
        assert client.get(url).json()["poster"] == ""
        guest.reload()
        expect(guest.locator("#publicBrandLogo")).to_have_attribute("src", expected)
        guest.goto(base + old["url"])
        expect(guest.locator("#publicBrand")).to_have_text(original["name"])
        expect(guest.locator("#publicBrandLogo")).to_be_hidden()
        page.goto(base + f"/#project?project={project}")
        page.locator("#projectShareButton").click()
        share = page.locator("#shareForm")
        share.locator("[name=name]").fill("独立客户标识")
        share.locator("[name=brand_logo]").set_input_files(gif)
        share.locator("button.primary").click()
        link = page.locator("#shareCreated input")
        expect(link).to_be_visible()
        guest.goto(link.input_value())
        expect(guest.locator("#publicBrandLogo")).to_have_attribute("src", expected)
        assert not errors, errors
        report = {"browser": browser.version, "preview_contexts": 3, "mobile_width": 390,
                  "gif_bytes": len(gif["buffer"]), "poster_bytes": len(jpeg["buffer"]),
                  "static_png_first_frame": True, "over_limits_rejected": True,
                  "save_replace_remove_cancel": True, "prior_links_preserved": 2,
                  "single_link_override": True, "anonymous_status": 401, "member_status": 403}
        if output:
            (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(exist_ok=True, parents=True)
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, url, _):
        verify(client, url, args.chromium, args.output)
    print("Brand previews, animated logo, permissions and preserved customer links verified")
