"""Check cross-page project selection and edits in isolated, disposable workspaces."""
import argparse
import runpy
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def verify(browser, client, base, output):
    fixture = runpy.run_path(str(Path(__file__).with_name("test-card-workflow.py")))["fixture"]
    api, token, viewer, project, target, _, folder = fixture(client)
    root = f"/api/projects/{project}"
    assets = root + "/assets"
    source = api("GET", f"/api/assets/{target}")["versions"][0]["file_id"]
    owner = api("GET", root)["project"]["owner_id"]
    expected = {api("POST", assets, json={
        "file_id": source, "title": f"候选镜头 {i:02}", "folder_id": folder,
    })["id"] for i in range(51)}
    smart = api("POST", root + "/smart-folders", json={
        "name": "已选镜头", "filters": {"assignee_id": owner, "min_rating": 4, "tags": ["初选"]},
    })
    errors = []

    def login(key):
        page = browser.new_page(viewport={"width": 1440, "height": 980})
        page.set_default_timeout(7500)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(base + "/assets/styles.css")
        page.evaluate("""key => {localStorage.setItem('nasAiToken',key);
            localStorage.setItem('nasAiOnboardingDismissed','1')}""", key)
        page.goto(f"{base}/#project?project={project}")
        expect(page.locator("#projectAssets .asset-card")).to_have_count(48)
        return page

    page = login(token)
    get = page.locator
    cards = get("#projectAssets .asset-card")
    checks = cards.locator("[data-project-asset-check]")
    count = get("#projectSelectionCount")
    cross = get("#selectProjectMatches")
    batch = get("#projectBatchForm")
    status = get('[data-project-status="grading"]')
    query = get("#projectAssetSearch [name=q]")
    query.fill("候选")
    query.press("Enter")
    expect(cross).to_have_text("跨页全选 51 项")
    query.press("Control+a")
    expect(batch).to_be_hidden()
    cards.first.locator("h3").click(modifiers=["Meta"])
    cards.nth(2).locator("h3").click(modifiers=["Shift"])
    expect(count).to_contain_text("已选 3 项")
    checks.first.press("Control+a")
    expect(count).to_contain_text("已选 48 项")
    checks.first.press("Escape")
    expect(batch).to_be_hidden()
    print("PASS modified clicks, keyboard select and clear, input exception")

    page.evaluate("window.scrollTo(0, 0)")
    first, second = (cards.nth(i).bounding_box() for i in range(2))
    x, y = first["x"] + 8, first["y"] + 10
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + first["width"] - 18, 972, steps=5)
    page.wait_for_function("""() => window.scrollY > 160 &&
        document.querySelectorAll('#projectAssets .asset-selected').length >= 3""")
    page.keyboard.press("Escape")
    page.mouse.up()
    expect(get("#projectSelectionBox")).to_be_hidden()
    expect(get("#projectAssets .asset-selected")).to_have_count(0)
    page.evaluate("window.scrollTo(0, 0)")
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(second["x"] + 10, y + 70, steps=5)
    page.mouse.up()
    expect(count).to_contain_text("已选 2 项")
    get("#clearProjectSelection").click()
    checks.nth(35).check()
    toggle = get("#toggleProjectBatch")
    expect(toggle).to_have_text("返回编辑")
    toggle.click()
    expect(batch).to_be_in_viewport(ratio=1)
    expect(toggle).to_have_text("收起编辑")
    get("#clearProjectSelection").click()
    print("PASS scroll while framing, cancel and reselect")

    delayed = []
    page.route("**/assets?*selection_only=true*", lambda route: delayed.append(route))
    with page.expect_request("**/assets?*selection_only=true*"):
        cross.click()
    expect(cross).to_be_disabled()
    get("#clearProjectSelection").click()
    expect(cross).to_be_enabled()
    assert delayed
    delayed[0].abort()
    page.unroute("**/assets?*selection_only=true*")
    expect(batch).to_be_hidden()
    cross.click()
    expect(count).to_contain_text("已选 51 项（其他页 3 项）")
    get('.asset-board-head [data-project-page="1"]').click()
    expect(checks).to_have_count(3)
    expect(cards.locator("input:checked")).to_have_count(3)
    expect(count).to_contain_text("其他页 48 项")
    batch.locator("[name=assignee_id]").select_option(str(owner))
    batch.locator("[name=rating]").select_option("4")
    batch.locator("[name=tags]").fill("初选，交接")
    if output:
        page.screenshot(path=output / "selected.png")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_function("() => document.querySelector('.sidebar').getBoundingClientRect().right <= 0.5")
    for selector in ("#projectSelection", "#projectBatchForm"):
        assert get(selector).evaluate("el=>el.scrollWidth<=el.clientWidth"), selector
    if output:
        batch.screenshot(path=output / "batch-mobile.png")
    with page.expect_response(base + assets + "/batch") as response:
        batch.locator("button.primary").click()
    assert response.value.json() == {"updated": 51, "selected": 51}
    expect(batch).to_be_hidden()
    expect(cards.locator(".asset-assignee")).to_have_count(3)
    for row in api("GET", assets)["items"]:
        if row["id"] in expected:
            assert row["rating"] == 4 and row["assignee_id"] == owner and set(row["tags"]) == {"初选", "交接"}
        else:
            assert row["assignee_id"] is None and "交接" not in row["tags"]
    print("PASS cancelled selection, paged filtered edits, 390 px layout, untouched outsiders")

    page.set_viewport_size({"width":1440, "height":980})
    get(f'[data-project-smart="{smart["id"]}"]').click()
    expect(checks).to_have_count(48)
    expect(get('#projectActiveFilters [data-remove-filter=assignee_id]')).to_contain_text("素材负责人")
    cross.click()
    expect(count).to_contain_text("已选 51 项")
    with page.expect_response(base + assets + "/batch") as response:
        cards.first.locator(".asset-drag-handle").drag_to(status)
    assert response.value.json() == {"updated": 51, "selected": 51}
    expect(status).to_contain_text("51")
    status.click()
    expect(status).to_have_attribute("aria-pressed", "true")
    expect(get('#projectActiveFilters [data-remove-filter=assignee_id]')).to_contain_text("素材负责人")
    expect(cross).to_have_text("跨页全选 51 项")
    if output:
        page.screenshot(path=output / "status.png")
    status.click()
    expect(status).to_have_attribute("aria-pressed", "false")
    cross.click()
    expect(count).to_contain_text("已选 51 项")
    batch.locator("[name=assignee_id]").select_option("none")
    batch.locator("[name=rating]").select_option("0")
    batch.locator("[name=status]").select_option(label="清除状态")
    with page.expect_response(base + assets + "/batch") as response:
        batch.locator("button.primary").click()
    assert response.value.json() == {"updated": 51, "selected": 51}
    expect(cards).to_have_count(0)
    rows = api("GET", assets, params={"max_rating":0, "assignee_id":0, "status_is_empty":True})
    assert {x["id"] for x in rows["items"]} == expected
    assert api("GET", assets, params={"smart_folder_id":smart["id"]})["total"] == 0
    get("[data-clear-filters=project]").click()
    expect(checks).to_have_count(48)
    get('[data-project-status=""]').click()
    expect(get('#projectActiveFilters [data-remove-filter=status_is_empty]')).to_contain_text("无状态")
    expect(cross).to_have_text("跨页全选 51 项")
    if not get("#projectAssetFilters").is_visible():
        get("#toggleProjectAssetFilters").click()
    if not get("#projectFileFilters [name=assignee_id]").is_visible():
        get("#projectFileFilters summary").click()
    get("#projectFileFilters [name=assignee_id]").select_option("0")
    query.press("Enter")
    expect(get('#projectActiveFilters [data-remove-filter=assignee_id]')).to_contain_text("未分配")
    expect(cross).to_have_text("跨页全选 51 项")
    cross.click()
    expect(count).to_contain_text("已选 51 项")
    cards.first.locator("h3").click()
    get("[data-review-tab=details]").click()
    get("#assetDetailForm [name=assignee_id]").select_option(str(owner))
    get("#assetDetailForm button.primary").click()
    expect(count).to_contain_text("已选 50 项")
    expect(cross).to_have_text("跨页全选 50 项")
    print("PASS editing an asset prunes only that item from the cross-page selection")
    get("#closeAssetReview").click()
    # A collaborator changes another assignment while the batch form is open.
    changed = int(checks.first.get_attribute("data-project-asset-check"))
    api("PATCH", f"/api/assets/{changed}", json={"assignee_id": owner})
    batch.locator("[name=rating]").select_option("5")
    batch.locator("button.primary").click()
    expect(get("#toast")).to_contain_text("已移除不再符合筛选条件")
    expect(count).to_contain_text("已选 49 项")
    assert all(not x["rating"] for x in api("GET", assets)["items"] if x["id"] in expected)
    print("PASS concurrent reassignment blocks the stale batch and updates the selection")
    expect(login(viewer).locator("#projectSelection")).to_be_hidden()
    assert not errors, errors
    print("PASS smart folder, drag-to-status, status chips, unassign and clear, viewer controls")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with sync_playwright() as pw:
        for engine in ([pw.chromium, pw.firefox] if args.firefox else [pw.chromium]):
            output = args.output / engine.name if args.output else None
            if output:
                output.mkdir(exist_ok=True, parents=True)
            browser = engine.launch(**({"executable_path":args.chromium} if engine == pw.chromium else {}))
            try:
                print(engine.name, browser.version)
                with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, base, _):
                    verify(browser, client, base, output)
            finally:
                browser.close()
