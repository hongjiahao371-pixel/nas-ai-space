"""Real account, folder selection, scanner and search in temporary loopback services.

Requires Playwright, FFmpeg and app dependencies. Run from the repository:
  python scripts/test-first-use.py [--chromium /path/to/chrome | --firefox] [--output DIR]
"""
import argparse
import runpy
import shutil
import socket
import threading
from http.server import ThreadingHTTPServer
import secrets
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def capture(page, name):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
    if args.output:
        args.output.mkdir(exist_ok=True, parents=True)
        page.screenshot(path=args.output / (name + ".png"), full_page=True, animations="disabled")


def installer(browser):
    """Run the real wizard through config generation only. Never start containers."""
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp).resolve()
        scripts = dest / "install" / "scripts"
        scripts.mkdir(parents=True)
        for file in ("nas-ai", "setup-web.py", "setup.html", "manage.py", "media_cache.py"):
            shutil.copy2(Path(__file__).with_name(file), scripts)
        module = runpy.run_path(str(scripts / "setup-web.py"))
        disk = dest / "volume"
        chosen = disk / "客户 $2026" / "拍摄 $A"
        chosen.mkdir(parents=True)
        for idx in range(102):
            (disk / f"Archive-{idx:03}").mkdir()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]

        class SetupOnly(module["Wizard"]):
            def execute(self, commands):
                assert [c[0] for c in commands] == ["setup", "start"]
                super().execute([commands[0]])

        wizard = SetupOnly([disk])
        with ThreadingHTTPServer(("127.0.0.1", 0), module["handler_for"](wizard)) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            page = browser.new_page(viewport={"width": 1250, "height": 970})
            try:
                page.goto(f"http://127.0.0.1:{server.server_port}/#{wizard.token}")
                loc = page.locator
                expect(loc("#begin")).to_be_disabled()
                expect(loc("#choose")).to_be_disabled()
                loc("#folders button").click()
                expect(loc("#folders button")).to_have_count(100)
                loc("#more").click()
                expect(loc("#folders button")).to_have_count(103)
                loc("#folderSearch").fill("客户")
                loc("#folderSearch").press("Enter")
                expect(loc("#folders button")).to_have_count(1)
                expect(loc("#folders button")).to_have_text("客户 $2026")
                capture(page, "00-install-filter")
                loc("#folders button").click()
                loc("#choose").click()
                expect(loc("#begin")).to_be_enabled()
                expect(loc("#folderBrowser")).to_be_hidden()
                loc("#changeFolder").click()
                expect(loc("#folderBrowser")).to_be_visible()
                loc("#folders button").click()
                expect(loc("#library")).to_have_value("")
                expect(loc("#begin")).to_be_disabled()
                loc("#choose").click()
                expect(loc("#chosen")).to_contain_text("拍摄 $A")
                if wizard.recommendation:
                    expect(loc("#installOptions")).not_to_have_attribute("open", "")
                    expect(loc("#plan")).to_contain_text("推荐")
                capture(page, "00-install")
                page.set_viewport_size({"width": 390, "height": 844})
                capture(page, "00-install-mobile")
                page.set_viewport_size({"width": 1250, "height": 970})
                if not loc("#port").is_visible():
                    loc("#installOptions summary").click()
                loc("#port").fill("0")
                expect(loc("#begin")).to_be_disabled()
                expect(loc("#portError")).to_contain_text("1024")
                loc("#port").fill(str(port))
                loc("#mode").select_option("text")
                expect(loc("#modeHint")).to_contain_text("暂不开启以图搜图")
                expect(loc("#plan")).to_contain_text("轻量文字检索")
                expect(loc("#modelImport")).to_be_hidden()
                expect(loc("#modeHint")).to_contain_text(str(port))
                loc("#begin").click()
                expect(loc("#maintenance")).to_be_visible(timeout=16000)
                cfg = module["manage"].configuration()
                assert cfg["NAS_LIBRARY_PATH"] == str(chosen)
                assert cfg["NAS_AI_LIBRARY_LABEL"] == chosen.name
                assert cfg["NAS_AI_PORT"] == str(port)
                assert cfg["NAS_AI_SEARCH_MODE"] == "text"
                print("PASS installer")
            finally:
                page.close()
                server.shutdown()
                thread.join()


