"""Search pagination, disabled model, album filters and project isolation on a temporary server."""
import argparse
from pathlib import Path
import runpy
import secrets
import tempfile
import time

from PIL import Image
from playwright.sync_api import expect, sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def seed(client, library):
    def request(method, path, **kwargs):
        r = client.request(method, path, **kwargs)
        r.raise_for_status()
        return r.json()

    token = request("POST", "/api/auth/bootstrap", json={
        "username": "editor", "display_name": "制片", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    folder = library / "brief"
    folder.mkdir()
    for i in range(43):
        Image.new("RGB", (32, 32), (36, i * 5, 150)).save(folder / f"campaign-{i:02}.jpg")
    lid = request("POST", "/api/libraries", json={"name": "Samples", "path": str(folder)})["id"]
    tid = request("POST", f"/api/libraries/{lid}/discover")["task_id"]
    for _ in range(200):
        if next(row["status"] for row in request("GET", "/api/tasks") if row["id"] == tid) == "completed":
            break
        time.sleep(.1)
    else:
        raise RuntimeError("discovery did not finish")
    rows = request("GET", "/api/files?limit=60&kind=image")["items"]
    assert len(rows) == 43
    pid = request("POST", "/api/projects", json={"name": "品牌物料"})["id"]
    hidden = request("POST", "/api/projects", json={"name": "排除索引", "exclude_ai": True})["id"]
    for item in rows[:2]:
        request("POST", f"/api/projects/{pid}/assets", json={"file_id": item["id"]})
    request("POST", "/api/smart-albums", json={
        "name": "整组", "query": "campaign", "kind": "image", "filters": {"library_id": lid}})
    request("PUT", f"/api/files/{rows[0]['id']}/tags", json={"tags": ['客户 "A"']})
    request("POST", "/api/smart-albums", json={
        "name": "限定标签", "query": "campaign", "kind": "image", "filters": {"tag": '客户 "A"'}})
    request("POST", "/api/smart-albums", json={
        "name": "未载入的条件", "query": "campaign", "kind": "image", "filters": {"event_id": 987654}})
    return token, pid, hidden


def check(browser, base, token, pid, hidden):
    errors = []
    page = browser.new_page(viewport={"width": 1380, "height": 900})
    page.on("pageerror", lambda e: errors.append(str(e)))
    get = page.locator
    expect.set_options(timeout=15000)
    page.goto(base + "/assets/styles.css")
    page.evaluate("""t => {localStorage.setItem('nasAiToken',t);
        localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
    page.goto(base + "/#albums")
    albums = get("#smartAlbumList [data-smart-album]")
    albums.filter(has_text="整组").click()
    hits = get("#smartAlbumDetail [data-file]")
    expect(hits).to_have_count(40)
    hits.last.click()
    expect(get("#filePosition")).to_have_text("40 / 40+")
    get("#nextFile").click()
    expect(get("#filePosition")).to_have_text("41 / 43")
    get("#previousFile").click()
    expect(get("#filePosition")).to_have_text("40 / 43")
    get("#fileModal [data-close]").click()
    expect(hits).to_have_count(43)
    assert len(set(hits.evaluate_all("rows=>rows.map(row=>row.dataset.file)"))) == 43
    expect(get("[data-album-more]")).to_be_hidden()
    get("[data-use-smart-album]").click()
    cards = get("#searchResults [data-file]")
    expect(cards).to_have_count(20)
    expect(get("#searchMore")).to_be_visible()
    cards.last.click()
    get("#searchWorkbench [data-inspector-detail]").click()
    expect(get("#filePosition")).to_have_text("20 / 20+")
    get("#nextFile").click()
    expect(get("#filePosition")).to_have_text("21 / 40+")
    get("#fileModal [data-close]").click()
    get("#searchMore").click()
    expect(cards).to_have_count(43)
    assert len(set(cards.evaluate_all("rows=>rows.map(row=>row.dataset.file)"))) == 43
    expect(get("#searchMore")).to_be_hidden()
    get("#searchCriteria summary").click()
    formats = get("#searchCriteria [data-media-field=file_extensions]")
    formats.fill("png")
    formats.press("Tab")
    expect(cards).to_have_count(0)
    formats.fill(".JPG，png")
    formats.press("Tab")
    expect(cards).to_have_count(20)
    get("#searchCriteria button").click()
    expect(formats).to_have_value("")
    get("#searchCriteria summary").click()
    get("#visualProjectFilter").select_option(str(pid))
    expect(cards).to_have_count(2)
    get("#searchScene").click()
    expect(get("#searchResults")).to_contain_text("未启用素材语义模型")
    expect(cards).to_have_count(0)
    get("#searchMixed").click()
    expect(cards).to_have_count(2)
    expect(get("#visualProjectFilter")).to_have_value(str(pid))
    expect(get(f'#visualProjectFilter option[value="{hidden}"]')).to_have_count(0)
    get("#clearSearchFilters").click()
    expect(cards).to_have_count(20)
    page.goto(f"{base}/#project?project={hidden}")
    expect(get("#projectTitle")).to_have_text("排除索引")
    expect(get("#searchProjectScene")).to_be_hidden()
    for label, selector, key, count in [("限定标签", "#searchTag", '客户 "A"', 1),
                                        ("未载入的条件", "#searchEvent", "987654", 0)]:
        page.goto(base + "/#albums")
        albums.filter(has_text=label).click()
        get("[data-use-smart-album]").click()
        expect(get(selector)).to_have_value(key)
        expect(cards).to_have_count(count)
        if not count:
            expect(get("#searchResults")).to_contain_text("没有找到相关内容")
    assert not errors, errors
    print("PASS album 40+3, search 20+20+3, scope, model disabled, restore, exclusion", browser.browser_type.name)


def check_filters(browser, base, token, pid, output):
    errors = []
    page = browser.new_page(viewport={"width": 1360, "height": 900})
    page.on("pageerror", lambda e: errors.append(str(e)))
    get = page.locator
    page.goto(base + "/assets/styles.css")
    page.evaluate("""t => {localStorage.setItem('nasAiToken',t);
        localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
    page.goto(base + "/#search")
    name = "图片规则 " + browser.browser_type.name
    get('#kindFilters [data-kind="image"]').click()
    cards = get("#searchResults [data-file]")
    expect(cards).to_have_count(20)
    expect(get("#searchSummary")).to_contain_text("共 43 个文件")
    expect(get("#mainSearchInput")).to_have_value("")
    get("#searchCriteria summary").click()
    ext = get('#searchCriteria [data-media-field="file_extensions"]')
    ext.fill("jpg")
    ext.press("Tab")
    get("#saveSmartAlbum").click()
    get("#dialogInput").fill(name)
    get("#dialogConfirm").click()
    expect(get("#toast")).to_contain_text("智能相册已保存")
    page.goto(base + "/#albums")
    album = get("#smartAlbumList [data-smart-album]").filter(has_text=name)
    album_id = album.get_attribute("data-smart-album")
    album.click()
    hits = get("#smartAlbumDetail [data-file]")
    expect(hits).to_have_count(40)
    get("[data-album-more]").click()
    expect(hits).to_have_count(43)
    get("[data-refresh-album]").click()
    expect(hits).to_have_count(40)
    get("[data-use-smart-album]").click()
    expect(ext).to_have_value("jpg")
    expect(get("#editingAlbumName")).to_contain_text(name)
    get("#visualProjectFilter").select_option(str(pid))
    expect(cards).to_have_count(2)
    if output:
        page.screenshot(path=output / f"{browser.browser_type.name}-edit.png", animations="disabled")
    get("#updateSmartAlbum").click()
    get("#dialogInput").fill(name + " 修改")
    get("#dialogConfirm").click()
    expect(get("#editingAlbumName")).to_contain_text("修改")
    get("#saveSmartAlbum").click()
    get("#dialogInput").fill(name + " 副本")
    get("#dialogConfirm").click()
    expect(get("#toast")).to_contain_text("智能相册已保存")
    expect(get("#editingAlbumName")).to_contain_text("修改")
    get("#cancelSmartAlbum").click()
    expect(get("#editingAlbumName")).to_be_hidden()
    page.goto(base + "/#albums")
    updated = get(f'#smartAlbumList [data-smart-album="{album_id}"]')
    clone = get("#smartAlbumList [data-smart-album]").filter(has_text=name + " 副本")
    expect(clone).to_have_count(1)
    assert clone.get_attribute("data-smart-album") != album_id
    expect(updated).to_contain_text(name + " 修改")
    updated.click()
    expect(hits).to_have_count(2)
    page.set_viewport_size({"width": 390, "height": 850})
    expect(get("[data-refresh-album]")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    if output:
        page.screenshot(path=output / f"{browser.browser_type.name}-mobile.png", full_page=True, animations="disabled")
    assert not errors, errors
    page.close()
    print("PASS filter-only search, album refresh, edit in place, scope and mobile", browser.browser_type.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", required=True)
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder, private_app(Path(folder).resolve()) as (client, base, lib):
        seeded = seed(client, lib)
        with sync_playwright() as pw:
            for engine in ([pw.chromium, pw.firefox] if args.firefox else [pw.chromium]):
                browser = engine.launch(**({"executable_path": args.chromium} if engine == pw.chromium else {}))
                try:
                    check(browser, base, *seeded)
                    check_filters(browser, base, *seeded[:2], args.output)
                finally:
                    browser.close()
