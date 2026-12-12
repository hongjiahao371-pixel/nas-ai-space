"""Follow a notification back to an older cut, then revoke the recipient's access."""
import argparse
import runpy
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def verify(client, base, library, chrome, output):
    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    seed = runpy.run_path(str(Path(__file__).with_name("test-review-filter-sync.py")))["seed"]
    _, project, asset, v1, v2, *_ = seed(client, library)
    private = f"/api/projects/{project}"
    shared = api("POST", "/api/projects", json={"name": "团队工作区", "all_members": True})["id"]
    public = f"/api/projects/{shared}"
    password = secrets.token_urlsafe(24)
    reviewer = api("POST", "/api/users", json={
        "username": "reader", "password": password, "display_name": "审片人", "role": "member",
    })["id"]
    for path in (private, public):
        api("PUT", path + "/members", json={"user_id": reviewer, "role": "reviewer"})
    details = api("GET", f"/api/assets/{asset}")
    assert details["cover_version_id"] == v2
    other = api("POST", public + "/assets", json={
        "title": "团队样片", "file_id": details["versions"][0]["file_id"],
    })["id"]
    api("POST", f"/api/assets/{other}/comments", json={"body": "全员公开项目的讨论"})
    comments = f"/api/assets/{asset}/comments"
    root = api("POST", comments, json={
        "version_id": v1, "body": "初剪版请核对画面", "time_start": 1.2, "time_end": 1.8,
        "comment_type": "range", "visibility": "team",
    })["id"]
    reply = api("POST", comments, json={
        "version_id": v1, "parent_id": root, "body": "已核对初剪版", "visibility": "team",
    })["id"]
    api("PUT", f"/api/comments/{root}/resolve", json={"resolved": True})
    token = api("POST", "/api/auth/login", json={"username": "reader", "password": password})["token"]
    client.cookies.clear()
    headers = {"Authorization": "Bearer " + token}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width": 1440, "height": 940})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base + "/assets/styles.css")
        page.evaluate("""t => {localStorage.setItem('nasAiToken',t);
            localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
        page.goto(base + f"/#project?project={shared}")
        expect(page.locator("#projectAssets")).to_contain_text("团队样片")
        inbox = page.locator("#notificationButton")
        notices = page.locator("#notificationList [data-notification]")
        badge = page.locator("#notificationCount")
        close = page.locator("#notificationModal [data-close]")
        expect(badge).to_have_text("3")
        for comment, remaining in ((reply, 2), (root, 1)):
            inbox.click()
            expect(notices).to_have_count(3)
            page.locator(f'#notificationList [data-notification-comment="{comment}"]').click()
            expect(page.locator("#reviewVersionSelect")).to_have_value(str(v1))
            expect(page.locator(f'#reviewComments [data-review-comment="{comment}"].linked-comment')).to_be_visible()
            page.wait_for_function("""() => {const m = document.querySelector('#reviewCanvas video');
                return m && m.readyState >= 2 && !m.seeking && Math.abs(m.currentTime - 1.2) < .05}""")
            expect(badge).to_have_text(str(remaining))
            if output and comment == reply:
                page.wait_for_function("document.querySelector('#reviewCanvas video').readyState === 4")
                page.wait_for_timeout(800)  # Let the native seek indicator fade before saving the screenshot.
                page.screenshot(path=output / "chromium-old-reply.png")
            page.locator("#closeAssetReview").click()

        api("POST", comments, json={"body": "待处理的内部反馈"})
        inbox.click()
        expect(notices).to_have_count(4)
        expect(badge).to_have_text("2")
        if output:
            page.screenshot(path=output / "chromium-before.png")
        close.click()
        for path in (private, public):
            api("DELETE", f"{path}/members/{reviewer}")
        assert client.get(f"/api/assets/{asset}", headers=headers).status_code == 404
        assert client.get(f"/api/assets/{other}", headers=headers).status_code == 200
        visible = api("GET", "/api/notifications", headers=headers, params={"limit": 1})
        assert visible["unread"] == 1 and visible["items"][0]["target_id"] == str(other)
        inbox.click()
        expect(notices).to_have_count(1)
        expect(notices).to_contain_text("全员公开项目的讨论")
        expect(badge).to_have_text("1")
        if output:
            page.screenshot(path=output / "chromium-after.png")
        close.click()

        # Even a failed refresh must not redisplay the last successful response.
        api("PUT", public + "/visibility", json={"all_members": False})
        expected = {"items": [], "unread": 0}
        assert api("GET", "/api/notifications", headers=headers) == expected
        page.route("**/api/notifications", lambda route: route.fulfill(status=503, json={"detail": "Unavailable"}))
        inbox.click()
        expect(page.locator("#notificationList")).to_contain_text("无法读取通知")
        expect(notices).to_have_count(0)
        expect(badge).to_be_hidden()
        close.click()
        page.unroute("**/api/notifications")
        inbox.click()
        expect(page.locator("#notificationList")).to_contain_text("暂无协作通知")
        expect(badge).to_be_hidden()
        if output:
            page.screenshot(path=output / "chromium-private.png")
        assert not errors, errors
        print(f"Chromium {browser.version} verified V1 root and reply at 1.2s with V2 current, "
              "read counts, private revocation, public visibility, pagination and failed refresh")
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
