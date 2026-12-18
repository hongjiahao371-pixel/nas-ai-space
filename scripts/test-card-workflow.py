"""Check direct card editing against a real temporary project and a customer share."""
import argparse
import json
import re
import runpy
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def fixture(client):
    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    owner = api("POST", "/api/auth/bootstrap", json={
        "username": "card-owner", "password": secrets.token_urlsafe(24), "display_name": "素材负责人",
    })["token"]
    client.headers["Authorization"] = "Bearer " + owner
    client.cookies.clear()
    project = api("POST", "/api/projects", json={"name": "摄影交付"})["id"]
    info = api("GET", f"/api/projects/{project}")
    statuses = info["statuses"] + [{"key": "grading", "name": "调色待确认", "color": "#7741ba"}]
    api("PUT", f"/api/projects/{project}/statuses", json={"items": statuses})
    file_id = api("POST", "/api/uploads", content=b"shot list", headers={"X-Filename": "shot.txt"})["file"]["id"]
    folder = api("POST", f"/api/projects/{project}/folders", json={"name": "拍摄"})["id"]
    board = f"/api/projects/{project}/assets"
    target = api("POST", board, json={"file_id": file_id, "title": "海边日出", "folder_id": folder})["id"]
    other = api("POST", board, json={"file_id": file_id, "title": "日落"})["id"]
    api("PUT", f"/api/assets/{target}", json={"title":"海边日出", "folder_id":folder, "description":"保留说明",
                                              "rating":4, "status":"draft"})
    api("PATCH", board + "/batch", json={"asset_ids":[target], "add_tags":["外景"]})
    api("POST", f"/api/assets/{target}/comments", json={"body":"确认调色"})
    pwd = secrets.token_urlsafe(24)
    viewer = api("POST", "/api/users", json={"username":"card-viewer", "display_name":"只读成员",
                                            "role":"member", "password":pwd})
    api("PUT", f"/api/projects/{project}/members", json={"user_id":viewer["id"], "role":"viewer"})
    reader = api("POST", "/api/auth/login", json={"username":"card-viewer", "password":pwd})["token"]
    return api, owner, reader, project, target, other, folder


def verify_paged_review_drafts(api, base, browser, project):
    share = api("POST", f"/api/projects/{project}/shares", json={
        "name": "分页审阅", "sort": "name", "visible_fields": ["rating"], "editable_fields": ["rating"],
    })
    page = browser.new_page()
    # The real service honours a smaller page size so two assets exercise the boundary.
    def one_per_page(route):
        payload = route.request.post_data_json
        route.continue_(post_data=json.dumps({**payload, "limit": 1}))

    page.route(f"**/api/public/shares/{share['token']}", one_per_page)
    page.goto(base + share["url"])
    cards = page.locator(".public-asset")
    expect(cards).to_have_count(1)
    page.locator("#publicLoadMore").click()
    expect(cards).to_have_count(2)
    for i in range(2):
        cards.nth(i).locator("textarea[name=body]").fill(f"草稿 {i}")
    last = cards.last
    last.locator(".public-field-editor summary").click()
    last.locator("[data-public-edit] [name=rating]").select_option("2")
    last.locator("[data-public-edit] button").click()
    expect(last.locator(".public-visible-fields")).to_contain_text("2 / 5")
    expect(cards).to_have_count(2)
    for i in range(2):
        expect(cards.nth(i).locator("textarea[name=body]")).to_have_value(f"草稿 {i}")
    page.close()


