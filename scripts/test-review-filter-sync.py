"""Exercise scoped review discussions, on-frame annotations and exported records on an isolated service."""
import argparse
import csv
import json
import runpy
import secrets
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def seed(client, library):
    def request(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = request("POST", "/api/auth/bootstrap", json={
        "username": "reviewer", "display_name": "后期制作", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    pid = request("POST", "/api/projects", json={"name": "产品短片"})["id"]
    clip = library / "review.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi",
        "-i", "color=c=0x253548:s=960x540:d=3:r=25",
        "-vf", "drawbox=x=220:y=110:w=520:h=320:c=0x28566b:t=fill,"
               "drawbox=x=280:y=164:w=400:h=214:c=0x158c8c:t=fill",
        "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", str(clip),
    ], check=True)
    file = request("POST", "/api/uploads", headers={"X-Filename": clip.name}, content=clip.read_bytes())["file"]
    asset = request("POST", f"/api/projects/{pid}/assets", json={"title": "封面校对", "file_id": file["id"]})
    aid, v1 = asset["id"], asset["cover_version_id"]
    v2 = request("POST", f"/api/assets/{aid}/versions", json={"file_id": file["id"], "label": "修订版"})["id"]
    comments = f"/api/assets/{aid}/comments"

    def mark(version, text, visibility, start, x, color, resolved=False):
        result = request("POST", comments, json={
            "version_id": version, "body": text, "visibility": visibility, "comment_type": "drawing",
            "time_start": start, "time_end": 2, "x": x, "y": .5,
            "drawing": [{"space": "media", "color": color, "points": [
                {"x": x - .07, "y": .31}, {"x": x + .07, "y": .31}, {"x": x + .07, "y": .69},
            ]}],
        })
        if resolved:
            request("PUT", f"/api/comments/{result['id']}/resolve", json={"resolved": True})
        return result["id"]

    old = mark(v1, "旧版客户意见", "external", .25, .65, "#ccff55")
    private = mark(v2, "仅内部校样标记", "team", .5, .14, "#406daa")
    solved = mark(v2, "已处理的意见", "external", .4, .86, "#ff1111", True)
    first = mark(v2, "左侧留白加大", "external", 1, .34, "#ffaa55")
    second = mark(v2, "右侧边缘对齐", "external", .2, .66, "#44ffdd")
    request("POST", comments, json={"version_id": v2, "parent_id": first, "visibility": "external", "body": "保留边距"})
    request("POST", comments, json={"version_id": v2, "parent_id": private, "visibility": "team", "body": "内部回复"})
    shared = request("POST", comments, json={"body": "跨版本说明", "visibility": "team"})["id"]
    link = request("POST", f"/api/projects/{pid}/shares", json={"asset_id": aid, "name": "外部审阅"})
    return token, pid, aid, v1, v2, old, private, solved, first, second, shared, link


def verify(client, base, library, chrome, output):
    token, pid, aid, v1, v2, old, private, solved, first, second, shared, link = seed(client, library)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width": 1440, "height": 930}, accept_downloads=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base + "/assets/styles.css")
        page.evaluate("""t => { localStorage.setItem('nasAiToken', t);
            localStorage.setItem('nasAiOnboardingDismissed', '1'); }""", token)
        page.goto(base + f"/#project?project={pid}&asset={aid}&version={v2}")
        status = page.locator("#reviewCommentStatus")
        scope = page.locator("#reviewCommentScope")
        sort = page.locator("#reviewCommentSort")
        version = page.locator("#reviewVersionSelect")
        threads = page.locator("#reviewComments > [data-review-comment]")
        video = page.locator("#reviewCanvas video")
        pins = page.locator("#reviewCanvas [data-focus-comment]")
        lines = page.locator("#annotationLayer polyline")
        export = page.locator("#reviewExportForm")

        def seek(t):
            expect(video).to_be_visible()
            video.evaluate("(m, t) => {m.pause();m.currentTime=t}", t)
            page.wait_for_function("""t => {const m=document.querySelector('#reviewCanvas video');
                return m && m.readyState >= 2 && !m.seeking && Math.abs(m.currentTime-t)<.05}""", arg=t)

        def shown(ids):
            expect(threads).to_have_count(len(ids))
            assert threads.evaluate_all("items=>items.map(i=>Number(i.dataset.reviewComment))") == ids

        def marks(ids, colors):
            expect(pins).to_have_count(len(ids))
            expect(lines).to_have_count(len(ids))
            assert sorted(pins.evaluate_all("items=>items.map(i=>Number(i.dataset.focusComment))")) == sorted(ids)
            assert sorted(lines.evaluate_all("items=>items.map(i=>i.getAttribute('stroke'))")) == sorted(colors)

        def open_export():
            page.locator("#exportFilteredReview").click()
            for key, control in (("scope", scope), ("status", status), ("sort", sort)):
                expect(export.locator(f"[name={key}]")).to_have_value(control.input_value())

        def download(fmt):
            open_export()
            export.locator("[name=format]").select_option(fmt)
            with page.expect_download() as event:
                export.get_by_role("button", name="导出", exact=True).click()
            return event.value.path()

        expect(version).to_have_value(str(v2))
        seek(1.4)
        shown([shared, second, solved, private, first])
        marks([private, solved, first, second], ["#406daa", "#ff1111", "#ffaa55", "#44ffdd"])
        status.select_option("open")
        scope.select_option("external")
        sort.select_option("oldest")
        shown([first, second])
        expect(threads.first).to_contain_text("保留边距")
        marks([first, second], ["#ffaa55", "#44ffdd"])
        page.locator(f"#reviewCanvas [data-focus-comment='{first}']").click()
        expect(status).to_have_value("open")
        expect(scope).to_have_value("external")
        seek(1.4)
        marks([first, second], ["#ffaa55", "#44ffdd"])
        if output:
            page.mouse.move(1150, 120)
            page.wait_for_function("document.querySelector('#reviewCanvas video').readyState === 4")
            page.wait_for_timeout(800)  # Let the native seek indicator fade before saving the screenshot.
            page.locator("#assetReviewModal").screenshot(path=output / "review.png")
        open_export()
        export.locator("[name=scope]").select_option("team")
        page.keyboard.press("Escape")
        with download("csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        assert [row["意见"].splitlines()[0] for row in rows] == ["左侧留白加大", "右侧边缘对齐"]
        assert "保留边距" in rows[0]["意见"] and all(row["版本"] == "2" for row in rows)
        sort.select_option("newest")
        shown([second, first])
        open_export()
        export.locator("#copyReviewPrompt").click()
        prompt = export.locator("#reviewPromptText")
        expect(prompt).to_be_visible()
        text = prompt.input_value()
        assert "仅内部校样标记" not in text and "内部回复" not in text
        records = json.loads(text[text.index("{"):])["审阅记录"]
        assert [row["评论编号"] for row in records] == [second, first]
        assert "保留边距" in records[1]["意见及同范围讨论"]
        export.locator("[name=scope]").select_option("team")
        expect(prompt).to_be_hidden()
        expect(prompt).to_have_value("")
        # Do not copy a delayed internal response after the user switches to external feedback.
        pending = []
        prompt_route = "**/review-export?format=prompt*"
        page.route(prompt_route, lambda route: pending.append(route))
        with page.expect_request(prompt_route):
            export.locator("#copyReviewPrompt").click()
        export.locator("[name=scope]").select_option("external")
        pending[0].continue_()
        expect(export.locator("#copyReviewPrompt")).to_be_enabled()
        expect(prompt).to_be_hidden()
        expect(prompt).to_have_value("")
        expect(export.locator("#reviewPromptStatus")).to_be_empty()
        page.unroute(prompt_route)
        page.keyboard.press("Escape")
        edl = download("edl").read_text(encoding="utf-8-sig")
        assert edl.index("右侧边缘对齐") < edl.index("左侧留白加大")
        assert "仅内部校样标记" not in edl and "已处理的意见" not in edl and "旧版客户意见" not in edl
        seek(.6)
        marks([second], ["#44ffdd"])
        seek(2.4)
        marks([], [])
        seek(1.4)
        status.select_option("resolved")
        shown([solved])
        marks([solved], ["#ff1111"])
        scope.select_option("team")
        shown([])
        marks([], [])
        status.select_option("open")
        shown([shared, private])
        marks([private], ["#406daa"])
        scope.select_option("external")
        if output:
            page.set_viewport_size({"width": 390, "height": 844})
            filters = page.locator(".review-comment-filters")
            assert filters.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            filters.screenshot(path=output / "mobile.png")
            page.set_viewport_size({"width": 1440, "height": 930})
        held = []
        ticket = f"**/api/asset-versions/{v1}/ticket?variant=best*"
        page.route(ticket, lambda route: held.append(route))
        with page.expect_request(ticket):
            version.select_option(str(v1))
        shown([old])
        expect(page.locator("#reviewCanvas .viewer-loading")).to_be_visible()
        assert len(held) == 1
        held[0].continue_()
        seek(1.4)
        marks([old], ["#ccff55"])
        with download("csv").open(encoding="utf-8-sig", newline="") as stream:
            row, = csv.DictReader(stream)
        assert row["意见"] == "旧版客户意见" and row["版本"] == "1"
        page.locator(f"[data-resolve-comment='{old}']").click()
        shown([])
        marks([], [])
        status.select_option("resolved")
        shown([old])
        marks([old], ["#ccff55"])
        page.goto(base + f"/#project?project={pid}&asset={aid}&version={v2}&comment={private}")
        expect(page.locator(f"[data-review-comment='{private}'].linked-comment")).to_be_visible()
        expect(scope).to_have_value("all")
        expect(status).to_have_value("all")
        guest = browser.new_page()
        guest.goto(base + link["url"])
        expect(guest.locator("#publicAssets")).to_contain_text("左侧留白加大")
        expect(guest.locator("#publicAssets")).not_to_contain_text("仅内部校样标记")
        report = {"chromium": browser.version, "versions": 2, "visibility": ["all", "external", "team"],
                  "statuses": ["all", "open", "resolved"], "sort": ["oldest", "newest", "time"],
                  "exports": ["csv", "prompt", "edl"], "pin_and_drawing": True,
                  "version_switch_delayed": True, "stale_prompt_ignored": True,
                  "deep_link": True, "guest": True}
        assert not errors, errors
        if output:
            (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")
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
    print("Review scope, status, versions, on-frame annotations and matching CSV, prompt and EDL verified")
