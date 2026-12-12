"""Print selected discussions to A4 and verify the real Chromium PDF on an isolated server."""
import argparse
import io
import json
import runpy
import secrets
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright
from pypdf import PdfReader


def verify(client, base, library, chrome, output):
    seed = runpy.run_path(str(Path(__file__).with_name("test-review-filter-sync.py")))["seed"]
    token, pid, aid, v1, v2, _, _, _, first, _, _, link = seed(client, library)
    comments = f"/api/assets/{aid}/comments"
    endpoint = f"/api/projects/{pid}/review-export?format=print"
    client.post(comments, json={"version_id": v2, "parent_id": first, "visibility": "external",
                               "body": "字幕保留 <Logo> 和 A & B 的原文"}).raise_for_status()
    password = secrets.token_urlsafe(24)
    client.post("/api/users", json={"username": "outsider", "display_name": "其他项目",
                                    "role": "member", "password": password}).raise_for_status()
    outsider = client.post("/api/auth/login", json={"username": "outsider", "password": password}).json()["token"]
    client.cookies.clear()
    assert client.get(endpoint, headers={"Authorization": "Bearer " + outsider}).status_code == 404

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width": 1360, "height": 950})
        assert page.request.get(base + endpoint).status == 401
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base + "/assets/styles.css")
        page.evaluate("""t => {localStorage.setItem('nasAiToken',t);
            localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
        page.goto(base + f"/#project?project={pid}&asset={aid}&version={v2}")
        expect(page.locator("#reviewVersionSelect")).to_have_value(str(v2))
        form = page.locator("#reviewExportForm")
        preview = form.locator("#previewReviewPrint")
        modal = page.locator("#reviewPrintModal")
        sheet = modal.locator("#reviewPrintSheet")
        entries = sheet.locator("article")
        print_button = modal.locator("#printReviewSheet")
        pattern = "**/review-export?format=print*"
        pages = {}

        def open_sheet(count):
            with page.expect_response(pattern) as event:
                preview.click()
            response = event.value
            assert response.ok and response.headers["cache-control"] == "no-store"
            assert all(key not in response.text() for key in
                       ("source_file_id", "attachments_json", "drawing_json", link["token"], token, str(library)))
            expect(modal).to_be_visible()
            expect(entries).to_have_count(count)
            assert len(response.json()["items"]) == count
            return parse_qs(urlsplit(response.url).query)

        def back():
            modal.get_by_role("button", name="返回筛选").click()
            expect(modal).to_be_hidden()
            expect(sheet).to_be_empty()
            expect(form).to_be_visible()

        def print_pdf(name, include, exclude):
            page.emulate_media(media="print")
            expect(page.locator("body > *:visible")).to_have_count(1)
            expect(modal).to_be_visible()
            expect(print_button).to_be_hidden()
            assert sheet.evaluate("el => el.clientWidth >= .98 * document.body.clientWidth")
            pdf = page.pdf(format="A4", margin={side: "15mm" for side in ("top", "right", "bottom", "left")})
            page.emulate_media(media="null")
            if output:
                (output / (name + ".pdf")).write_bytes(pdf)
            reader = PdfReader(io.BytesIO(pdf))
            pages[name] = len(reader.pages)
            # Chromium PDF extraction can map CJK glyphs to radicals (macOS)
            # or the alternate 戶 code point (Noto CJK). Keep the DOM check exact.
            parts = ["".join(unicodedata.normalize("NFKC", p.extract_text()).split()) for p in reader.pages]
            assert all(parts), "blank printed page"
            text = "".join(parts).translate(str.maketrans("⻅⻬戶", "见齐户"))
            for expected in ("产品短片", "审阅单", *include):
                assert expected in text, (expected, text[:700])
            for hidden in ("打印预览", "返回筛选", "复制修改提示词", "导出审阅", "项目工作区", *exclude):
                assert hidden not in text, (hidden, text[:700])
            return text

        page.locator("#reviewCommentScope").select_option("external")
        page.locator("#reviewCommentStatus").select_option("open")
        page.locator("#reviewCommentSort").select_option("oldest")
        page.locator("#exportFilteredReview").click()
        if output:
            page.screenshot(path=output / "export.png")
        query = open_sheet(2)
        assert query == {"format": ["print"], "asset_id": [str(aid)], "version_id": [str(v2)],
                         "scope": ["external"], "status": ["open"], "sort": ["oldest"]}
        expect(sheet.locator("logo")).to_have_count(0)
        expect(entries.first).to_contain_text("字幕保留 <Logo> 和 A & B 的原文")
        expect(entries.first.locator("time")).to_have_text("0:01.000 – 0:02.000")
        expect(entries.last).to_contain_text("右侧边缘对齐")
        if output:
            page.screenshot(path=output / "external.png")
        page.set_viewport_size({"width": 390, "height": 844})
        for el in (modal, modal.locator(".modal-card"), sheet):
            assert el.evaluate("el => el.scrollWidth <= el.clientWidth")
        expect(print_button).to_be_in_viewport()
        if output:
            page.screenshot(path=output / "mobile.png")
        page.set_viewport_size({"width": 1360, "height": 950})
        external = print_pdf("external", ("左侧留白加大", "保留边距", "右侧边缘对齐", "对外可见", "V2"),
                             ("仅内部校样标记", "内部回复", "跨版本说明", "旧版客户意见", "已处理的意见", "V1"))
        assert external.index("左侧留白加大") < external.index("保留边距") < external.index("右侧边缘对齐")
        back()

        scope = form.locator("[name=scope]")
        status = form.locator("[name=status]")
        # A delayed internal response must not open a preview after switching to external feedback.
        scope.select_option("team")
        pending = []
        page.route(pattern, lambda route: pending.append(route))
        with page.expect_request(pattern):
            preview.click()
        scope.select_option("external")
        pending[0].continue_()
        expect(preview).to_be_enabled()
        expect(modal).to_be_hidden()
        expect(sheet).to_be_empty()
        page.unroute(pattern)
        scope.select_option("team")
        form.locator("[name=sort]").select_option("newest")
        open_sheet(2)
        private = print_pdf("team", ("仅内部校样标记", "内部回复", "跨版本说明", "团队内部", "请勿直接对外分发"),
                            ("左侧留白加大", "保留边距", "旧版客户意见", "已处理的意见"))
        assert private.index("跨版本说明") < private.index("仅内部校样标记")
        back()
        status.select_option("resolved")
        open_sheet(0)
        expect(print_button).to_be_disabled()
        expect(sheet).to_contain_text("当前筛选没有审阅意见")
        page.keyboard.press("Escape")
        expect(sheet).to_be_empty()
        scope.select_option("external")
        open_sheet(1)
        print_pdf("resolved", ("已处理的意见", "已解决"), ("左侧留白加大", "内部回复", "旧版客户意见"))
        back()
        page.keyboard.press("Escape")
        page.locator("#reviewVersionSelect").select_option(str(v1))
        page.locator("#exportFilteredReview").click()
        assert open_sheet(1)["version_id"] == [str(v1)]
        expect(entries.first).to_contain_text("旧版客户意见")
        print_pdf("previous", ("V1", "旧版客户意见"), ("V2", "左侧留白加大", "内部回复", "已处理的意见"))
        page.goto(base + "/#projects")
        expect(form).to_be_hidden()
        expect(modal).to_be_hidden()
        expect(sheet).to_be_empty()
        assert not page.locator("html").evaluate("el=>el.classList.contains('printing-review')")

        # Project-level printing includes all versions and must flow past one page without truncation.
        labels = [f"CUT-{i:02d}" for i in range(1, 17)]
        for label in labels:
            client.post(comments, json={"version_id": v2, "body": label + " 调整字幕位置，保持左右留白。",
                                        "visibility": "external"}).raise_for_status()
        page.goto(base + f"/#project?project={pid}")
        page.locator("#exportReviewFormats").click()
        scope.select_option("external")
        assert "asset_id" not in open_sheet(4 + len(labels))
        project = print_pdf("project", ("旧版客户意见", "已处理的意见", "V1", "V2", *labels),
                            ("内部回复", "跨版本说明", "仅内部校样标记"))
        assert pages["project"] > 1 and all(project.count(label) == 1 for label in labels)
        # Chromium can keep the native print preview open; don't start a second print job after this.
        page.evaluate("window.addEventListener('beforeprint', () => {window.printStarted = true}, {once:true})")
        print_button.click()
        page.wait_for_function("window.printStarted === true", timeout=4000)
        assert not errors, errors
        report = {"chromium": browser.version, "beforeprint": True, "pdf_pages": pages, "viewport_width": 390,
                  "stale_response_ignored": True, "unassigned_denied": True, "anonymous_denied": True}
        if output:
            (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report))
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
