"""Verify votes across pages, per-item drill-down and export with an isolated server."""
import argparse
import io
from pathlib import Path
import runpy
import secrets
import tempfile
import zipfile

from PIL import Image
from playwright.sync_api import expect, sync_playwright


private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def seed(client):
    def post(path, **data):
        response = client.post(path, json=data)
        response.raise_for_status()
        return response.json()

    token = post("/api/auth/bootstrap", username="owner", display_name="交付经理",
                 password=secrets.token_urlsafe(24))["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = post("/api/projects", name="摄影棚选片")["id"]
    root = f"/api/projects/{project}"
    image = io.BytesIO()
    Image.new("RGB", (320, 200), "#225588").save(image, "PNG")
    file_id = client.post("/api/uploads", headers={"X-Filename":"product.png"}, content=image.getvalue()).json()["file"]["id"]
    assets = [post(root + "/assets", file_id=file_id, title=f"春季画册 · {i:02d}") for i in range(1, 23)]
    link = post(root + "/shares", name="首轮选片", can_download=False,
                editable_fields=["rating"], visible_fields=["rating"])
    for i, asset in enumerate(assets):
        for reviewer, rating in [("a", 5), ("b", 4 if i < 20 else 3)]:
            res = client.patch(f"/api/public/shares/{link['token']}/assets/{asset['id']}",
                               json={"reviewer_key": reviewer*64, "rating":rating, "reviewer_name":"小林"})
            res.raise_for_status()
    return token, link["id"], project, assets


def exercise(browser, name, base, output, token, sid, project, assets):
    page = browser.new_page(viewport={"width":1270, "height":940})
    page.set_default_timeout(14000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base + "/assets/styles.css")
    page.evaluate("""t=>{localStorage.setItem('nasAiToken', t);
                     localStorage.setItem('nasAiOnboardingDismissed', '1')}""", token)
    page.goto(base + "/#deliveries")
    page.locator(f'[data-delivery-id="{sid}"] [data-delivery-settings]').click()
    page.locator("#toggleSelections").click()
    panel = page.locator("#deliverySelections")
    rows = panel.locator("#selectionRows")
    info = panel.locator("#selectionInfo")
    expect(info).to_contain_text("/ 44")
    panel.locator("#selectionMode").select_option("asset")
    expect(info).to_have_text("1–20 / 22 项素材")
    expect(rows.locator(":scope > div").first).to_contain_text("均分 4.5 · 2 票")
    panel.locator("#selectionNext").click()
    expect(info).to_have_text("21–22 / 22 项素材")
    expect(rows).to_contain_text("5 星 × 1 · 3 星 × 1")
    if output:
        panel.screenshot(path=output / f"{name}-summary.png")
    asset = assets[20]
    with page.expect_popup() as tab:
        rows.get_by_role("link").first.click()
    opened = tab.value
    expect(opened.locator("#reviewAssetTitle")).to_have_text(asset["title"], timeout=15000)
    assert f"#project?project={project}&asset={asset['id']}" in opened.url
    opened.close()
    panel.locator("[data-inspect-votes]").first.click()
    expect(info).to_have_text("1–2 / 2 条评分")
    expect(rows).to_contain_text("小林")
    expect(rows).not_to_contain_text("春季画册 · 22")
    panel.locator("#selectionRating").select_option("5-5")
    expect(info).to_have_text("1–1 / 1 条评分")
    panel.locator("#selectionBack").click()
    expect(info).to_have_text("21–22 / 22 项素材")
    panel.locator("#selectionAverage").select_option("4.5")
    expect(info).to_have_text("1–20 / 20 项素材")
    panel.locator("#selectionVotes").fill("3")
    expect(info).to_have_text("没有符合条件的素材")
    panel.locator("#selectionVotes").fill("0")
    expect(info).to_contain_text("整数票数")
    expect(panel.locator("#exportSelections")).to_be_disabled()
    panel.locator("#selectionVotes").fill("2")
    expect(info).to_have_text("1–20 / 20 项素材")
    with page.expect_download() as export:
        panel.locator("#exportSelections").click()
    with zipfile.ZipFile(export.value.path()) as xls:
        assert xls.read("xl/worksheets/sheet1.xml").count(b"<row ") == 21
        labels = xls.read("xl/sharedStrings.xml").decode()
        assert assets[19]["title"] in labels and assets[20]["title"] not in labels and "小林" not in labels
    panel.locator("#selectionAverage").select_option("0")
    expect(info).to_have_text("1–20 / 22 项素材")
    with page.expect_download() as export:
        panel.locator("#exportSelections").click()
    with zipfile.ZipFile(export.value.path()) as xls:
        assert xls.read("xl/worksheets/sheet1.xml").count(b"<row ") == 23
    page.set_viewport_size({"width":390, "height":860})
    panel.locator("#selectionNext").click()
    expect(info).to_have_text("21–22 / 22 项素材")
    assert panel.evaluate("p=>p.scrollWidth<=p.clientWidth && p.parentElement.scrollWidth<=p.parentElement.clientWidth")
    if output:
        panel.screenshot(path=output / f"{name}-mobile.png")
    assert not errors, errors
    print(name, "PASS 44 votes, 22 assets, detail and return, member link, thresholds, both exports, 390 px")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work, private_app(Path(work)) as (client, base, _):
        data = seed(client)
        with sync_playwright() as pw:
            for engine in ["chromium"] + (["firefox"] if args.firefox else []):
                browser = pw.firefox.launch() if engine == "firefox" else pw.chromium.launch(executable_path=args.chromium)
                try:
                    exercise(browser, engine, base, args.output, *data)
                finally:
                    browser.close()
