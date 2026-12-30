"""Run daily workbench actions in isolated Chrome. The temporary app has no vector service."""
import argparse
from pathlib import Path
import runpy
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright

nav = runpy.run_path(str(Path(__file__).with_name("test-daily-navigation.py")))


def seed(api, folder):
    owner, _, _, project, _ = nav["fixtures"](api, folder)
    api.cookies.clear()
    api.headers["Authorization"] = "Bearer " + owner
    library = next(item["id"] for item in api.get("/api/libraries").json()
                   if Path(item["path"]).resolve() == folder.resolve())
    for index in range(3):
        Image.new("RGB", (360, 220), (21 + 65 * index, 110, 170)).save(folder / f"现场选片{index}.jpg")
    api.post(f"/api/libraries/{library}/discover", json={}).raise_for_status()
    for _ in range(100):
        items = api.get("/api/files").raise_for_status().json()["items"]
        if len([row for row in items if row["kind"] == "image"]) == 3:
            return owner, project, [row["id"] for row in items if row["kind"] == "image"]
        time.sleep(.1)
    raise AssertionError("Discovery did not finish")


def run(page, base, api, owner, project, image, output, mobile):
    get = page.locator
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(8000)
    width = page.viewport_size["width"]

    def visit(view):
        page.evaluate("view => location.hash = view", view)
        nav["active"](page, view)

    def check(step):
        assert not errors, errors
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth"), step
        if output:
            page.screenshot(path=output / f"{width}-{step}.png", animations="disabled")
        print(width, step, "OK", flush=True)

    def activate(locator):
        if mobile:
            locator.tap()
        else:
            locator.click()

    page.goto(base + "/assets/styles.css")
    page.evaluate("t => localStorage.setItem('nasAiToken', t)", owner)
    page.goto(base)
    expect(get(".workspace-pill i")).to_have_text("OWNER")
    daily = get(f'#dailyFiles [data-source-action="file-{image}"]')
    expect(daily).to_be_visible()
    page.wait_for_function("""() => {
      const imgs = [...document.querySelectorAll('#dailyFiles img')];
      return imgs.length === 3 && imgs.every(img => img.naturalWidth > 0);
    }""")
    check("thumbnails")
    for entry, modal in (("#homeImageSearch", "#imageSearchModal"), ("#homeNewProject", "#projectModal"),
                         (daily, "#fileModal")):
        activate(get(entry) if isinstance(entry, str) else entry)
        expect(get(modal)).to_be_visible()
        if modal == "#fileModal":
            expect(get("#fileName")).to_contain_text("现场选片")
        check(modal[1:])
        page.keyboard.press("Escape")
        expect(get(modal)).to_be_hidden()

    # The mobile project toolbar keeps add/share and groups secondary tools.
    activate(get(f'#dailyProjects [data-source-action="project-{project}"]'))
    nav["active"](page, "project")
    expect(get("#projectTitle")).to_have_text("春季影像企划")
    toggle = get("#toggleProjectTools")
    expect(get("#addProjectAsset")).to_be_visible()
    expect(get("#projectShareButton")).to_be_visible()
    if mobile:
        expect(get("#projectInboxButton")).to_be_hidden()
        expect(toggle).to_have_attribute("aria-expanded", "false")
        activate(toggle)
        expect(toggle).to_have_attribute("aria-expanded", "true")
    else:
        expect(toggle).to_be_hidden()
    check("projectTools")
    for entry, modal in [("Inbox", "Inbox"), ("Capture", "Capture"), ("Members", "Member"),
                         ("Statuses", "Statuses"), ("Nas", "Nas")]:
        activate(get(f"#project{entry}Button"))
        dialog = get(f"#project{modal}Modal")
        expect(dialog).to_be_visible()
        page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
    if mobile:
        activate(toggle)
        expect(get("#projectNasButton")).to_be_hidden()
    check("projectActions")
    visit("library")
    row = get(f'#libraryResults [data-file="{image}"]')
    thumb = row.locator("img").first.element_handle()
    activate(get("#libraryWorkbench [data-wb-layout=compact]"))
    expect(get("#searchWorkbench [data-wb-layout=compact]")).to_have_attribute("aria-pressed", "true")
    assert thumb.evaluate("el => el.isConnected")
    check("compact")
    page.reload()
    expect(get("#libraryWorkbench [data-wb-layout=compact]")).to_have_attribute("aria-pressed", "true")
    expect(row).to_be_visible()
    for layout in ("list", "grid"):
        activate(get(f"#libraryWorkbench [data-wb-layout={layout}]"))
        expect(row).to_be_visible()
        expect(row.locator("[data-quick-project]")).to_have_accessible_name("添加到项目")
        check(layout)

    assets = f"/api/projects/{project}/assets"
    count = api.get(assets).raise_for_status().json()["total"]
    if not mobile:
        row.hover()
    quick = row.locator("[data-quick-project]")
    expect(quick).to_have_css("opacity", "1")
    activate(quick)
    expect(get("#assetTargetProject")).to_have_value(str(project))
    add = get(f'#assetPickerResults [data-add-picked-file="{image}"]')
    expect(add).to_be_enabled()
    assert api.get(assets).raise_for_status().json()["total"] == count
    activate(add)
    expect(add).to_have_text("已添加")
    expect(add).to_be_disabled()
    actual = api.get(assets).raise_for_status().json()
    assert actual["total"] == count + 1 and image in [a["file_id"] for a in actual["items"]]
    check("added")
    page.keyboard.press("Escape")
    expect(get("#addAssetModal")).to_be_hidden()
    activate(row.locator(".card-favorite"))
    expect(row.locator(".card-favorite")).to_have_accessible_name("取消收藏")
    visit("home")
    activate(get('#view-home [data-source-action="favorites"]'))
    nav["active"](page, "library")
    expect(get("#libraryFavorite")).to_be_checked()
    expect(row).to_be_visible()
    check("favorites")
    if not mobile:
        get("#libraryKind").select_option("image")
        expect(get("#libraryResults [data-file]")).to_have_count(1)
    with page.expect_response(lambda r: "/visual-similar?" in r.url) as original:
        activate(row.locator("[data-find-similar]"))
    response = original.value
    assert response.status == 503, response.status
    query = parse_qs(urlsplit(response.url).query)
    assert query["favorite"] == ["true"] and (mobile or query["kind"] == ["image"]), query
    retry = get("#searchResults [data-retry-visual]")
    expect(retry).to_be_visible()
    expect(get("#mainSearchInput")).to_have_value("相似于：" + daily.get_attribute("title"))
    check("unavailable")
    with page.expect_response(lambda r: "/visual-similar?" in r.url) as second:
        activate(retry)
    assert second.value.url == response.url
    expect(retry).to_be_visible()
    check("retry")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as temp, nav["private_app"](Path(temp)) as (api, base, folder):
        owner, project, images = seed(api, folder)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=args.chromium)
            for index, size in enumerate(((1440, 900), (390, 844))):
                mobile = index == 1
                page = browser.new_page(viewport=dict(zip(("width", "height"), size)), has_touch=mobile,
                                        is_mobile=mobile, color_scheme="dark" if mobile else "light")
                run(page, base, api, owner, project, images[index], args.output, mobile)
                page.close()
            browser.close()
