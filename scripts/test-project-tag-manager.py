"""Check project tag maintenance against an isolated server and a live customer link."""
import argparse
import runpy
import secrets
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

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
    project = api("POST", "/api/projects", json={"name": "影像企划"})["id"]
    root = f"/api/projects/{project}"
    source = api("POST", "/api/uploads", headers={"X-Filename": "brief.txt"}, content=b"tag QA")["file"]["id"]

    def asset(title, tags):
        aid = api("POST", root + "/assets", json={"title": title, "file_id": source})["id"]
        for start in range(0, len(tags), 12):
            api("PATCH", root + "/assets/batch", json={"asset_ids": [aid], "add_tags": tags[start:start + 12]})
        return aid

    extra = [f"镜头 {n:02d}" for n in range(1, 32)]
    cover = asset("客户封面", ["Straße", "闲置"])
    both = asset("摄影备选", ["彩色", "彩照"] + extra)
    single = asset("摄影花絮", ["彩色"])
    api("PATCH", root + "/assets/batch", json={"asset_ids": [cover], "remove_tags": ["闲置"]})
    folder = api("POST", root + "/smart-folders", json={"name": "客户精选", "filters": {"tags": ["Straße"]}})
    share = api("POST", root + "/shares", json={
        "name": "客户选片", "smart_folder_id": folder["id"], "visible_fields": ["tags"],
    })

    if output:
        output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width": 1365, "height": 950})
        guest = browser.new_page()
        cards = page.locator("#projectAssets .asset-card")
        entry = page.locator("#manageProjectTags")
        manager = page.locator("#projectTagManager")
        rows = manager.locator("[data-project-tag-row]")
        search = manager.locator("#projectTagSearch")
        status = manager.locator("#projectTagStatus")
        confirm = page.locator("#dialogConfirm")

        def login(value):
            page.goto(base + "/assets/styles.css")
            page.evaluate("""t=>{localStorage.setItem('nasAiToken',t);
                localStorage.setItem('nasAiOnboardingDismissed','1')}""", value)
            page.goto(base + f"/#project?project={project}")
            expect(cards).to_have_count(3)

        def check_link(tag):
            guest.goto(base + "/share/" + share["token"])
            expect(guest.locator(".public-asset h2")).to_have_text(["客户封面"])
            expect(guest.locator("#publicAssets")).to_contain_text(tag)
            saved, = api("GET", root)["smart_folders"]
            assert saved["id"] == folder["id"] and saved["filters"] == {"tags": [tag]}

        def find_tag(name):
            search.fill(name)
            row = manager.locator(f'[data-project-tag-row="{name}"]')
            expect(rows).to_have_count(1)
            expect(row).to_be_visible()
            return row

        def submit(expected_status=200):
            with page.expect_response(base + root + "/tags/manage") as saved:
                confirm.click()
            assert saved.value.status == expected_status, saved.value.text()

        def merge(target, expected_status):
            find_tag("彩色").locator("[data-tag-merge]").click()
            page.locator("#dialogInput").fill(target)
            confirm.click()
            expect(confirm).to_have_text("确认合并")
            expect(page.locator("#dialogBody")).to_contain_text(target)
            submit(expected_status)

        login(token)
        check_link("Straße")
        page.locator("#toggleProjectAssetFilters").click()
        selected = page.locator('#projectAssetFilters [name="tags"]')
        selected.fill("STRASSE")
        page.locator("#projectAssetFilters button[type=submit]").click()
        expect(cards).to_have_count(1)
        expect(cards).to_have_attribute("data-asset", str(cover))
        entry.click()
        expect(manager).to_be_visible()
        expect(rows).to_have_count(30)
        prev, forward = manager.locator("#projectTagPrev"), manager.locator("#projectTagNext")
        expect(prev).to_be_disabled()
        first = rows.locator("b").all_text_contents()
        if output:
            page.screenshot(path=output / "chromium-tags.png")
        forward.click()
        expect(rows).to_have_count(5)
        expect(forward).to_be_disabled()
        assert set(first + rows.locator("b").all_text_contents()) == set(extra + ["Straße", "闲置", "彩色", "彩照"])
        prev.click()
        expect(rows.locator("b")).to_have_text(first)
        find_tag("镜头 31")
        rule = find_tag("Straße")
        expect(rule.locator("[data-tag-merge]")).to_be_disabled()
        expect(rule.locator("[data-tag-delete]")).to_have_count(0)
        assert client.post(root + "/tags/manage", json={
            "action": "merge", "name": "Straße", "target": "彩照",
        }).status_code == 409

        rule.locator("[data-tag-rename]").click()
        page.locator("#dialogInput").fill("终审")
        # Check both the displayed input and the actual query on the automatic reload.
        with page.expect_response(lambda r: urlsplit(r.url).path == root + "/assets") as refreshed:
            submit()
        assert parse_qs(urlsplit(refreshed.value.url).query)["tag"] == ["终审"]
        assert [item["id"] for item in refreshed.value.json()["items"]] == [cover]
        expect(selected).to_have_value("终审")
        expect(cards).to_have_count(1)
        expect(cards).to_have_attribute("data-asset", str(cover))
        expect(rows).to_have_count(0)
        expect(find_tag("终审").locator("[data-tag-merge]")).to_be_disabled()
        check_link("终审")
        if output:
            guest.locator(".public-asset-info").screenshot(path=output / "chromium-customer.png")

        merge("终审", 409)
        expect(status).to_contain_text("客户可见范围")
        assert api("GET", f"/api/assets/{single}")["tags"] == ["彩色"]
        check_link("终审")
        if output:
            page.screenshot(path=output / "chromium-blocked.png")
        # Re-enter the same term. Obsolete rows must not accept a click while
        # the debounced refresh is pending, even on a slow machine.
        assert search.evaluate("""el => {
          el.dispatchEvent(new Event('input', {bubbles:true}));
          return !document.querySelector('[data-project-tag-row]');
        }""")
        merge("彩照", 200)
        expect(rows).to_have_count(0)
        expect(find_tag("彩照")).to_contain_text("2 个素材")
        assert sorted(api("GET", f"/api/assets/{both}")["tags"]) == sorted(extra + ["彩照"])
        assert api("GET", f"/api/assets/{single}")["tags"] == ["彩照"]

        search.fill("")
        manager.locator("#projectTagState").select_option("unused")
        expect(rows.locator("b")).to_have_text(["闲置"])
        page.set_viewport_size({"width": 390, "height": 844})
        assert manager.evaluate("el => el.scrollWidth <= el.clientWidth")
        if output:
            page.screenshot(path=output / "chromium-unused-mobile.png")
        rows.locator("[data-tag-delete]").click()
        submit()
        expect(rows).to_have_count(0)
        expect(status).to_have_text("没有符合条件的标签")
        assert api("GET", root + "/tags")["counts"] == {"total": 33, "unused": 0}
        page.set_viewport_size({"width": 1365, "height": 950})
        manager.locator("[data-close]").click()
        page.locator(f'[data-project-smart="{folder["id"]}"]').click()
        expect(page.locator("#assetBoardTitle")).to_have_text("客户精选")
        expect(cards).to_have_count(1)
        expect(cards).to_have_attribute("data-asset", str(cover))
        check_link("终审")

        password = secrets.token_urlsafe(24)
        viewer = api("POST", "/api/users", json={
            "username": "viewer", "display_name": "只读", "role": "member", "password": password,
        })
        api("PUT", root + "/members", json={"user_id": viewer["id"], "role": "viewer"})
        viewer_token = api("POST", "/api/auth/login", json={"username": "viewer", "password": password})["token"]
        login(viewer_token)
        expect(entry).to_be_hidden()
        headers = {"Authorization": "Bearer " + viewer_token}
        assert page.request.get(base + root + "/tags", headers=headers).status == 403
        denied = page.request.post(base + root + "/tags/manage", headers=headers, data={
            "action": "rename", "name": "终审", "target": "越权改名",
        })
        assert denied.status == 403
        check_link("终审")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, url, _):
        verify(client, url, args.chromium, args.output)
    print("Verified project tag pagination, search, filter and live share sync, "
          "merge guards, deduplication, deletion and viewer access")
