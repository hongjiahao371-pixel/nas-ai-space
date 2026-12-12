"""Check optional NAS binding, manual import and same-named client folders on a temporary server."""
import argparse
import runpy
import secrets
import tempfile
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def verify(client, base, library, chrome, output):
    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "producer", "display_name": "制片", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    library = library.resolve()
    temporary = library / "待迁移"
    source = library / "项目原片"
    temporary.mkdir()
    source.mkdir()
    for label in ("A", "B"):
        (source / f"{label}.txt").write_text(f"Approved for customer {label}")
    # Check that a directory on the second page can be selected.
    for i in range(100):
        (library / f"Folder-{i:03d}").mkdir()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width": 1440, "height": 960})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        form = page.locator("#projectForm")
        field = form.locator("[name=directory]")
        picker = page.locator("#projectNasFolders")
        title = page.locator("#assetBoardTitle")
        cards = page.locator("#projectAssets .asset-card")
        tree = page.locator("#projectFolderTree")

        def login(value):
            page.goto(base + "/assets/styles.css")
            page.evaluate("""t => {localStorage.setItem('nasAiToken',t);
                localStorage.setItem('nasAiOnboardingDismissed','1')}""", value)
            # Use the initial route so a fast click cannot race auth/bootstrap
            # when switching from the owner's project to a new member session.
            page.goto(base + "/#projects")
            expect(page.locator("#view-projects")).to_be_visible(timeout=15000)

        def start(name):
            page.locator("#createProject").click()
            form.locator("[name=name]").fill(name)
            expect(field).to_have_value("")

        def submit(status=201):
            with page.expect_response(lambda r: r.url == base + "/api/projects" and r.request.method == "POST") as event:
                form.locator("button.primary").click()
            response = event.value
            assert response.status == status, response.text()
            if status == 201:
                expect(page.locator("#projectTitle")).to_have_text(response.json()["name"])
                return response.json()["id"]

        def browse(name):
            page.locator("#browseCreateNas").click()
            picker.get_by_role("button", name="资料文件夹", exact=True).click()
            expect(picker.locator("button")).to_have_count(100)
            page.locator("#projectNasMore").click()
            picker.get_by_role("button", name=name, exact=True).click()
            expect(page.locator("#projectNasLocation")).to_have_text(name)

        login(token)
        start("品牌交付")
        expect(page.locator("#projectCreateNas")).to_be_visible()
        browse(temporary.name)
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#projectNasUp").click()
        expect(picker.locator("button")).to_have_count(100)
        page.locator("#projectNasPicker").scroll_into_view_if_needed()
        if output:
            page.screenshot(path=output / "chromium-mobile-picker.png")
        for selector in ("#projectModal .modal-card", "#projectNasPicker", "#projectNasFolders"):
            assert page.locator(selector).evaluate("el=>el.scrollWidth<=el.clientWidth"), selector
        page.locator("#projectNasRoot").click()
        expect(picker.locator("button")).to_have_count(1)
        expect(page.locator("#projectNasChoose")).to_be_disabled()
        page.locator("#projectNasCancel").click()
        expect(field).to_have_value("")
        page.set_viewport_size({"width": 1440, "height": 960})
        browse(temporary.name)
        page.locator("#projectNasChoose").click()
        expect(field).to_have_value(str(temporary))
        browse(source.name)
        page.locator("#projectNasCancel").click()
        expect(field).to_have_value(str(temporary))
        temporary.rename(library / "已迁移")
        submit(400)
        expect(page.locator("#projectCreateError")).to_be_visible()
        expect(form.locator("[name=name]")).to_have_value("品牌交付")
        assert api("GET", "/api/projects") == []
        if output:
            page.screenshot(path=output / "chromium-offline.png")
        page.locator("#clearCreateNas").click()
        expect(field).to_have_value("")
        expect(page.locator("#projectCreateError")).to_be_hidden()
        browse(source.name)
        page.locator("#projectNasChoose").click()
        expect(field).to_have_value(str(source))
        form.locator("[name=exclude_ai]").check()
        if output:
            page.screenshot(path=output / "chromium-ready.png")
        project = submit()
        root = f"/api/projects/{project}"
        created, = api("GET", "/api/projects")
        assert created["id"] == project and created["asset_count"] == 0
        nas = api("GET", root)["nas"]
        assert nas == {"directory": str(source), "exclude_ai": True, "all_members": False, "bound": True, "online": True}
        assert not any(row["type"] == "project_nas_sync" for row in api("GET", "/api/tasks"))
        page.locator("#projectNasButton").click()
        expect(page.locator("#projectNasForm [name=directory]")).to_have_value(str(source))
        page.locator("#browseProjectNas").click()
        expect(page.locator("#projectNasSlot #projectNasPicker")).to_be_visible()
        page.locator("#projectNasCancel").click()
        page.locator("#projectNasModal [data-close]").click()
        with page.expect_response(base + root + "/nas/sync") as event:
            page.locator("#projectNasSync").click()
        task_id = event.value.json()["task_id"]
        deadline = time.monotonic() + 25
        while True:
            task = next(row for row in api("GET", "/api/tasks") if row["id"] == task_id)
            if task["status"] == "completed":
                break
            assert task["status"] in ("pending", "running") and time.monotonic() < deadline, task
            time.sleep(.2)
        ids = {a["title"]: a["id"] for a in api("GET", root + "/assets")["items"]}
        assert set(ids) == {"A.txt", "B.txt"}

        # Parent IDs deliberately run opposite to the displayed alphabetical order.
        parents = {name: api("POST", root + "/folders", json={"name": name})["id"] for name in ("B客户", "A客户")}
        page.goto(base + f"/#project?project={project}")
        page.reload()
        expect(cards).to_have_count(2)
        children = {}
        for name, parent_id in parents.items():
            tree.get_by_role("button", name=name, exact=True).click()
            expect(title).to_have_text(name)
            page.locator("#createProjectFolder").click()
            expect(page.locator("#folderForm [name=parent_id]")).to_have_value(str(parent_id))
            page.locator("#folderForm [name=name]").fill("成片")
            with page.expect_response(base + root + "/folders") as event:
                page.locator("#folderForm button.primary").click()
            assert event.value.json()["parent_id"] == parent_id
            children[name] = event.value.json()["id"]
            expect(tree.get_by_role("button", name=name + " / 成片", exact=True)).to_be_visible()

        paths = ["A客户", "A客户 / 成片", "B客户", "B客户 / 成片"]
        assert tree.locator("[data-project-folder]").evaluate_all(
            "items=>items.map(item=>item.getAttribute('aria-label'))") == paths
        page.locator('[data-project-folder=""]').click()
        expect(cards).to_have_count(2)
        expect(page.locator("#projectBatchFolder option")).to_have_text(["保持原位置", "移动到项目根目录", *paths])
        for name in ("A客户", "B客户"):
            aid = ids[name[0] + ".txt"]
            page.locator(f'[data-project-asset-check="{aid}"]').check()
            page.locator("#projectBatchFolder").select_option(label=name + " / 成片")
            with page.expect_response(base + root + "/assets/batch") as event:
                page.locator("#projectBatchForm button.primary").click()
            assert event.value.ok and event.value.request.post_data_json["folder_id"] == children[name]
            expect(tree.locator(f'[data-project-folder="{children[name]}"] i')).to_have_text("1")

        for name in ("A客户", "B客户"):
            path = name + " / 成片"
            tree.get_by_role("button", name=path, exact=True).click()
            expect(title).to_have_text(path)
            expect(cards).to_have_count(1)
            expect(cards).to_have_attribute("data-asset", str(ids[name[0] + ".txt"]))
            if output and name == "A客户":
                page.screenshot(path=output / "chromium-branches.png")
            page.locator("#projectShareButton").click()
            share = page.locator("#shareForm")
            expect(share.locator("[name=scope]")).to_have_value("folder")
            choice = share.locator("[name=folder_id]")
            expect(choice.locator("option")).to_have_text(["请选择", *paths])
            expect(choice).to_have_value(str(children[name]))
            choice.select_option(label=path)
            share.locator("[name=name]").fill(name + "交付")
            if output and name == "B客户":
                page.screenshot(path=output / "chromium-share.png")
            with page.expect_response(base + root + "/shares") as event:
                share.locator("button.primary").click()
            assert event.value.ok and event.value.request.post_data_json["folder_id"] == children[name]
            link = page.locator("#shareCreated input")
            expect(link).to_be_visible()
            guest = browser.new_page()
            guest.on("pageerror", lambda error: errors.append(str(error)))
            guest.goto(link.input_value())
            expect(guest.locator(".public-asset h2")).to_have_text([name[0] + ".txt"])
            preview = guest.frame_locator(".public-text-preview").locator("body")
            expect(preview).to_have_text("Approved for customer " + name[0])
            if output:
                guest.screenshot(path=output / f"chromium-guest-{name[0]}.png")
            guest.close()
            page.locator("#shareModal [data-close]").click()

        page.locator("#backToProjects").click()
        start("仅项目")
        expect(form.locator("[name=exclude_ai]")).not_to_be_checked()
        virtual = submit()
        assert not api("GET", f"/api/projects/{virtual}")["nas"]["bound"]
        expect(page.locator("#projectNasSync")).to_be_hidden()

        password = secrets.token_urlsafe(24)
        api("POST", "/api/users", json={"username": "member", "display_name": "成员",
                                        "role": "member", "password": password})
        member = api("POST", "/api/auth/login", json={"username": "member", "password": password})["token"]
        login(member)
        start("成员项目")
        expect(page.locator("#projectCreateNas")).to_be_hidden()
        expect(page.locator("#browseCreateNas")).to_be_hidden()
        if output:
            page.screenshot(path=output / "chromium-member.png")
        member_project = submit()
        assert not api("GET", f"/api/projects/{member_project}")["nas"]["bound"]
        expect(page.locator("#projectNasButton")).to_be_hidden()
        assert not errors, errors
        print(f"Chromium {browser.version} verified optional NAS binding, picker paging, cancel, offline recovery, "
              "manual sync, virtual projects, member access, nested batch moves and two isolated customer links")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, url, lib):
        verify(client, url, lib, args.chromium, args.output)
