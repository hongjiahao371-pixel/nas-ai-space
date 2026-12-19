"""Verify one-off and recurring project imports on a disposable app and browser."""
import argparse
import runpy
import secrets
import tempfile
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def verify(client, base, root, chrome, output):
    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username":"producer", "display_name":"制片", "password":secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    source = root.resolve() / "客户资料"
    folder = source / "春季发布会"
    nested = folder / "文案"
    nested.mkdir(parents=True)
    (source / "待定").mkdir()
    (source / "其他项目.txt").write_text("other client")
    (folder / "策划.txt").write_text("outline")
    (nested / "脚本.txt").write_text("screenplay")
    library = api("POST", "/api/libraries", json={"path":str(source), "name":"客户素材"})
    lid = library["id"]

    def scan():
        tid = api("POST", f"/api/libraries/{lid}/discover")["task_id"]
        deadline = time.monotonic() + 20
        while True:
            task = next(row for row in api("GET", "/api/tasks") if row["id"] == tid)
            if task["status"] == "completed":
                return
            assert task["status"] in ("running", "pending") and time.monotonic() < deadline, task
            time.sleep(.2)

    scan()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width":1440, "height":960})
        page.set_default_timeout(12000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        form = page.locator("#projectForm")
        name = form.locator("[name=name]")
        periodic = form.locator("[name=auto_sync]")
        submit = form.locator("button.primary")
        select = page.locator("#projectSourceSelect")
        details = page.locator("#projectCreateAdvanced")
        scope = page.locator("#projectSourceScope")
        quick = page.locator("#libraryCreateProject")

        def login(value):
            page.goto(base + "/assets/styles.css")
            page.evaluate("""t => {localStorage.setItem('nasAiToken',t);
                localStorage.setItem('nasAiOnboardingDismissed','1')}""", value)
            page.goto(base + "/#library")
            expect(page.locator("#view-library")).to_be_visible(timeout=15000)

        def shot(label):
            if output:
                page.screenshot(path=output / f"{label}.png")

        def choose(child):
            page.locator("#browseCreateNas").click()
            page.locator("#projectNasFolders").get_by_role("button", name=child.name, exact=True).click()
            expect(page.locator("#projectNasLocation")).to_contain_text(child.name)
            page.locator("#projectNasChoose").click()
            expect(select).to_have_value(str(child))

        def create(status=201):
            with page.expect_response(lambda r: r.url == base + "/api/projects" and r.request.method == "POST") as event:
                submit.click()
            response = event.value
            assert response.status == status, response.text()
            if status == 201:
                expect(page.locator("#projectTitle")).to_have_text(response.json()["name"])
                return response.json(), response.request.post_data_json

        login(token)
        uploads = page.locator("#libraryCards .library-card").filter(has_text="上传空间")
        expect(uploads).to_contain_text("暂无文件")
        expect(uploads).not_to_contain_text("扫描")
        page.locator(f'#libraryLibTree [data-rail-lib="{lid}"]').click()
        page.locator("#libraryKind").select_option("image")
        expect(page.locator("#librarySource")).to_have_value(str(lid))
        shot("library")
        quick.click()
        expect(name).to_have_value(library["name"])
        expect(select).to_have_value(str(source))
        expect(scope).to_contain_text("3 项")
        expect(scope).to_contain_text("不受筛选影响")
        expect(periodic).not_to_be_checked()
        expect(details.locator("[name=all_members]")).to_be_hidden()
        expect(details.locator("[name=all_members]")).not_to_be_checked()
        shot("source")
        choose(source / "待定")
        expect(scope).to_contain_text("还没有")
        expect(submit).to_be_disabled()
        periodic.check()
        expect(submit).to_be_enabled()
        select.select_option(str(source))
        choose(folder)
        expect(name).to_have_value(folder.name)
        expect(periodic).not_to_be_checked()
        expect(scope).to_contain_text("2 项")
        page.set_viewport_size({"width":390, "height":844})
        shot("mobile")
        for selector in ("#projectModal .modal-card", "#projectForm", "#projectCreateNas"):
            assert page.locator(selector).evaluate("el=>el.scrollWidth<=el.clientWidth"), selector
        details.locator("summary").click()
        form.locator("[name=all_members]").check()
        submit.click()
        page.locator("#dialogCancel").click()
        assert api("GET", "/api/projects") == []
        form.locator("[name=all_members]").uncheck()
        details.locator("summary").click()
        page.set_viewport_size({"width":1440, "height":960})
        # Explicitly test that an old preview cannot silently include a new file.
        extra = folder / "补拍.txt"
        extra.write_text("updated")
        scan()
        create(409)
        expect(scope).to_contain_text("文件清单已变化")
        expect(page.locator("#projectCreateError")).to_be_hidden()
        expect(submit).to_be_disabled()
        assert api("GET", "/api/projects") == []
        shot("changed")
        page.locator("#projectSourceRefresh").click()
        expect(scope).to_contain_text("3 项")
        project, body = create()
        assert project["asset_count"] == 3 and not body["all_members"]
        assert body["import_once"]["directory"] == str(folder)
        assert "directory" not in body and "ingest" not in body
        path = f"/api/projects/{project['id']}"
        assert not api("GET", path)["nas"]["bound"]
        assets = api("GET", path + "/assets")["items"]
        assert {a["title"] for a in assets} == {"脚本.txt","策划.txt","补拍.txt"}
        expect(page.locator('#projectFolderTree [aria-label="文案"]')).to_be_visible()
        assert (nested / "脚本.txt").read_text() == "screenplay"
        (nested / "附录.txt").write_text("appendix")
        scan()
        assert api("GET", path + "/assets")["total"] == 3
        print("PASS filter-independent previews, empty folder, mobile, access confirmation, stale list, "
              "folder structure, one-time file references and later scan isolation")

        page.locator("#backToProjects").click()
        page.locator("#createProject").click()
        expect(name).to_have_value("")
        expect(select).to_have_value("")
        expect(details.locator("[name=all_members]")).to_be_hidden()
        name.fill("日常同步")
        select.select_option(str(source))
        expect(scope).to_contain_text("5 项")
        choose(folder)
        expect(name).to_have_value("日常同步")
        expect(scope).to_contain_text("4 项")
        periodic.check()
        details.locator("summary").click()
        form.locator("[name=playback]").select_option("480p")
        form.locator("[name=editing]").select_option("720p")
        form.locator("[name=sidecar]").check()
        periodic.uncheck()
        expect(form.locator("[name=sidecar]")).to_be_hidden()
        periodic.check()
        expect(form.locator("[name=sidecar]")).not_to_be_checked()
        shot("recurring")
        linked, body = create()
        assert body["directory"] == str(folder) and "import_once" not in body
        assert body["ingest"] == {"playback":"480p", "editing":"720p", "auto_sync":True}
        active = f"/api/projects/{linked['id']}"
        assert api("GET", active)["nas"]["ingest"]["auto_sync"]
        deadline = time.monotonic() + 20
        while api("GET", active + "/assets")["total"] != 4:
            assert time.monotonic() < deadline
            time.sleep(.2)
        assert api("GET", path + "/assets")["total"] == 3
        assert len([item for item in api("GET", "/api/libraries") if not item["is_system"]]) == 1
        print("PASS shared form, manual name, explicit recurring sync, proxy preferences, "
              "sidecar reset and reuse of existing source")
        password = secrets.token_urlsafe(24)
        api("POST", "/api/users", json={"username":"member", "display_name":"成员",
                                        "role":"member", "password":password, "library_ids":[lid]})
        member = api("POST", "/api/auth/login", json={"username":"member", "password":password})["token"]
        login(member)
        expect(quick).to_be_hidden()
        assert page.evaluate("async()=>await api('/api/projects')") == []
        fid = next(item["id"] for item in api("GET", f"/api/files?library_id={lid}")["items"]
                   if item["name"] == "策划.txt")
        page.goto(base + f"/#library?file={fid}")
        file_name = page.locator("#fileName")
        attach = page.locator("#addFileToProject")
        expect(file_name).to_have_text("策划.txt")
        expect(attach).to_be_enabled()
        # Hold the details request across reload to test a genuinely pending viewer.
        pending = []
        detail_url = base + f"/api/files/{fid}"
        page.route(detail_url, pending.append, times=1)
        with page.expect_request(detail_url):
            page.reload()
        expect(file_name).to_have_text("正在载入")
        expect(attach).to_be_disabled()
        pending.pop().continue_()
        expect(file_name).to_have_text("策划.txt")
        expect(attach).to_be_enabled()
        attach.click()
        expect(name).to_have_value("策划")
        expect(page.locator("#projectFirstFile")).to_contain_text("策划.txt")
        expect(page.locator("#projectCreateNas")).to_be_hidden()
        shot("first-file")
        single, _ = create()
        expect(page.locator("#assetTargetProject")).to_have_value(str(single["id"]))
        add = page.locator("#assetPickerResults [data-add-picked-file]")
        expect(add).to_have_count(1)
        expect(add).to_have_attribute("data-add-picked-file", str(fid))
        add.click()
        expect(add).to_have_text("已添加")
        single_asset, = api("GET", f"/api/projects/{single['id']}/assets")["items"]
        assert single_asset["title"] == "策划.txt"
        assert not errors, errors
        print(f"PASS Chromium {browser.version}, private by default, hidden folder import for members "
              "and first-project file selection retained")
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
