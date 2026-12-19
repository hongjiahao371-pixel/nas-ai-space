"""Exercise the actual sidebar, search and role-specific links in isolated Chromium.

Requires FFmpeg, Playwright and the app dependencies. Run from the repo root:
  python scripts/test-daily-navigation.py [--chromium /path/to/chrome] [--output screenshots]
"""

import argparse
import runpy
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
SECTIONS = [
    "工作台", "素材库", "智能搜索", "项目协作", "AI 工作空间", "系统设置",
]
GROUPS = {
    "library": "albums timeline people places events organizer recycle".split(),
    "project": "projects reviews deliveries".split(),
    "ai": "ask knowledge agents automations artifacts".split(),
    "system": "libraries tasks hardware users operations".split(),
}
ADMIN_ONLY = {"recycle", "users", "operations"}


def fixtures(api, folder):
    def post(endpoint, **payload):
        return api.post("/api/" + endpoint, json=payload).raise_for_status().json()

    passwords = {"owner": secrets.token_urlsafe(24)}
    owner = post(
        "auth/bootstrap", username="nav-owner", display_name="工作室",
        password=passwords["owner"],
    )["token"]
    api.headers["Authorization"] = "Bearer " + owner
    api.cookies.clear()
    if not any(item["path"] == str(folder) for item in api.get("/api/libraries").json()):
        post("libraries", name="工作室素材", path=str(folder))
    pid = post("projects", name="春季影像企划")["id"]

    def account(role, name):
        username = "nav-" + role
        passwords[role] = password = secrets.token_urlsafe(24)
        post("users", username=username, display_name=name, role=role,
             password=password, library_ids=[])
        return post("auth/login", username=username, password=password)["token"]

    return owner, account("admin", "管理员"), account("member", "素材协作成员"), pid, passwords


def active(page, view):
    expect(page.locator(".view.active")).to_have_attribute("id", "view-" + view)
    link = "projects" if view == "project" else view
    expect(page.locator('#nav [aria-current="page"]')).to_have_attribute("data-view", link)


def screenshot(page, output, name):
    if output:
        page.screenshot(path=output / (name + ".png"), animations="disabled")


def navigate(page, view):
    page.locator(f'#nav .nav-item[data-view="{view}"]').click()
    active(page, view)


def run_desktop(page, role, project, output):
    admin = role in {"OWNER", "ADMIN"}
    expect(page.locator("#nav > .nav-item > span, #nav > .nav-library-row > .nav-item > span")).to_have_text(SECTIONS)
    expect(page.locator(".top-search")).to_be_hidden()
    expect(page.locator(".hero-search input")).to_be_visible()
    expect(page.locator("#view-home h1")).not_to_have_text("工作台")
    expect(page.locator("#systemNavToggle")).to_be_in_viewport()
    expect(page.locator("#dailyFiles")).not_to_be_empty()
    screenshot(page, output, "desktop-" + role.lower())
    hero = page.locator(".hero-search input")
    hero.fill("春季")
    with page.expect_response("**/api/search?*") as search:
        hero.press("Enter")
    assert search.value.ok, search.value.status
    active(page, "search")
    expect(page.locator("#mainSearchInput")).to_have_value("春季")
    expect(page.locator(".top-search")).to_be_hidden()
    navigate(page, "library")
    page.locator(".top-search").click()
    active(page, "search")
    expect(page.locator(".top-search")).to_be_hidden()
    expect(page.locator("#mainSearchInput")).to_be_focused()
    navigate(page, "home")
    page.locator("#tokenButton").click()
    expect(page.locator("#tokenModal")).to_be_visible()
    page.keyboard.press("Control+k")
    active(page, "home")
    page.keyboard.press("Escape")
    page.keyboard.press("Meta+k" if role == "OWNER" else "Control+k")
    active(page, "search")
    expect(page.locator("#mainSearchInput")).to_be_focused()
    print(role, "home, search, modal and keyboard passed")

    for section, links in GROUPS.items():
        toggle = page.locator(f"#{section}NavToggle")
        panel = page.locator(f"#{section}Nav")
        if panel.is_hidden():
            toggle.click()
        expect(toggle).to_have_attribute("aria-expanded", "true")
        expect(panel.locator("[data-view]")).to_have_count(len(links))
        for view in links:
            if not admin and view in ADMIN_ONLY:
                expect(panel.locator(f'[data-view="{view}"]')).to_be_hidden()
                continue
            navigate(page, view)
            expect(page.locator(".top-search")).to_be_visible()
            if view == "organizer":
                expect(page.locator(".organizer-actions")).to_be_visible(visible=admin)
                if not admin:
                    expect(page.locator("#organizerGroups")).to_contain_text("管理员")
        toggle.click()
        expect(panel).to_be_hidden()
        expect(toggle).to_have_attribute("aria-expanded", "false")
        print(role, section, "passed")
    page.locator("#settingsButton").click()
    active(page, "operations" if admin else "libraries")
    expect(page.locator("#systemNav")).to_be_visible()
    if not admin:
        expect(page.locator("#addLibrary")).to_be_hidden()
        expect(page.locator("#pageSubtitle")).to_contain_text("获授权")
        expect(page.locator("#view-libraries .section-heading .hint")).to_be_hidden()
        expect(page.locator("#libraryCards")).to_contain_text("联系管理员")
    screenshot(page, output, "system-" + role.lower())

    page.evaluate("location.hash = 'events'")
    active(page, "events")
    expect(page.locator("#libraryNav")).to_be_visible()
    navigate(page, "home")
    page.go_back()
    active(page, "events")
    page.go_forward()
    active(page, "home")
    if admin:
        page.locator("#dailyProjects .daily-row").filter(has_text="春季影像企划").click()
        active(page, "project")
        expect(page.locator("#projectTitle")).to_have_text("春季影像企划")
        navigate(page, "home")
        page.goto(page.url.split("#")[0] + f"#project?project={project}")
        active(page, "project")
        expect(page.locator("#projectNav")).to_be_visible()
        page.evaluate("location.hash = 'project'")
        active(page, "projects")
        page.wait_for_url("**/#projects")
        page.locator(".project-card").first.click()
        active(page, "project")
        page.wait_for_url(f"**/#project?project={project}")
        page.reload()
        expect(page.locator("#projectTitle")).to_have_text("春季影像企划")
        active(page, "project")
    else:
        expect(page.locator("#dailyProjects")).not_to_contain_text("春季影像企划")
        for view in ADMIN_ONLY:
            page.evaluate("view => location.hash = view", view)
            page.wait_for_url("**/#home")
            active(page, "home")
    print(role, "direct links, history and permissions passed")


