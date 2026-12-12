"""Check project filters and keyboard / pointer ordering in an isolated Chromium session."""
import argparse
import runpy
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def touch_move(page, session, source, target, finish):
    source.evaluate("node => node.scrollIntoView({block:'center'})")
    def center(element):
        rect = element.bounding_box()
        return {"x": rect["x"] + rect["width"] / 2, "y": rect["y"] + rect["height"] / 2}
    for action, points in (("touchStart", [center(source)]), ("touchMove", [center(target)]), (finish, [])):
        session.send("Input.dispatchTouchEvent", {"type": action, "touchPoints": points})


def verify(client, base, chrome):
    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    credentials = {"username": "filter-owner", "display_name": "Project editor", "password": secrets.token_urlsafe(32)}
    token = api("POST", "/api/auth/bootstrap", json=credentials)["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    pid = api("POST", "/api/projects", json={"name": "Filter QA"})["id"]
    for filename in ("release.TXT", "private.txt", "other.md"):
        source = api("POST", "/api/uploads", headers={"X-Filename": filename}, content=filename.encode())["file"]
        item = api("POST", f"/api/projects/{pid}/assets", json={"file_id": source["id"], "title": filename})
        api("POST", f"/api/assets/{item['id']}/comments", json={
            "body": "Approved 50%_proof", "version_id": item["cover_version_id"],
            "visibility": "team" if filename == "private.txt" else "external",
        })
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        ctx = browser.new_context(viewport={"width": 1365, "height": 950})
        page = ctx.new_page()
        page.goto(base + "/assets/styles.css")
        page.evaluate("""token => {localStorage.setItem('nasAiToken', token);
                         localStorage.setItem('nasAiOnboardingDismissed', '1');}""", token)
        page.goto(base + f"/#project?project={pid}")
        cards = page.locator("#projectAssets .asset-card")
        expect(cards).to_have_count(3)
        page.locator("#toggleProjectAssetFilters").click()
        page.locator("#projectFileFilters summary").click()
        extension = page.locator("[name=file_extensions]")
        extension.fill(".TXT")
        page.locator("[name=comment_contains]").fill("50%_proof")
        page.locator("#projectAssetFilters button[type=submit]").click()
        expect(cards).to_have_count(2)

        page.locator("#projectFilterPreferences summary").click()
        choices = page.locator("#projectFilterChoices")
        ext = choices.locator("[data-field=file_extensions]")
        ext.get_by_role("checkbox").check()
        ext.locator('[data-shift="-1"]').press("Enter")
        quick = page.locator("#projectQuickFilters [name]")
        expect(quick.nth(4)).to_have_attribute("name", "file_extensions")
        ext.locator("[data-filter-grip]").drag_to(choices.locator("[data-field=tags]"))
        expect(quick.first).to_have_attribute("name", "file_extensions")
        expect(extension).to_have_value(".TXT")

        page.set_viewport_size({"width": 390, "height": 740})
        touch = ctx.new_cdp_session(page)
        touch.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
        grip = ext.locator("[data-filter-grip]")
        tags = choices.locator("[data-field=tags]")
        touch_move(page, touch, grip, tags, "touchCancel")
        expect(quick.first).to_have_attribute("name", "file_extensions")
        touch_move(page, touch, grip, tags, "touchEnd")
        expect(quick.nth(1)).to_have_attribute("name", "file_extensions")
        touch_move(page, touch, grip, tags, "touchEnd")
        expect(quick.first).to_have_attribute("name", "file_extensions")
        touch.send("Emulation.setTouchEmulationEnabled", {"enabled": False})
        touch.detach()
        page.set_viewport_size({"width": 1365, "height": 950})

        page.locator("#saveProjectSmartFolder").click()
        page.locator("#dialogInput").fill("Ready")
        page.locator("#dialogConfirm").click()
        expect(page.locator("#assetBoardTitle")).to_have_text("Ready")
        folder = api("GET", f"/api/projects/{pid}")["smart_folders"][0]
        assert folder["filters"] == {"file_extensions": "txt", "comment_contains": "50%_proof"}
        page.reload()
        expect(cards).to_have_count(3)
        page.locator("#toggleProjectAssetFilters").click()
        expect(quick.first).to_have_attribute("name", "file_extensions")
        page.locator(f'[data-project-smart="{folder["id"]}"]').click()
        expect(cards).to_have_count(2)
        page.locator("#projectFilterPreferences summary").click()
        page.locator("#resetProjectFilterLayout").click()
        expect(quick.first).to_have_attribute("name", "tags")
        expect(extension).to_have_value("txt")

        share = api("POST", f"/api/projects/{pid}/shares", json={"name": "Delivery", "smart_folder_id": folder["id"]})
        guest = browser.new_context().new_page()
        guest.goto(base + "/share/" + share["token"])
        expect(guest.locator(".public-asset-info h2")).to_have_text(["release.TXT"])
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as folder, private_app(Path(folder)) as (client, url, _):
        verify(client, url, args.chromium)
    print("Project filters, saved rules, keyboard, mouse, touch reorder and cancel, and customer results verified")