def bootstrap(page, base):
    page.goto(base)
    form = page.locator("#bootstrapForm")
    form.locator("[name=username]").fill("studio")
    assert form.locator("input").count() == 3
    password = secrets.token_urlsafe(20)
    for key in ("password", "password_confirm"):
        form.locator(f"[name={key}]").fill(password)
    form.locator("button.primary").click()
    expect(page.locator("#onboardingPanel")).to_be_visible()


def exercise(browser, scenario):
    with tempfile.TemporaryDirectory() as work, private_app(
        Path(work), extra_env={"NAS_AI_LIBRARY_LABEL": "工作素材"}
    ) as (_, base, root):
        (root / "A" / "children").mkdir(parents=True)
        (root / "A" / "children" / "sunset.txt").write_text("sunset")
        (root / "B").mkdir()
        (root / "B" / "beach.txt").write_text("winter")
        (root / "Empty").mkdir()
        if scenario == "many":
            for idx in range(102):
                (root / f"Catalog-{idx:03}").mkdir()
            for suffix in ["A", "B"]:
                (root / f"项目-{suffix}").mkdir()
                (root / f"项目-{suffix}" / f"target-{suffix}.txt").write_text("included")
        p = browser.new_page(viewport={"width": 1360, "height": 900})
        try:
            errors, posts = [], []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.on("request", lambda r: posts.append(urlsplit(r.url).path) if r.method in ("POST", "PUT") else None)
            loc = p.locator
            if scenario == "resume":
                p.route("**/api/libraries/folders?*", lambda r: r.fulfill(json={"folders": []}), times=1)
            bootstrap(p, base)
            if scenario == "resume":
                expect(loc("#onboardingPanel")).to_contain_text("还没有可读取")
                loc('[data-pick=check]').click()
            expect(loc(".source-root")).to_contain_text("工作素材")
            expect(loc(".hero-search")).to_be_hidden()
            assert "/api/libraries" not in posts
            save = loc("[data-pick=save]")
            if scenario == "multi":
                capture(p, "01-confirm")
                p.set_viewport_size({"width": 390, "height": 844})
                capture(p, "02-mobile")
                loc("[data-pick=partial]").click()
                expect(save).to_be_disabled()
                loc('[data-pick=expand-1]').click()
                loc("label").filter(has_text="children").locator("[data-folder]").check()
                loc('[data-folder="1"]').check()
                expect(loc('[data-folder="2"]')).to_be_disabled()
                expect(loc("[data-rename]")).to_have_count(1)
                loc('[data-pick=untag-0]').click()
                expect(save).to_be_disabled()
                loc('[data-folder="1"]').check()
                loc('[data-pick=edit]').click()
                loc("[data-rename]").fill("图文")
                loc('.source-row label').filter(has_text="B").locator("input").check()
                expect(loc("[data-rename]").first).to_have_value("图文")
                capture(p, "03-mobile-edit")
                loc('[data-pick=edit]').click()
                expect(loc(".source-tags")).to_contain_text("图文")
                capture(p, "03-mobile-multi")
                p.set_viewport_size({"width": 1360, "height": 900})
                capture(p, "04-multi")
                save.click()
                expect(loc("#libraryResults")).to_contain_text("sunset.txt", timeout=15000)
                expect(loc("#libraryResults")).to_contain_text("beach.txt", timeout=15000)
                expect(loc("#libraryResults")).not_to_contain_text("tone.wma")
                assert posts.count("/api/libraries") == 2
                assert len([x for x in posts if x.endswith("/discover")]) == 2
                assert "/api/index" not in posts and "/api/index/policy" not in posts
                loc('#sourceStatus [data-source-action=ai]').click()
                loc('#sourceAiForm [value=night]').check()
                loc('#sourceAiForm [data-close]').click()
                assert "/api/index/policy" not in posts
                expect(loc("#sourceStatus")).not_to_contain_text("扫描", timeout=12000)
                expect(loc("#sourceStatus")).to_contain_text("文件名可搜索")
                capture(p, "05-library")
                loc('#sourceStatus [data-source-action=ai]').click()
                ai = loc("#sourceAiForm")
                ai.locator("[value=night]").check()
                selection = ai.locator("select").input_value()
                ai.locator("button.primary").click()
                with p.expect_response(base + "/api/index/policy") as saved:
                    loc("#dialogConfirm").click()
                policy = saved.value.json()
                assert policy["enabled"] and policy["library_id"] == int(selection)
                assert policy["start_hour"] == 0 and policy["end_hour"] == 7
                loc('#sourceStatus [data-source-action=ai]').click()
                ai.locator("[value=night]").check()
                ai.locator("button.primary").click()
                expect(loc("#sourceAiHint")).to_contain_text("已保留原设置")
                assert posts.count("/api/index/policy") == 1
                expect(loc("#sourceStatus")).not_to_contain_text("文件名可搜索")
                ai.locator("[data-close]").click()
                loc('#sourceStatus [data-source-action=add]').click()
                expect(loc('[data-folder="0"]')).to_be_disabled()
                loc("[data-pick=expand-0]").click()
                expect(loc('[data-folder="1"]')).to_be_disabled()
                loc('[data-pick=cancel]').click()
                p.goto(base + "/#home")
                expect(loc("#dailyFiles")).to_contain_text("sunset.txt")
                expect(loc("#onboardingPanel")).to_be_hidden()
                loc("#dailyFiles .daily-row").filter(has_text="sunset.txt").click()
                expect(loc("#fileModal")).to_be_visible()
                expect(loc("#fileModal")).to_contain_text("sunset.txt")
                p.keyboard.press("Escape")
                expect(loc("#fileModal")).to_be_hidden()
                capture(p, "06-workbench")
                p.set_viewport_size({"width": 390, "height": 844})
                capture(p, "07-workbench-mobile")
                p.set_viewport_size({"width": 1360, "height": 900})
                for query, result in (("neverfoundxyz", "没有找到相关内容"), ("sunset", "sunset.txt")):
                    field = loc("[data-search-form]:visible input[name=q]")
                    field.fill(query)
                    field.press("Enter")
                    expect(loc("#searchResults")).to_contain_text(result, timeout=10000)
                p.goto(base + "/#home")
                p.reload()
                expect(loc("#dailyFiles")).to_contain_text("beach.txt")
                expect(loc("#onboardingPanel")).to_be_hidden()
                assert posts.count("/api/libraries") == 2
            elif scenario == "many":
                p.set_viewport_size({"width": 320, "height": 700})
                loc("[data-pick=partial]").click()
                expect(loc('[data-pick=more-0]')).to_be_visible()
                loc('[data-folder="1"]').check()
                term=loc('[data-find-folder="0"]')
                term.fill("项目-")
                p.route("**/api/libraries/folders?*q=*", lambda r: r.fulfill(
                    status=503, json={"detail": "目录暂时无法读取"}), times=1)
                term.press("Enter")
                expect(loc('[data-pick=retry-0]')).to_be_visible()
                loc('[data-pick=retry-0]').click()
                expect(loc('[data-pick=batch-0]')).to_contain_text("2 个")
                term.fill("新的关键词")
                expect(loc('[data-pick=batch-0]')).to_be_disabled()
                term.fill("项目-")
                loc('[data-pick=batch-0]').click()
                expect(loc(".source-tags button")).to_have_count(3)
                loc('[data-pick=untag-0]').click()
                expect(loc(".source-tags button")).to_have_count(2)
                capture(p, "10-many-mobile")
                p.set_viewport_size({"width": 1360, "height": 900})
                loc('[data-pick=clear-0]').click()
                expect(loc('[data-pick=more-0]')).to_be_visible()
                loc('[data-pick=more-0]').click()
                expect(loc('.source-row input:checked')).to_have_count(2)
                loc('[data-pick=edit]').click()
                loc('[data-rename="0"]').fill(" ")
                save.click()
                expect(loc(".source-message")).to_contain_text("请填写显示名称")
                expect(loc('[data-rename="0"]')).to_be_focused()
                loc('[data-rename="0"]').fill("目标 A")
                loc('[data-pick=edit]').click()
                expect(loc(".source-message")).to_have_text("")
                loc(".source-tree").evaluate("el => el.scrollTop=0")
                p.evaluate("window.scrollTo(0,0)")
                capture(p, "11-many-desktop")
                save.click()
                expect(loc("#libraryResults")).to_contain_text("target-A.txt", timeout=15000)
                expect(loc("#libraryResults")).to_contain_text("target-B.txt", timeout=15000)
                expect(loc("#libraryResults")).not_to_contain_text("tone.wma")
                assert posts.count("/api/libraries") == 2
                assert len([x for x in posts if x.endswith("/discover")]) == 2
            elif scenario == "refresh":
                def disconnect(route):
                    if route.request.method == "GET":
                        return route.fulfill(status=503, json={"detail": "暂时无法刷新"})
                    return route.continue_()

                p.route("**/api/libraries", disconnect)
                save.click()
                expect(loc("[data-pick=reload]")).to_be_visible()
                expect(save).to_have_count(0)
                p.unroute("**/api/libraries", disconnect)
                loc("[data-pick=reload]").click()
                expect(loc("#libraryResults")).to_contain_text("sunset.txt", timeout=12000)
                assert posts.count("/api/libraries") == 1
            elif scenario == "partial":
                loc("[data-pick=partial]").click()
                loc('[data-folder="1"]').check()
                loc('[data-folder="2"]').check()

                def unavailable(route):
                    if route.request.method == "POST" and route.request.post_data_json["name"] == "B":
                        return route.fulfill(status=503, json={"detail": "暂时无法添加"})
                    return route.continue_()

                p.route("**/api/libraries", unavailable)
                save.click()
                expect(loc(".source-message")).to_contain_text("暂时无法添加")
                expect(loc("[data-rename]")).to_have_count(1)
                expect(loc("[data-rename]")).to_have_value("B")
                expect(save).to_contain_text("重试添加")
                expect(loc("[data-pick=done]")).to_be_visible()
                p.unroute("**/api/libraries", unavailable)
                save.click()
                expect(loc("#libraryResults")).to_contain_text("sunset.txt", timeout=12000)
                expect(loc("#libraryResults")).to_contain_text("beach.txt", timeout=12000)
                assert posts.count("/api/libraries") == 3
                assert len([x for x in posts if x.endswith("/discover")]) == 2
            elif scenario == "resume":
                loc("[data-pick=cancel]").click()
                p.reload()
                loc("#dailyFiles [data-source-action=add]").click()
                expect(save).to_be_disabled()
                loc("[data-pick=expand-0]").click()
                loc('.source-row label').filter(has_text="Empty").locator("input").check()
                save.click()
                expect(loc("#sourceStatus")).to_contain_text("暂未发现文件", timeout=12000)
                capture(p, "08-empty")
                (root / "Empty" / "next.txt").write_text("new")
                loc("#sourceStatus [data-source-action^='scan-']").click()
                expect(loc("#libraryResults")).to_contain_text("next.txt", timeout=12000)
                assert posts.count("/api/libraries") == 1
                loc("#libraryCriteria summary").click()
                fmt = loc("#libraryCriteria [data-media-field=file_extensions]")
                fmt.fill("jpg")
                fmt.press("Tab")
                expect(loc("#libraryResults")).not_to_contain_text("next.txt")
                loc("#sourceStatus [data-source-action=add]").click()
                loc("[data-pick=expand-0]").click()
                loc(".source-row label").filter(has_text="B").locator("input").check()
                save.click()
                expect(fmt).to_have_value("")
                expect(loc("#libraryResults")).to_contain_text("beach.txt", timeout=15000)
                assert posts.count("/api/libraries") == 2
            else:
                p.route("**/api/libraries/*/discover", lambda r: r.fulfill(
                    status=503, json={"detail": "测试任务队列暂不可用"}), times=1)
                save.click()
                retry = loc("#sourceStatus [data-source-action^='scan-']")
                expect(retry).to_have_text("重试扫描")
                p.reload()
                expect(retry).to_be_visible()
                capture(p, "09-retry")
                retry.click()
                expect(loc("#libraryResults")).to_contain_text("tone.wma", timeout=12000)
                expect(loc("#libraryResults")).to_contain_text("sunset.txt")
                assert posts.count("/api/libraries") == 1
                assert len([x for x in posts if x.endswith("/discover")]) == 2
            assert not errors, errors
            print("PASS", scenario)
        except Exception:
            print(errors, posts, p.url)
            if args.output:
                args.output.mkdir(exist_ok=True, parents=True)
                p.screenshot(path=args.output / "debug.png")
            raise
        finally:
            p.context.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with sync_playwright() as pw:
        engine = pw.firefox.launch() if args.firefox else pw.chromium.launch(executable_path=args.chromium)
        try:
            installer(engine)
            for case in ("multi", "resume", "retry", "partial", "refresh", "many"):
                exercise(engine, case)
        finally:
            engine.close()
