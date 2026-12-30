"""Check sign-in, status, responsive layouts and linked actions in a temporary NAS AI Space.

python scripts/test-ui-consistency.py [--chromium /path/to/chrome] [--output screenshots]
"""
import argparse
from pathlib import Path
import runpy
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

nav = runpy.run_path(str(Path(__file__).with_name("test-daily-navigation.py")))


def seed(api, folder):
    owner, _, _, _, passwords = nav["fixtures"](api, folder)
    api.cookies.clear()
    api.headers["Authorization"] = "Bearer " + owner
    source = next(item for item in api.get("/api/libraries").json()
                  if Path(item["path"]).resolve() == folder.resolve())
    (folder / "制作清单.txt").write_text("拍摄与交付", encoding="utf-8")
    api.post(f"/api/libraries/{source['id']}/discover", json={}).raise_for_status()
    for _ in range(100):
        items = api.get("/api/files").raise_for_status().json()["items"]
        if {f["kind"] for f in items} >= {"document", "audio"}:
            return passwords["owner"]
        time.sleep(.1)
    raise AssertionError("Discovery did not finish")


def check(page, base, password, output):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(7000)
    get = page.locator

    def visit(view):
        page.evaluate("v => { location.hash = v; }", view)
        nav["active"](page, view)

    def verify(label):
        page.evaluate("() => document.fonts.ready")
        width, content, missing = page.evaluate("""() => {
          const menus = [...document.querySelectorAll('select:not([multiple]):not([size])')];
          return [innerWidth, document.documentElement.scrollWidth, menus.filter(
            el => el.getClientRects().length && getComputedStyle(el).backgroundImage === 'none'
          ).map(el => el.id || el.name)];
        }""")
        assert width == content and not missing, (label, width, content, missing)
        assert not errors, errors
        if output:
            page.screenshot(path=output / f"{width}-{label}.png", animations="disabled")

    page.goto(base)
    username = get("#loginForm [name=username]")
    expect(username).to_be_focused()
    verify("login")
    username.fill("nav-owner")
    get("#loginForm [name=password]").fill(password)
    get("#loginForm .primary").click()
    expect(get(".workspace-pill i")).to_have_text("OWNER")
    expect(get("#dailyFiles .daily-row")).to_have_count(2)
    for selector in (".daily-tools", ".platform-status"):
        get(selector + " > summary").click()
        verify(selector[1:])
        get(selector + " > summary").click()

    visit("library")
    star = get("#libraryResults .card-favorite").first
    expect(star).to_have_css("color", "rgb(255, 255, 255)")
    file_id = star.get_attribute("data-favorite-card")
    linked = get(f'#libraryResults [data-favorite-card="{file_id}"]')
    star.click()
    expect(linked).to_have_attribute("data-enabled", "1")
    get('#libraryWorkbench [data-wb-layout="list"]').click()
    expect(linked).to_have_attribute("data-enabled", "1")
    expect(linked).to_have_accessible_name("取消收藏")
    get(f'#libraryResults [data-file="{file_id}"] .row-body').click()
    inspector = get(f'#libraryWorkbench [data-inspector-favorite="{file_id}"]')
    expect(inspector).to_have_attribute("data-enabled", "1")
    inspector.click()
    expect(linked).to_have_accessible_name("收藏")
    get(f'#libraryWorkbench [data-inspector-detail="{file_id}"]').click()
    expect(get("#fileName")).not_to_be_empty()
    get("#favoriteFile").click()
    expect(get("#favoriteFile")).to_have_text("★ 已收藏")
    get("#fileModal .modal-close").click()
    expect(linked).to_have_accessible_name("取消收藏")
    get('#libraryWorkbench [data-wb-layout="grid"]').click()
    expect(linked).to_have_attribute("data-enabled", "1")
    linked.click()
    expect(inspector).to_have_attribute("data-enabled", "0")
    verify("library")
    print("PASS sign-in, dashboard, favorites across grid/list/inspector/details", flush=True)

    visit("timeline")
    cards = get("#timelineList .timeline-card")
    expect(cards).to_have_count(2)
    for kind, label in [("document", "文档"), ("audio", "音频")]:
        get("#timelineKind").select_option(kind)
        expect(cards).to_have_count(1)
        expect(cards.first.locator("small")).to_contain_text(label)
    get("#timelineKind").select_option("")
    expect(cards).to_have_count(2)
    # Hold one real response until a newer filter has already rendered.
    held = []
    pattern = "**/api/timeline?*kind=document"
    page.route(pattern, lambda route: held.append((route, route.fetch())))
    with page.expect_request(pattern):
        get("#timelineKind").select_option("document")
    get("#timelineKind").select_option("audio")
    expect(cards.first.locator("small")).to_contain_text("音频")
    route, response = held.pop()
    with page.expect_request_finished(lambda request: request.url == route.request.url):
        route.fulfill(response=response)
    page.unroute(pattern)
    page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
    expect(cards).to_have_count(1)
    expect(cards.first.locator("small")).to_contain_text("音频")
    get("#timelineKind").select_option("")
    expect(cards).to_have_count(2)
    verify("timeline")

    visit("users")
    get("#addUser").click()
    checkbox = get("#permissionList input").first
    checkbox.check()
    get("#userForm [name=role]").select_option("admin")
    expect(get("#permissionList")).to_be_hidden()
    get("#userForm [name=role]").select_option("member")
    expect(checkbox).to_be_checked()
    get("#userModal .modal-close").click()
    visit("operations")
    expect(get("#auditList")).to_contain_text("登录")
    expect(get("#externalNotifyStatus")).to_have_text("外部通知未配置")
    expect(get("#externalNotifyStatus")).to_have_class("status-badge muted")
    print("PASS timeline filters, role scope and notification status", flush=True)

    for width, theme in ((1440, "light"), (1024, "dark"), (390, "light"), (320, "dark")):
        page.set_viewport_size({"width": width, "height": 820})
        page.emulate_media(color_scheme=theme)
        expect(get("html")).to_have_attribute("data-theme", theme)
        for view, ready in (
            ("libraries", "#libraryCards article"), ("projects", "#view-projects h1"),
            ("library", "#libraryResults .result-card"), ("timeline", "#timelineList .timeline-card"),
            ("ask", "#conversationSelect"), ("people", "#peopleGrid .empty-state"),
        ):
            visit(view)
            expect(get(ready).first).to_be_visible()
            verify(view)
        print("PASS", width, theme, "layouts", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, nav["private_app"](Path(tmp)) as (api, base, folder):
        password = seed(api, folder)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.chromium)
            try:
                check(browser.new_page(viewport={"width": 1440, "height": 900},
                                       color_scheme="light"), base, password, args.output)
            finally:
                browser.close()
