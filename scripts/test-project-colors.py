"""Verify preparation, filtering and a live customer share on a private loopback service."""
import argparse
import io
import runpy
import secrets
import subprocess
import tempfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect, sync_playwright


def verify(work, client, base, chromium):
    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "color-editor", "display_name": "Color QA", "password": secrets.token_urlsafe(30),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = api("POST", "/api/projects", json={"name": "Color QA"})["id"]
    assets = f"/api/projects/{project}/assets"

    def asset(name, body):
        source = api("POST", "/api/uploads", headers={"X-Filename": name}, content=body)["file"]
        return api("POST", assets, json={"title": name, "file_id": source["id"]})

    for name, fill in (("red.png", "red"), ("clear.png", (0, 0, 0, 0))):
        output = io.BytesIO()
        Image.new("RGBA", (96, 64), fill).save(output, format="PNG")
        asset(name, output.getvalue())
    video = work / "green.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=lime:s=80x48:r=25:d=0.48", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
                   check=True)
    green = asset(video.name, video.read_bytes())
    file_id = green["versions"][0]["file_id"]
    thumbnail = client.get(f"/api/files/{file_id}/thumbnail")
    thumbnail.raise_for_status()
    with Image.open(io.BytesIO(thumbnail.content)) as im:
        r, g, b = im.convert("RGB").getpixel((0, 0))
        assert g > 220 and max(r, b) < 30
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium)
        page = browser.new_page(viewport={"width": 1365, "height": 950})
        page.goto(base + "/assets/styles.css")
        page.evaluate("""token => {localStorage.setItem('nasAiToken',token);
            localStorage.setItem('nasAiOnboardingDismissed','1');}""", token)
        page.goto(base + f"/#project?project={project}")
        cards = page.locator("#projectAssets .asset-card h3")
        expect(cards).to_have_count(3)
        page.locator("#toggleProjectAssetFilters").click()
        page.locator("#projectColorFilters summary").click()
        expect(page.locator("#projectColorStatus")).to_contain_text("待提取 3 份")
        page.locator("#prepareProjectColors").click()
        expect(page.locator("#projectColorStatus")).to_contain_text("无可见颜色 1 份", timeout=30000)
        for name, expected in (("black", []), ("red", ["red.png"]), ("green", ["green.mp4"])):
            page.locator("[name=color_family]").select_option(name)
            page.locator("#projectAssetFilters button[type=submit]").click()
            expect(cards).to_have_text(expected)
        page.locator("#saveProjectSmartFolder").click()
        page.locator("#dialogInput").fill("Green cuts")
        page.locator("#dialogConfirm").click()
        expect(page.locator("#assetBoardTitle")).to_have_text("Green cuts")
        folder, = api("GET", f"/api/projects/{project}")["smart_folders"]
        assert folder["filters"] == {"color_family": "green"}
        share = api("POST", f"/api/projects/{project}/shares", json={"name": "Green cuts", "smart_folder_id": folder["id"]})
        guest = browser.new_page()
        guest.goto(base + "/share/" + share["token"])
        expect(guest.locator("#publicAssets")).to_contain_text("green.mp4")
        expect(guest.locator("#publicAssets")).not_to_contain_text("red.png")
        browser.close()
    print("Project colour extraction, short video thumbnail, filtering and guest smart folder verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, base, _):
        verify(Path(tmp), client, base, args.chromium)