def run_mobile(page, output):
    for width, height in ((390, 844), (320, 680)):
        page.set_viewport_size({"width": width, "height": height})
        drawer = page.locator("#workspaceSidebar")
        menu = page.locator("#menuButton")
        expect(drawer).to_be_hidden()
        menu.click()
        expect(drawer).to_be_visible()
        expect(menu).to_have_attribute("aria-expanded", "true")
        expect(page.locator(".app-shell > main")).to_have_attribute("inert", "")
        expect(page.locator("#closeSidebar")).to_be_in_viewport()
        expect(page.locator("#systemNavToggle")).to_be_in_viewport(ratio=1)
        screenshot(page, output, f"drawer-{width}")
        page.keyboard.press("Escape")
        expect(drawer).to_be_hidden()
        expect(menu).to_be_focused()
        menu.click()
        page.locator("#aiNavToggle").click()
        expect(page.locator("#aiNav")).to_be_visible()
        page.locator("#aiNavToggle").click()
        page.locator("#closeSidebar").click()
        expect(drawer).to_be_hidden()
        menu.click()
        page.locator("#systemNavToggle").click()
        navigate(page, "libraries")
        expect(drawer).to_be_hidden()
        expect(menu).to_have_attribute("aria-expanded", "false")
        menu.click()
        expect(page.locator('#nav [aria-current="page"]')).to_be_focused()
        screenshot(page, output, f"drawer-open-{width}")
        # During the slide transition the transform temporarily contains the
        # fixed backdrop. Verify a real backdrop hit without relying on a
        # screenshot to finish the animation or on a fixed delay.
        page.wait_for_function(
            "([x, y]) => document.elementFromPoint(x, y)?.id === 'workspaceSidebar'",
            arg=[width - 10, height // 2],
        )
        page.mouse.click(width - 10, height // 2)
        expect(drawer).to_be_hidden()
        menu.click()
        page.locator("#systemNavToggle").click()
        navigate(page, "home")
        expect(drawer).to_be_hidden()
        assert page.locator(".topbar").evaluate("bar => bar.scrollWidth <= bar.clientWidth")
        print(width, "mobile drawer, focus, backdrop and navigation passed")
    menu.click()
    page.set_viewport_size({"width": 1280, "height": 760})
    expect(page.locator(".app-shell > main")).not_to_have_attribute("inert", "")
    expect(menu).to_be_hidden()
    expect(page.locator("#systemNavToggle")).to_be_in_viewport()


def run_account_switch(browser, base, project, passwords, output):
    """Exercise cookie-backed sign-in and ordinary account changes, including a second tab."""
    def login(page, role):
        page.fill("#loginForm [name=username]", "nav-" + role)
        page.fill("#loginForm [name=password]", passwords[role])
        page.click("#loginForm button")
        expect(page.locator(".workspace-pill i")).to_have_text(role.upper())
        expect(page.locator("#tokenModal")).to_be_hidden()

    def cleared(page):
        active(page, "home")
        expect(page.locator("#mainSearchInput")).to_have_value("")
        expect(page.locator("#projectTitle")).not_to_have_text("春季影像企划")
        expect(page.locator("#projectGrid .project-card")).to_have_count(0)

    with browser.new_context() as context:
        errors = []
        context.on("page", lambda p: p.on("pageerror", lambda e: errors.append(str(e))))
        context.set_default_timeout(8000)
        workspace = context.new_page()
        workspace.goto(base + f"/#project?project={project}")
        expect(workspace.locator("#loginForm")).to_be_visible()
        login(workspace, "owner")
        active(workspace, "project")
        expect(workspace.locator("#projectTitle")).to_have_text("春季影像企划")
        search = context.new_page()
        search.goto(base + "/#search")
        active(search, "search")
        search.fill("#mainSearchInput", "管理员临时搜索词")

        workspace.click("#tokenButton")
        with workspace.expect_response("**/api/auth/logout") as response:
            workspace.click("#logoutButton")
        assert response.value.ok
        for page in (workspace, search):
            expect(page.locator("#loginForm")).to_be_visible()
            expect(page.locator("#logoutButton")).to_be_hidden()
            cleared(page)
        login(workspace, "member")
        for page in (workspace, search):
            expect(page.locator(".workspace-pill i")).to_have_text("MEMBER")
            expect(page.locator("#dailyProjects")).to_contain_text("还没有")
            cleared(page)
        screenshot(workspace, output, "member-after-logout")
        print("Cookie login, first deep link, logout and cross-tab cleanup passed")

        # Switching via the account dialog is also possible without explicit logout.
        workspace.click("#tokenButton")
        login(workspace, "owner")
        expect(search.locator(".workspace-pill i")).to_have_text("OWNER")
        navigate(workspace, "projects")
        workspace.locator(".project-card").first.click()
        expect(workspace.locator("#projectTitle")).to_have_text("春季影像企划")
        workspace.click("#tokenButton")
        login(workspace, "member")
        cleared(workspace)
        expect(search.locator(".workspace-pill i")).to_have_text("MEMBER")
        print("Direct account switch passed")

        # The next ordinary data request follows a real expired browser session.
        search.close()
        # Let the member's home page finish loading projects before expiring the
        # cookie. A response from that earlier request can race the navigation.
        workspace.wait_for_load_state("networkidle")
        context.clear_cookies()
        documents = []
        workspace.on("request", lambda r: documents.append(r.url) if r.resource_type == "document" else None)
        with workspace.expect_request("**/api/projects*") as request:
            workspace.click('#nav [data-view="projects"]')
        response = request.value.response()
        assert response and response.status == 401, response
        expect(workspace.locator("#loginForm")).to_be_visible()
        workspace.wait_for_load_state("networkidle")
        cleared(workspace)
        assert len(documents) == 1, documents
        login(workspace, "member")
        active(workspace, "home")
        assert not errors, errors
        print("Expired session, single reload and sign-in passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (api, base, folder):
        owner, admin, member, project, passwords = fixtures(api, folder)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.chromium)
            for role, token, mobile in [
                ("OWNER", owner, False), ("ADMIN", admin, False),
                ("MEMBER", member, False), ("OWNER", owner, True),
            ]:
                errors = []
                width, height = (1366, 768) if role == "ADMIN" else (1440, 900)
                with browser.new_context(
                    viewport={"width": width, "height": height},
                    color_scheme="dark" if role == "MEMBER" else "light",
                ) as context:
                    page = context.new_page()
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.set_default_timeout(7000)
                    page.goto(base + "/assets/styles.css")
                    page.evaluate("t => localStorage.setItem('nasAiToken', t)", token)
                    page.goto(base + "/#home")
                    try:
                        expect(page.locator(".workspace-pill i")).to_have_text(role)
                        active(page, "home")
                        if mobile:
                            run_mobile(page, args.output)
                        else:
                            run_desktop(page, role, project, args.output)
                        assert not errors, errors
                    except Exception:
                        screenshot(page, args.output, "failure")
                        print("Uncaught errors:", errors)
                        raise
            run_account_switch(browser, base, project, passwords, args.output)
            browser.close()
    print("Daily navigation checks passed")


if __name__ == "__main__":
    main()
