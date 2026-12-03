"""Exercise the tag picker through an isolated project, including keyboard input and guest views."""
import argparse
import runpy
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def seed(client):
    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "tag-editor", "password": secrets.token_urlsafe(25), "display_name": "Tag Editor",
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = api("POST", "/api/projects", json={"name": "Campaign"})["id"]
    other = api("POST", "/api/projects", json={"name": "Separate project"})["id"]
    source = api("POST", "/api/uploads", headers={"X-Filename": "brief.txt"}, content=b"tag QA")["file"]["id"]

    def asset(pid, title):
        return api("POST", f"/api/projects/{pid}/assets", json={"title": title, "file_id": source})["id"]

    target = asset(project, "Product shoot")
    reference = asset(project, "Reference")
    outside = asset(other, "Private reference")

    def assign(pid, asset_id, names):
        api("PATCH", f"/api/projects/{pid}/assets/batch", json={"asset_ids": [asset_id], "add_tags": names})

    assign(other, outside, ["Other project only"])
    assign(project, target, ["Original"])
    names = ["Animal Type", "AI Gallery", "Night"] + [f"Camera {i:02d}" for i in range(55)]
    for chunk in range(0, len(names), 12):
        assign(project, reference, names[chunk:chunk + 12])
    return api, token, project, target, other, outside


def verify(client, base, chrome, output):
    api, token, project, target, _, _ = seed(client)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width": 1365, "height": 950})

        def login(value):
            page.goto(base + "/assets/styles.css")
            page.evaluate("""t=>{localStorage.setItem('nasAiToken',t);
                localStorage.setItem('nasAiOnboardingDismissed','1')}""", value)
            page.goto(base + f"/#project?project={project}&asset={target}")
            expect(page.locator("#reviewAssetTitle")).to_have_text("Product shoot")
            page.locator("[data-review-tab=details]").click()

        login(token)
        applied = page.locator("#reviewAssignedTags")
        search = page.locator("#reviewTagSearch")
        options = page.locator("#reviewTagOptions")
        detail = page.locator("#assetDetailForm [name=description]")
        expect(applied).to_have_text("Original")
        detail.fill("Unsaved description")
        page.locator("#editReviewTags").click()
        expect(options.get_by_role("button")).to_have_count(40)
        page.locator("#moreReviewTags").click()
        expect(options.get_by_role("button")).to_have_count(59)
        expect(options.get_by_role("button", name="Other project only")).to_have_count(0)
        search.fill("a")
        checked = options.locator('[aria-pressed="true"]')
        animal = options.get_by_role("button", name="Animal Type", exact=True)
        gallery = options.get_by_role("button", name="AI Gallery", exact=True)
        expect(animal).to_be_visible()
        gallery.click()
        animal.click()
        expect(checked).to_have_count(2)
        expect(detail).to_have_value("Unsaved description")
        search.fill("Cinematic")
        create = options.get_by_role("button", name="创建并添加“Cinematic”")
        expect(create).to_be_visible()
        search.press("ArrowDown")
        expect(create).to_be_focused()
        create.press("Enter")
        expect(applied.get_by_role("button", name="移除标签 Cinematic")).to_be_visible()
        expect(options.get_by_role("button", name="Cinematic", exact=True)).to_have_attribute("aria-pressed", "true")
        if output:
            page.locator("#assetReviewTags").screenshot(path=output / "chromium-picker.png")
        search.press("Escape")
        expect(page.locator("#reviewTagPicker")).to_be_hidden()
        expect(page.locator("#assetReviewModal")).to_be_visible()
        expect(page.locator("#editReviewTags")).to_be_focused()
        applied.get_by_role("button", name="移除标签 Original").click()
        expect(applied.get_by_role("button", name="移除标签 Original")).to_have_count(0)
        with page.expect_response(lambda response: response.url.endswith(f"/api/assets/{target}") and response.request.method == "PATCH") as saving:
            page.locator("#assetDetailForm button.primary").click()
        assert saving.value.ok
        expect(page.locator("#editReviewTags")).to_be_visible()
        page.reload()
        expect(page.locator("#reviewAssetTitle")).to_have_text("Product shoot")
        page.locator("[data-review-tab=details]").click()
        expect(detail).to_have_value("Unsaved description")
        expect(applied.get_by_role("button")).to_have_count(3)
        page.locator("#editReviewTags").click()
        search.fill("ORIGINAL")
        expect(options.get_by_role("button", name="Original", exact=True)).to_have_attribute("aria-pressed","false")
        expect(options.locator("[data-create]")).to_have_count(0)

        viewer_password = secrets.token_urlsafe(24)
        viewer = api("POST", "/api/users", json={"username":"tag-viewer", "display_name":"Viewer",
                                                "role":"member", "password":viewer_password})
        api("PUT", f"/api/projects/{project}/members", json={"user_id":viewer["id"], "role":"viewer"})
        viewer_token = api("POST", "/api/auth/login", json={"username":"tag-viewer", "password":viewer_password})["token"]
        login(viewer_token)
        expect(applied.locator("span")).to_have_count(3)
        expect(page.locator("#editReviewTags")).to_be_hidden()
        expect(applied.get_by_role("button")).to_have_count(0)
        expected = {"AI Gallery", "Animal Type", "Cinematic"}
        for fields in (["tags"], []):
            share = api("POST", f"/api/projects/{project}/shares", json={
                "name":"Client review", "asset_ids":[target], "visible_fields":fields,
            })
            body = api("POST", "/api/public/shares/" + share["token"], json={})
            asset, = body["assets"]
            if fields:
                assert set(asset["tags"]) == expected
            else:
                assert "tags" not in asset
            guest = browser.new_page()
            guest.goto(base + "/share/" + share["token"])
            expect(guest.locator("#publicAssets")).to_contain_text("Product shoot")
            if fields:
                expect(guest.locator("#publicAssets")).to_contain_text("Cinematic")
            else:
                expect(guest.locator("#publicAssets")).not_to_contain_text("Cinematic")
            guest.close()
        browser.close()
    print("Project tag search, keyboard multi-select and creation, reuse, viewer and guest visibility verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    private = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private(Path(tmp)) as (client, base, _):
        verify(client, base, args.chromium, args.output)