def verify_file_drop(page, viewer, api, asset_id):
    card = f"#projectAssets [data-asset='{asset_id}']"
    before = api("GET", f"/api/assets/{asset_id}")["versions"]

    def drop(tab, path):
        target = tab.locator(card)
        target.scroll_into_view_if_needed()
        box = target.bounding_box()
        session = tab.context.new_cdp_session(tab)
        try:
            for phase in ("dragEnter", "dragOver", "drop"):
                session.send("Input.dispatchDragEvent", {
                    "type": phase, "x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2,
                    "data": {"items": [], "files": [str(path)], "dragOperationsMask": 1},
                })
        finally:
            session.detach()

    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "本机修订 #2.txt"
        source.write_text("second cut", encoding="utf-8")
        drop(viewer, source)
        expect(viewer.locator("#versionModal")).to_be_hidden()
        expect(viewer.locator(card)).to_be_visible()
        modal = page.locator("#versionModal")
        drop(page, source)
        expect(modal.get_by_role("heading")).to_contain_text("海边日出")
        assert modal.locator("[name=local_file]").evaluate("input => input.files[0].name") == source.name
        expect(modal.locator("#versionPickerResults")).to_be_hidden()
        modal.locator("[data-close]").click()
        assert len(api("GET", f"/api/assets/{asset_id}")["versions"]) == len(before)
        drop(page, source)
        modal.locator("[name=label]").fill("复核")
        received = []

        def lose_first_receipt(route):
            response = route.fetch()
            assert response.status == 201
            received.append(response.json()["id"])
            if len(received) == 1:
                route.abort("failed")
            else:
                route.fulfill(response=response)

        page.route(f"**/api/assets/{asset_id}/versions", lose_first_receipt)
        submit = modal.get_by_role("button", name="添加版本", exact=True)
        submit.click()
        expect(modal.locator("[name=file_id]")).not_to_have_value("")
        expect(submit).to_be_enabled()
        submit.click()
        expect(modal).to_be_hidden()
        versions = api("GET", f"/api/assets/{asset_id}")["versions"]
        assert len(versions) == len(before) + 1 and received == [versions[0]["id"]] * 2
        assert versions[0]["label"] == "复核" and versions[0]["file_name"] == source.name


