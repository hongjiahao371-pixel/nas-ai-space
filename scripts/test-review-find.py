"""Check review discussion search, navigation, selection export and draft pens on loopback."""
import argparse
import csv
import io
import runpy
import tempfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect, sync_playwright


private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
seed = runpy.run_path(str(Path(__file__).with_name("test-review-filter-sync.py")))["seed"]


def draw(page, scope, stage, trigger, output):
    layer = page.locator(stage)
    bar = page.locator(scope + " .review-ink")
    page.locator(trigger).click()
    expect(bar).to_be_visible()
    color = bar.locator("input[type=color]")
    undo = bar.locator("[data-ink=undo]")
    redo = bar.locator("[data-ink=redo]")
    expect(undo).to_be_disabled()

    def stroke(rgb, x):
        color.fill(rgb)
        layer.scroll_into_view_if_needed()
        b = layer.bounding_box()
        sx, sy = b["x"] + b["width"] * x, b["y"] + b["height"] * .42
        page.mouse.move(sx, sy)
        page.mouse.down()
        page.mouse.move(sx + 45, sy + 40, steps=10)
        page.mouse.up()
        expect(layer.locator(f'polyline[stroke="{rgb}"]')).to_have_count(1)

    stroke("#1199ee", .32)
    stroke("#cc3311", .48)
    undo.click()
    expect(layer.locator('polyline[stroke="#cc3311"]')).to_have_count(0)
    expect(layer.locator('polyline[stroke="#1199ee"]')).to_have_count(1)
    redo.click()
    expect(layer.locator('polyline[stroke="#cc3311"]')).to_have_count(1)
    page.locator(scope + ' :is([data-ink=clear], #clearDrawing)').click()
    expect(layer.locator('polyline[stroke="#1199ee"]')).to_have_count(0)
    redo.click()
    stroke("#99dd77", .56)
    expect(redo).to_be_disabled()
    if output:
        bar.screenshot(path=output)


