"""Exercise project and folder organization with a private service, owner and viewer."""
import argparse
import runpy
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def verify(client, base, chromium, output):
    fixture = runpy.run_path(str(Path(__file__).with_name("test-card-workflow.py")))["fixture"]
    api, owner, viewer, pid, aid, _, original = fixture(client)
    project = f"/api/projects/{pid}"
    folders = project + "/folders"
    other = api("POST", "/api/projects", json={"name": "A-2", "description": "秋季拍摄"})["id"]
    api("POST", "/api/projects", json={"name": "A-10"})
    foreign = api("POST", f"/api/projects/{other}/folders", json={"name": "外部"})["id"]

    def folder(name, parent=None):
        return api("POST", folders, json={"name": name, "parent_id": parent})["id"]

    first, second = folder("客户甲"), folder("客户乙")
    child = folder("交付", first)
    folder("交付", second)
    leaf = folder("空目录", child)
    linked = folder("客户专用")
    api("POST", project + "/shares", json={"name": "客户专用", "folder_id": linked})
    update = {"expected_name": "客户甲", "expected_parent_id": None, "name": "改名", "parent_id": None}
    auth = {"Authorization": "Bearer " + viewer}
    assert client.put(project, json={"name": "编辑"}, headers=auth).status_code == 403
    assert client.patch(f"{folders}/{first}", json=update, headers=auth).status_code == 403
    assert client.delete(f"{folders}/{leaf}", headers=auth).status_code == 403
    for target in (original, child, linked, foreign):
        assert client.delete(f"{folders}/{target}").status_code == 409
    for dest in (first, child, leaf, foreign, linked):
        assert client.patch(f"{folders}/{first}", json=dict(update, parent_id=dest)).status_code == 409
    assert client.patch(f"{folders}/{first}", json=dict(update, name="客户乙")).status_code == 409
    stale = {"expected_name": "已过期", "expected_parent_id": child}
    assert client.request("DELETE", f"{folders}/{leaf}", json=stale).status_code == 409
    assert client.delete(f"{folders}/{first}").status_code == 409
    assert api("GET", f"/api/assets/{aid}")["folder_id"] == original
    print("API verified viewer restrictions, nonempty, foreign, duplicate, cycle and live share protection", flush=True)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium)
        errors = []

        def login(token, url):
            page = browser.new_page(viewport={"width": 1440, "height": 960})
            page.set_default_timeout(6500)
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(base + "/assets/styles.css")
            page.evaluate("""t => {localStorage.setItem('nasAiToken',t);
                localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
            page.goto(base + "/#" + url)
            return page

        page = login(owner, "projects")
        cards = page.locator("#projectGrid .project-card")
        expect(cards).to_have_count(3)
        page.locator("#projectListSort").select_option("name")
        expect(cards.locator("h3").filter(has_text="A-")).to_have_text(["A-2", "A-10"])
        for order in ("asset_count", "open_comment_count"):
            page.locator("#projectListSort").select_option(order)
            expect(cards.first.locator("h3")).to_have_text("摄影交付")
        if output:
            page.screenshot(path=output / "projects.png")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.locator("#projectListTools").evaluate("el=>el.scrollWidth<=el.clientWidth")
        if output:
            page.screenshot(path=output / "projects-mobile.png")
        page.set_viewport_size({"width": 1440, "height": 960})
        page.locator("#projectListQuery").fill("秋季")
        expect(cards.locator("h3")).to_have_text("A-2")
        page.locator("#projectListPending").check()
        expect(cards).to_have_count(0)
        page.locator("#projectListQuery").fill("素材负责人")
        expect(cards.locator("h3")).to_have_text("摄影交付")
        page.locator("#projectListReset").click()
        expect(cards).to_have_count(3)
        cards.first.press("Enter")
        expect(page.locator("#projectTitle")).to_have_text("摄影交付")
        page.locator("#editProjectInfo").click()
        info = page.locator("#projectInfoForm")
        info.locator("[name=name]").fill("春季摄影")
        info.locator("[name=description]").fill("宣传册")
        info.locator("[name=status]").select_option("archived")
        if output:
            page.screenshot(path=output / "project-info.png")
        info.locator(".primary").click()
        expect(page.locator("#projectTitle")).to_have_text("春季摄影")
        expect(page.locator("#projectEyebrow")).to_contain_text("已归档")
        page.locator("#backToProjects").click()
        page.locator("#projectListStatus").select_option("archived")
        expect(cards.locator("h3")).to_have_text("春季摄影")
        cards.first.click()
        expect(page.locator("#projectTitle")).to_have_text("春季摄影")
        page.locator("#editProjectInfo").click()
        info.locator("[name=status]").select_option("active")
        info.locator(".primary").click()
        expect(page.locator("#projectEyebrow")).to_contain_text("进行中")
        assert api("GET", project)["project"]["description"] == "宣传册"
        print("Chrome verified project search, sorts, combined filters, keyboard, edit, archive and restore", flush=True)

        tree = page.locator("#projectFolderTree")
        title = page.locator("#assetBoardTitle")
        current = tree.locator(f'[data-project-folder="{leaf}"]')
        page.locator("#foldProjectFolders").click()
        expect(current).to_have_count(0)
        page.locator("#projectFolderQuery").fill("交付")
        expect(tree.locator("[data-project-folder]")).to_have_count(3)
        current.click()
        expect(title).to_have_text("客户甲 / 交付 / 空目录")
        if output:
            page.screenshot(path=output / "folder-search.png")
        title.get_by_role("button", name="交付").click()
        expect(title).to_have_text("客户甲 / 交付")
        expect(page.locator("#projectFolderQuery")).to_have_value("")
        expect(current).to_be_visible()
        tree.locator(f'[data-folder-fold="{first}"]').click()
        expect(current).to_have_count(0)
        page.locator("#foldProjectFolders").click()
        expect(current).to_be_visible()
        edit = page.locator("#folderForm")
        tree.locator(f'[data-edit-folder="{first}"]').click()
        expect(page.locator("#deleteProjectFolder")).to_be_disabled()
        for fid in (first, child, leaf):
            expect(edit.locator(f'option[value="{fid}"]')).to_have_count(0)
        page.locator("#folderModal [data-close]").click()
        tree.locator(f'[data-edit-folder="{linked}"]').click()
        page.locator("#deleteProjectFolder").click()
        page.locator("#dialogConfirm").click()
        expect(page.locator("#projectFolderError")).to_contain_text("客户链接")
        if output:
            page.screenshot(path=output / "folder-guard.png")
        page.locator("#folderModal [data-close]").click()
        tree.locator(f'[data-edit-folder="{child}"]').click()
        edit.locator("[name=parent_id]").select_option(str(second))
        edit.locator(".primary").click()
        expect(page.locator("#projectFolderError")).to_contain_text("名称已存在")
        edit.locator("[name=name]").fill("已交付")
        edit.locator(".primary").click()
        expect(title).to_have_text("客户乙 / 已交付")
        expect(current).to_have_attribute("aria-label", "客户乙 / 已交付 / 空目录")
        page.set_viewport_size({"width": 390, "height": 844})
        current.click()
        expect(title).to_have_text("客户乙 / 已交付 / 空目录")
        tree.locator(f'[data-edit-folder="{leaf}"]').click()
        if output:
            page.screenshot(path=output / "folder-mobile.png")
        for selector in ("#folderModal .modal-card", "#projectFolderTree", ".folder-rail"):
            assert page.locator(selector).evaluate("el => el.scrollWidth<=el.clientWidth"), selector
        page.locator("#deleteProjectFolder").click()
        page.locator("#dialogCancel").click()
        expect(current).to_be_visible()
        page.locator("#deleteProjectFolder").click()
        page.locator("#dialogConfirm").click()
        expect(current).to_have_count(0)
        expect(title).to_have_text("客户乙 / 已交付")
        assert leaf not in [row["id"] for row in api("GET", project)["folders"]]
        print("Chrome verified tree search, folding, breadcrumbs, move, rename, mobile cancellation and deletion", flush=True)
        reader = login(viewer, f"project?project={pid}")
        expect(reader.locator("#projectTitle")).to_have_text("春季摄影")
        expect(reader.locator("#createProjectFolder")).to_be_hidden()
        expect(reader.locator("#editProjectInfo")).to_be_hidden()
        expect(reader.locator("[data-edit-folder]")).to_have_count(0)
        reader.locator("#projectFolderQuery").fill("已交付")
        expect(reader.locator("#projectFolderTree [data-project-folder]")).to_have_count(1)
        assert not errors, errors
        print(f"Chromium {browser.version} verified viewer UI, no page errors")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, url, _):
        verify(client, url, args.chromium, args.output)