def verify(client, base, chromium, output):
    api, owner, reader, project, target, other, folder = fixture(client)
    board = f"/api/projects/{project}/assets"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium)

        def open_board(token):
            page = browser.new_page(viewport={"width":1365, "height":950})
            page.goto(base + "/assets/styles.css")
            page.evaluate("t=>{localStorage.setItem('nasAiToken',t);localStorage.setItem('nasAiOnboardingDismissed','1')}", token)
            page.goto(base + f"/#project?project={project}")
            expect(page.locator("#projectAssets .asset-card")).to_have_count(2)
            return page

        page = open_board(owner)
        card = page.locator(f"#projectAssets [data-asset='{target}']")
        rating = card.get_by_role("combobox", name="海边日出 · 评分")
        status = card.get_by_role("combobox", name="海边日出 · 状态")
        expect(rating).to_have_value("4")
        expect(card).to_contain_text("1 条待处理")
        editing = open_board(owner)
        editing.locator(f"#projectAssets [data-asset='{target}'] h3").click()
        editing.locator("[data-review-tab=details]").click()
        editing.locator("#assetDetailForm [name=description]").fill("文案已核对")
        guest_fields = ["description", "status", "rating"]
        editable = api("POST", f"/api/projects/{project}/shares", json={
            "name":"客户可编辑", "asset_ids":[target], "visible_fields":guest_fields, "editable_fields":guest_fields,
        })
        guest_editor = browser.new_page()
        guest_editor.goto(base+"/share/"+editable["token"])
        guest_editor.locator(".public-field-editor summary").click()
        guest_form = guest_editor.locator("[data-public-edit]")
        guest_form.locator("textarea").fill("客户确认文案")
        card.locator("input[type=checkbox]").check()

        def change(control, value):
            with page.expect_response(lambda r: board + "?" in r.url) as refresh:
                with page.expect_response(lambda r: r.request.method == "PATCH" and r.url.endswith(board+"/batch")) as write:
                    control.select_option(value)
                assert write.value.ok, write.value.status
            assert refresh.value.ok
            expect(page.locator("#projectAssets")).to_have_attribute("aria-busy", "false")
            expect(page.locator("#assetReviewModal")).to_be_hidden()

        for score in (1, 2, 3, 4, 5, 0, 5):
            change(rating, str(score))
            assert api("GET", f"/api/assets/{target}")["rating"] == score
        change(status, "grading")
        with editing.expect_response(lambda r: r.url.endswith(f"/api/assets/{target}") and r.request.method == "PATCH") as metadata:
            editing.locator("#assetDetailForm button.primary").click()
        assert metadata.value.ok and metadata.value.request.post_data_json == {"description":"文案已核对"}
        expect(editing.locator("#assetDetailForm [name=status]")).to_have_value("grading")
        expect(editing.locator("#assetDetailForm [name=rating]")).to_have_value("5")
        editing.close()
        with guest_editor.expect_response(lambda r: r.request.method == "PATCH") as guest_write:
            guest_form.locator("button").click()
        assert guest_write.value.ok
        patch = guest_write.value.request.post_data_json
        assert set(patch) == {"description", "access_code", "reviewer_key", "reviewer_name"}
        assert patch["description"] == "客户确认文案" and not patch["reviewer_name"]
        assert len(bytes.fromhex(patch["reviewer_key"])) == 32
        # A description edit does not cast a vote or overwrite the team's rating.
        assert api("GET", f"/api/assets/{target}")["rating"] == 5
        assert api("GET", f"/api/shares/{editable['id']}/ratings")["total"] == 0
        expect(guest_editor.locator("#publicAssets")).to_contain_text("调色待确认")
        expect(guest_editor.locator("#publicAssets")).to_contain_text("评级：0 / 5")
        guest_editor.close()
        expect(card.locator("input[type=checkbox]")).to_be_checked()
        expect(page.locator("#workflowSummary .workflow-row").filter(has_text="调色待确认")).to_contain_text("1")
        expect(card).to_contain_text("1 条待处理")
        if output:
            card.screenshot(path=output/"grid.png")
        page.locator("[data-asset-layout=list]").click()
        expect(page.locator("#projectAssets")).to_have_class(re.compile(r"\blist\b"))
        change(status, "")
        expect(page.locator("#workflowSummary .workflow-row").filter(has_text="无状态")).to_contain_text("1")
        details = api("GET", f"/api/assets/{target}")
        assert (details["status"],details["rating"],details["description"],details["tags"],details["folder_id"]) == (
            "",5,"客户确认文案",["外景"],folder)
        page.reload()
        expect(status).to_have_value("")
        expect(rating).to_have_value("5")
        page.locator("#projectStatusFilter").select_option(label="无状态")
        page.locator("#projectAssetSearch button[type=submit]").click()
        expect(page.locator("#projectAssets .asset-card")).to_have_count(1)
        page.locator("#toggleProjectAssetFilters").click()
        page.locator("#saveProjectSmartFolder").click()
        page.locator("#dialogInput").fill("待定镜头")
        page.locator("#dialogConfirm").click()
        expect(page.locator("#assetBoardTitle")).to_have_text("待定镜头")
        saved, = api("GET", f"/api/projects/{project}")["smart_folders"]
        assert saved["filters"] == {"status_is_empty": True}
        dynamic = api("POST", f"/api/projects/{project}/shares",json={
            "name":"待定镜头", "smart_folder_id":saved["id"], "visible_fields":["rating"],
        })
        guest = browser.new_page()
        guest.goto(base+"/share/"+dynamic["token"])
        expect(guest.locator("#publicAssets")).to_contain_text("海边日出")
        expect(guest.locator("#publicAssets")).not_to_contain_text("日落")
        card.locator("input[type=checkbox]").check()
        change(status, "grading")
        expect(card).to_have_count(0)
        expect(page.locator("#projectBatchForm")).to_be_hidden()
        guest.reload()
        expect(guest.locator("#publicAssets")).not_to_contain_text("海边日出")
        assert api("POST", "/api/public/shares/"+dynamic["token"], json={})["assets"] == []
        guest.close()
        api("PATCH", board+"/batch", json={"asset_ids":[target], "status":""})
        assert api("GET", board, params={"status_is_empty":True})["total"] == 1
        view = open_board(reader)
        read_card = view.locator(f"#projectAssets [data-asset='{target}']")
        expect(read_card.get_by_role("combobox")).to_have_count(0)
        expect(read_card).to_contain_text("★ 5")
        expect(read_card).to_contain_text("无状态")
        expect(read_card).to_contain_text("1 条待处理")
        rejected = client.patch(board+"/batch",headers={"Authorization":"Bearer "+reader},json={"asset_ids":[target],"rating":1})
        assert rejected.status_code == 403
        for fields in (["status","rating"], []):
            share = api("POST", f"/api/projects/{project}/shares",json={"name":"客户", "asset_ids":[target], "visible_fields":fields})
            guest = browser.new_page()
            guest.goto(base+"/share/"+share["token"])
            items=guest.locator("#publicAssets")
            expect(items).to_contain_text("海边日出")
            if fields:
                expect(items).to_contain_text("评级：5 / 5")
                expect(items).to_contain_text("状态：无状态")
            else:
                expect(items).not_to_contain_text("评级：")
                expect(items).not_to_contain_text("状态：")
            guest.close()
        assert api("GET", f"/api/assets/{other}")["rating"] == 0
        verify_paged_review_drafts(api, base, browser, project)
        verify_file_drop(open_board(owner), open_board(reader), api, target)
        browser.close()
    print("Card workflow: 0–5 scores, custom/cleared status, comment count, selection, layout, viewer and customer verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, base, _):
        verify(client, base, args.chromium, args.output)