def verify(client, base, library, browser, output):
    token, pid, aid, v1, v2, old, private, solved, first, second, shared, link = seed(client, library)
    buf = io.BytesIO()
    Image.new("RGB", (80, 54), "red").save(buf, format="PNG")
    client.post(f"/api/comments/{second}/attachments", headers={"X-Filename": "Note_A.PNG"},
                content=buf.getvalue()).raise_for_status()
    client.post(f"/api/public/shares/{link['token']}/comments", json={
        "asset_id": aid, "version_id": v2, "parent_id": first, "guest_name": "Alice", "body": "收到",
    }).raise_for_status()
    errors = []
    page = browser.new_page(viewport={"width": 1440, "height": 930}, accept_downloads=True)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base + "/assets/styles.css")
    page.evaluate("""t => {localStorage.setItem('nasAiToken', t);
        localStorage.setItem('nasAiOnboardingDismissed', '1')}""", token)
    page.goto(base + f"/#project?project={pid}&asset={aid}&version={v2}")
    expect(page.locator("#reviewCanvas video")).to_be_visible()
    page.wait_for_function("() => document.querySelector('#reviewCanvas video')?.readyState >= 2")
    query = page.locator("#reviewCommentFind input")
    rows = page.locator("#reviewComments > [data-review-comment]")
    expect(rows).to_have_count(5)
    query.fill("  note_a ")
    expect(rows).to_have_count(1)
    expect(rows).to_have_attribute("data-review-comment", str(second))
    query.fill("alice")
    expect(rows).to_have_attribute("data-review-comment", str(first))
    query.fill("保留边距")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("左侧留白加大")
    query.press("Enter")
    expect(page.locator("#reviewCommentFind span")).to_have_text("1/1")
    page.wait_for_function("() => Math.abs(document.querySelector('#reviewCanvas video').currentTime-1)<.04")
    expect(page.locator("#reviewCanvas [data-focus-comment]")).to_have_count(1)
    expect(page.locator("#annotationLayer polyline")).to_have_count(1)
    if output:
        page.screenshot(path=output / "team.png")
    page.locator("#exportFilteredReview").click()
    export = page.locator("#reviewExportForm")
    expect(export.locator("#reviewExportContext")).to_contain_text("保留边距")
    with page.expect_request("**/review-export/selection?format=prompt*") as posted:
        export.locator("#copyReviewPrompt").click()
    expect(export.locator("#reviewPromptText")).to_be_visible()
    assert posted.value.method == "POST" and posted.value.post_data_json == [first]
    prompt = export.locator("#reviewPromptText").input_value()
    assert "保留边距" in prompt and "左侧留白加大" in prompt
    assert "内部回复" not in prompt and "右侧边缘对齐" not in prompt
    export.locator("[name=format]").select_option("csv")
    with page.expect_download() as event:
        export.get_by_role("button", name="导出", exact=True).click()
    with event.value.path().open(encoding="utf-8-sig", newline="") as stream:
        row, = csv.DictReader(stream)
    assert "保留边距" in row["意见"] and "左侧留白加大" in row["意见"]
    page.locator("#exportFilteredReview").click()
    export.locator("[name=format]").select_option("edl")
    with page.expect_download() as event:
        export.get_by_role("button", name="导出", exact=True).click()
    edl = event.value.path().read_text(encoding="utf-8-sig")
    assert "左侧留白加大" in edl and "右侧边缘对齐" not in edl and "内部回复" not in edl
    query.fill("侧")
    expect(rows).to_have_count(2)
    query.press("Enter")
    expect(page.locator("#reviewComments .linked-comment")).to_have_attribute("data-review-comment", str(second))
    query.press("Shift+Enter")
    expect(page.locator("#reviewComments .linked-comment")).to_have_attribute("data-review-comment", str(first))
    query.press("Escape")
    expect(rows).to_have_count(5)
    query.fill("不存在<>&")
    expect(rows).to_have_count(0)
    expect(page.locator("#reviewCommentFind button").last).to_be_disabled()
    form = page.locator("#reviewCommentForm")
    body = form.locator("textarea")
    files = form.locator("input[name=attachments]")
    external = form.locator("input[name=external]")
    versions = page.locator("#reviewVersionSelect")
    time_y = form.locator("input[name=time_start]").bounding_box()["y"]
    assert abs(form.locator("input[name=time_end]").bounding_box()["y"] - time_y) <= 1
    assert abs(external.bounding_box()["y"] - time_y) < 20
    body.fill("新版草稿")
    external.check()
    files.set_input_files({"name": "proof.png", "mimeType": "image/png", "buffer": buf.getvalue()})
    query.fill("旧版")
    versions.select_option(str(v1))
    expect(body).to_have_value("")
    expect(external).not_to_be_checked()
    assert files.evaluate("el => !el.files.length")
    expect(rows).to_have_attribute("data-review-comment", str(old))
    expect(page.locator("#reviewCanvas video")).to_be_visible()
    page.wait_for_function("() => document.querySelector('#reviewCanvas video')?.readyState >= 2")
    draw(page, ".review-transport", "#annotationLayer", "#toggleDraw", output / "team-ink.png" if output else None)
    query.fill("")
    body.fill("团队笔迹")
    versions.select_option(str(v2))
    expect(body).to_have_value("新版草稿")
    expect(external).to_be_checked()
    assert files.evaluate("el => el.files[0]?.name") == "proof.png"
    expect(page.locator("#reviewCanvas video")).to_be_visible()
    expect(page.locator('#annotationLayer polyline[stroke="#1199ee"]')).to_have_count(0)
    versions.select_option(str(v1))
    expect(body).to_have_value("团队笔迹")
    expect(external).not_to_be_checked()
    assert files.evaluate("el => !el.files.length")
    expect(page.locator('#annotationLayer polyline[stroke="#1199ee"]')).to_have_count(1)
    expect(page.locator('#annotationLayer polyline[stroke="#99dd77"]')).to_have_count(1)
    # Let the real POST finish only after the user switches back to the other draft.
    pending = []
    endpoint = f"**/api/assets/{aid}/comments"
    page.route(endpoint, pending.append)
    with page.expect_request(endpoint):
        form.locator("button.primary").click()
    versions.select_option(str(v2))
    with page.expect_response(f"**/api/assets/{aid}"):
        pending.pop().continue_()
    page.unroute(endpoint)
    expect(body).to_have_value("新版草稿")
    expect(external).to_be_checked()
    assert files.evaluate("el => el.files[0]?.name") == "proof.png"
    versions.select_option(str(v1))
    expect(body).to_have_value("")
    expect(rows.filter(has_text="团队笔迹")).to_have_count(1)
    expect(page.locator(".review-transport .review-ink")).to_be_hidden()
    guest = browser.new_page(viewport={"width": 1280, "height": 960})
    guest.on("pageerror", lambda error: errors.append(str(error)))
    guest.goto(base + link["url"])
    guest.wait_for_function("() => document.querySelector('.public-asset-stage video')?.readyState >= 2")
    query = guest.locator("#publicCommentFind input")
    rows = guest.locator("[data-public-review]")
    expect(rows).to_have_count(3)
    query.fill("内部")
    expect(rows).to_have_count(0)
    expect(guest.locator("[data-public-cue]")).to_have_count(0)
    query.fill("alIce")
    expect(rows).to_have_attribute("data-public-review", str(first))
    query.press("Enter")
    guest.wait_for_function("() => Math.abs(document.querySelector('.public-asset-stage video').currentTime-1)<.04")
    expect(guest.locator("[data-public-cue]")).to_have_count(1)
    query.fill("侧")
    guest.locator("#publicCommentStatus").select_option("open")
    guest.locator("#publicCommentSort").select_option("time")
    guest.locator("#publicCommentFind button").last.click()
    expect(guest.locator(".public-comment.linked-comment")).to_have_attribute("data-public-review", str(second))
    guest.set_viewport_size({"width": 390, "height": 844})
    assert guest.locator("#publicReviewTools").evaluate("el => el.scrollWidth <= el.clientWidth+1")
    if output:
        guest.locator("#publicReviewTools").screenshot(path=output / "guest-mobile.png")
    query.fill("")
    draw(guest, ".public-comment-tools", "[data-public-drawing]", "[data-public-draw]",
         output / "guest-ink.png" if output else None)
    form = guest.locator("[data-public-comment-form]")
    form.locator("input[name=guest_name]").fill("访客")
    form.locator("textarea").fill("外部笔迹")
    endpoint = "**/api/public/shares/*/comments"
    guest.route(endpoint, pending.append)
    with guest.expect_request(endpoint):
        form.locator("button.primary").click()
    form.locator("[data-ink=undo]").click()
    pending.pop().continue_()
    guest.unroute(endpoint)
    expect(rows.filter(has_text="外部笔迹")).to_have_count(1)
    expect(form.locator("[data-ink=redo]")).to_be_enabled()
    result = client.get(f"/api/assets/{aid}").raise_for_status().json()
    for label, version, scope in (("团队笔迹", v1, "team"), ("外部笔迹", v2, "external")):
        item, = [c for c in result["comments"] if c["body"] == label]
        assert item["visibility"] == scope and item["version_id"] == version
        assert [stroke["color"] for stroke in item["drawing"]] == ["#1199ee", "#99dd77"]
    assert not any(c["body"] == "新版草稿" for c in result["comments"])
    assert not next(c for c in result["comments"] if c["body"] == "团队笔迹")["attachments"]
    assert not errors, errors
    print(browser.browser_type.name, browser.version, "PASS team/guest queries, cues, navigation, exports, drawing, version drafts and mobile")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--firefox", action="store_true", help="also repeat on Firefox")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with sync_playwright() as pw:
        for engine in [pw.chromium] + ([pw.firefox] if args.firefox else []):
            output = args.output / engine.name if args.output else None
            if output:
                output.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, base, library):
                browser = engine.launch(executable_path=args.chromium if engine.name == "chromium" else None)
                try:
                    verify(client, base, library, browser, output)
                finally:
                    browser.close()
