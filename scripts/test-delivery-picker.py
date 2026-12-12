"""Verify single-asset delivery from a project larger than one server page."""
import argparse
import runpy
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def verify(client, base, chrome):
    def post(path, **kwargs):
        response = client.post(path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = post("/api/auth/bootstrap", json={
        "username": "editor", "display_name": "Editor", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    project = post("/api/projects", json={"name": "Delivery"})["id"]
    assets = f"/api/projects/{project}/assets"
    file = post("/api/uploads", headers={"X-Filename": "original.txt"}, content=b"original")["file"]
    target = post(assets, json={"file_id": file["id"], "title": "Earliest proof"})
    for i in range(202):
        post(assets, json={"file_id": file["id"], "title": f"Revision {i:03}"})

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width": 1200, "height": 820})
        page.goto(base + "/assets/styles.css")
        page.evaluate("""token => {
            localStorage.setItem('nasAiToken', token);
            localStorage.setItem('nasAiOnboardingDismissed', '1');
        }""", token)
        page.goto(base + f"/#project?project={project}")
        page.locator("#projectShareButton").click()
        form = page.locator("#shareForm")
        form.locator("[name=scope]").select_option("asset")
        status = form.locator("#shareAssetPageStatus")
        expect(status).to_contain_text("共 203 项")
        form.get_by_role("button", name="下一页").click()
        expect(status).to_contain_text("第 51–100 项")
        search = form.get_by_role("searchbox")
        search.fill("Earliest proof")
        expect(status).to_contain_text("共 1 项")
        select = form.locator("[name=asset_id]")
        select.select_option(str(target["id"]))
        search.fill("no matching file")
        expect(status).to_have_text("没有匹配素材")
        expect(select).to_have_value(str(target["id"]))
        form.locator("[name=name]").fill("Client delivery")
        form.locator("button.primary").click()
        link = page.locator("#shareCreated input")
        expect(link).to_be_visible()
        guest = browser.new_page()
        guest.goto(link.input_value())
        expect(guest.locator(".public-asset h2")).to_have_text(["Earliest proof"])
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, url, _):
        verify(client, url, args.chromium)
    print("Large-project delivery picker, search, retained selection and single-asset customer link verified")
