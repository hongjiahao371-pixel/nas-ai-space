"""Select an older LUT from the review dialog, apply it and verify its rendered color."""
import argparse
from io import BytesIO
import os
from pathlib import Path
import runpy
import secrets
import tempfile
import time

from PIL import Image
from playwright.sync_api import expect, sync_playwright


def verify(client, base, library, chrome):
    def request(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = request("POST", "/api/auth/bootstrap", json={
        "username": "colorist", "display_name": "Colorist", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    folder = library / "color"
    folder.mkdir()
    lut = folder / "negative.cube"
    grid = [f"{1-r} {1-g} {1-b}" for b in range(2) for g in range(2) for r in range(2)]
    lut.write_text("LUT_3D_SIZE 2\n" + "\n".join(grid) + "\n")
    os.utime(lut, (1_600_000_000, 1_600_000_000))
    Image.new("RGB", (80, 60), (23, 80, 190)).save(folder / "base.png")
    for i in range(202):
        (folder / f"new-{i:03}.txt").write_text("newer")
    entry = request("POST", "/api/libraries", json={"path": str(folder), "name": "Look media"})
    request("POST", f"/api/libraries/{entry['id']}/discover")
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        rows = request("GET", "/api/files", params={"library_id": entry["id"], "kind": "image"})["items"]
        if rows and request("GET", "/api/look-files")["total"] == 1:
            break
        time.sleep(.1)
    else:
        raise RuntimeError("LUT or source image missing after library discovery")
    project = request("POST", "/api/projects", json={"name": "Color review"})["id"]
    asset = request("POST", f"/api/projects/{project}/assets", json={"file_id": rows[0]["id"], "title": "Base"})
    version = asset["cover_version_id"]

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        page.goto(base + "/assets/styles.css")
        page.evaluate("""t => {
            localStorage.setItem('nasAiToken', t);
            localStorage.setItem('nasAiOnboardingDismissed', '1');
        }""", token)
        page.goto(base + f"/#project?project={project}")
        page.locator("#addProjectAsset").click()
        page.locator("#assetPickerNext").click()
        expect(page.locator("#assetPickerStatus")).to_contain_text("51–100")
        page.locator("#addAssetModal [data-close]").first.click()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        pending = []
        page.route(f"**/api/assets/{asset['id']}", lambda route: pending.append(route), times=1)
        page.goto(base + f"/#project?project={project}&asset={asset['id']}")
        expect(page.locator("#assetReviewModal")).to_be_visible()
        expect(page.locator("#closeAssetReview")).to_be_visible()
        expect(page.locator("#openVersionModal")).to_be_hidden()
        deadline = time.monotonic() + 5
        while not pending and time.monotonic() < deadline:
            page.wait_for_timeout(20)
        assert pending, "Review details did not load"
        pending[0].continue_()
        page.locator("#openVersionModal").click()
        page.locator("#versionPickerNext").click()
        expect(page.locator("#versionPickerStatus")).to_contain_text("51–100")
        page.locator("[data-version-file]").first.click()
        page.locator("#versionLibraryPicker summary").click()
        query = page.locator("#versionForm [name=file_query]")
        query.fill("negative.cube")
        query.press("Enter")
        expect(page.locator("#versionPickerStatus")).to_contain_text("共 1 项")
        assert not errors, errors
        assert len(request("GET", f"/api/assets/{asset['id']}")["versions"]) == 1
        page.locator("#versionModal [data-close]").first.click()
        page.locator("#applyLook").click()
        page.locator("#lookForm [name=file_query]").fill("negative")
        page.locator("#searchLookFiles").click()
        page.locator("#lookPickerResults [data-look-file]").click()
        expect(page.locator("#lookFileSelection")).to_contain_text("negative.cube")
        page.locator("#lookForm").get_by_role("button", name="生成预览").click()
        expect(page.locator("#lookModal")).not_to_be_visible()
        toggle = page.locator("#toggleLookPreview")
        expect(toggle).to_be_visible(timeout=45000)
        expect(toggle).to_contain_text("negative.cube")
        expect(page.locator("#applyLook")).to_be_enabled()
        toggle.click()
        expect(toggle).to_have_text("查看原片")
        page.wait_for_function("""() => {
            const img = document.querySelector('#reviewCanvas img');
            if (!img?.naturalWidth) return false;
            const canvas = document.createElement('canvas');
            const ctx = canvas.getContext('2d');
            ctx.drawImage(img, 0, 0);
            const [r,g,b] = ctx.getImageData(40,30,1,1).data;
            return r > 220 && g > 160 && b < 80;
        }""")
        browser.close()
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        current = request("GET", f"/api/assets/{asset['id']}")["versions"][0]
        if current["look_status"] == "ready":
            break
        if current["look_status"] == "error":
            raise AssertionError(current["look_error"])
        time.sleep(.2)
    else:
        raise RuntimeError("Color preview did not finish")
    ticket = request("POST", f"/api/asset-versions/{version}/ticket?variant=look")
    response = client.get(ticket["url"])
    response.raise_for_status()
    actual = Image.open(BytesIO(response.content)).convert("RGB").getpixel((40, 30))
    assert max(abs(a-b) for a, b in zip(actual, (232, 175, 65))) <= 5, actual


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, url, library):
        verify(client, url, library, args.chromium)
    print("LUT picker above asset review, complete library search and graded image verified")
