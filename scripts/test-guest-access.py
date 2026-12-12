"""Test late responses and revoked access against a temporary loopback app in Chromium."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import runpy
import secrets
import tempfile

from playwright.sync_api import expect, sync_playwright


def verify(client, base, browser, output):
    def api(method, path, **kwargs):
        reply = client.request(method, path, **kwargs)
        assert reply.is_success, f"Local app returned {reply.status_code}"
        return reply.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "editor", "password": secrets.token_urlsafe(24), "display_name": "制片",
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = api("POST", "/api/projects", json={"name": "海岸摄影"})["id"]
    root = f"/api/projects/{project}"
    folder = api("POST", root + "/folders", json={"name": "候选"})["id"]

    def upload(name):
        file = api("POST", "/api/uploads", headers={"X-Filename": f"{name}.txt"}, content=name.encode())
        return file["file"]["id"]

    first, second = [api("POST", root + "/assets", json={
        "title": name, "file_id": upload(name), "folder_id": folder,
    })["id"] for name in ("Day", "Night")]

    def share(lifetime=None, **options):
        deadline = datetime.now(timezone.utc) + timedelta(seconds=lifetime) if lifetime else None
        return api("POST", root + "/shares", json={
            "name": "春季选片", "can_download": True, "sort": "name",
            "expires_at": deadline.isoformat() if deadline else None, **options,
        })

    def revoke(item):
        api("PUT", f"/api/shares/{item['id']}/enabled?enabled=false")

    def shot(tab, name):
        if output:
            private = tab.locator("#deliveryVerify[open] input, #deliveryVerify[open] img, #publicAccessForm input:visible")
            tab.screenshot(path=output / f"{name}.png", mask=[private], animations="disabled")

    guest = browser.new_page()
    manager = browser.new_page()
    errors, checks = [], {}
    for tab in (guest, manager):
        tab.on("pageerror", lambda error: errors.append(error.name))
    manager.goto(base + "/assets/styles.css")
    manager.evaluate("""t => {localStorage.setItem('nasAiToken', t);
                      localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
    guest.clock.set_fixed_time(datetime.now(timezone.utc) - timedelta(days=90))
    cards = guest.locator(".public-asset")
    prompt = guest.locator("#publicAccessForm")
    assets = guest.locator("#publicAssets")

    def cleared():
        expect(guest.locator("#publicShareTitle")).to_have_text("素材审阅")
        expect(guest.locator("#publicShareDescription")).to_be_empty()
        expect(guest.locator("#publicAssets .public-asset, #publicAssets iframe, #publicAssets a")).to_have_count(0)
        expect(guest.locator("#publicLoadMore")).to_be_hidden()
        assert not prompt.locator("input").input_value()

    def submit(asset, status):
        form = guest.locator(f'[data-public-comment-form="{asset}"]')
        form.locator("[name=guest_name]").fill("访客")
        form.locator("[name=body]").fill("待确认")
        with guest.expect_response(lambda r: r.url.endswith("/comments")) as reply:
            form.locator("button.primary").click()
        assert reply.value.status == status
        return reply.value.json().get("detail")

    # Hold real successful replies in transit. No system clock or response content is changed.
    delayed = []

    def hold(route):
        reply = route.fetch()
        assert reply.status == 200
        delayed.append((route, reply))

    def pending(tab):
        for _ in range(160):
            if delayed:
                return delayed[0][1].json()
            tab.wait_for_timeout(50)
        raise TimeoutError("The local app did not return the requested page")

    def release(tab):
        route, reply = delayed.pop()
        with tab.expect_response(lambda r: r.url == route.request.url):
            route.fulfill(response=reply)
        tab.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r())))")

    guest.route("**/api/public/shares/*", hold, times=1)
    short = share(3)
    guest.goto(base + short["url"])
    data = pending(guest)["share"]
    assert data["authorized_expires_in_ms"] >= data["expires_in_ms"] > 0
    guest.evaluate("""() => {
        window.hadAssets = false;
        new MutationObserver(records => {
            if (records.some(record => [...record.addedNodes].some(node => node.matches?.('.public-asset'))))
                window.hadAssets = true;
        }).observe(document.querySelector('#publicAssets'), {childList: true});
    }""")
    checks["late_first_response_remaining_ms"] = data["expires_in_ms"]
    guest.wait_for_timeout(data["expires_in_ms"] + 150)
    assert guest.request.post(base + "/api/public/shares/" + short["token"], data={}).status == 404
    release(guest)
    expect(assets).to_contain_text("已过期", timeout=1200)
    cleared()
    assert not guest.evaluate("window.hadAssets")
    checks["late_first_response_rendered"] = False
    shot(guest, "late-first")

    # Dropping just the current version or folder member is not a link-level error.
    link = share(folder_id=folder)
    guest.goto(base + link["url"])
    expect(cards).to_have_count(2)
    api("POST", f"/api/assets/{first}/versions", json={"file_id": upload("Day-v2")})
    assert submit(first, 404) == "分享版本不存在"
    expect(guest.locator("#toast")).to_contain_text("版本已移出")
    api("PATCH", f"/api/assets/{second}", json={"folder_id": None})
    assert submit(second, 404) == "分享素材不存在"
    expect(guest.locator("#toast")).to_contain_text("分享素材不存在")
    expect(cards).to_have_count(2)
    expect(guest.locator(".public-asset textarea")).to_have_count(2)
    assert guest.locator(".public-asset textarea").evaluate_all("fields => fields.every(f => f.value === '待确认')")
    checks["item_404_drafts_retained"] = 2

    # Limit the real first page to one result. Deliver the next valid page after a known revocation.
    def split(route):
        payload = route.request.post_data_json
        if payload["offset"] == 0:
            route.fulfill(response=route.fetch(post_data=json.dumps({**payload, "limit": 1})))
        else:
            hold(route)

    guest.route("**/api/public/shares/*", split, times=2)
    link = share()
    guest.goto(base + link["url"])
    expect(cards).to_have_count(1)
    guest.locator("#publicLoadMore").click()
    assert pending(guest)["assets"][0]["id"] == second
    revoke(link)
    assert submit(first, 404) == "分享不存在、已关闭或已过期"
    expect(assets).to_contain_text("已关闭")
    cleared()
    release(guest)
    cleared()
    expect(assets).to_contain_text("已关闭")
    checks["revoked_comment_404_and_old_page_discarded"] = True
    shot(guest, "revoked")

    code = secrets.token_hex(6)
    gated = share(access_code=code)
    guest.goto(base + gated["url"])

    def unlock():
        expect(prompt).to_be_visible()
        prompt.locator("input").fill(code)
        prompt.locator("button").click()
        expect(cards).to_have_count(2)

    unlock()
    # Omit the code on one request so the real service asks for it again.
    def omit_code(route):
        payload = route.request.post_data_json
        payload.pop("access_code")
        route.fulfill(response=route.fetch(post_data=json.dumps(payload)))

    guest.route("**/api/public/shares/*/comments", omit_code, times=1)
    assert submit(first, 401) == "访问码错误"
    expect(prompt).to_be_visible()
    cleared()
    shot(guest, "code-required")
    unlock()
    submit(first, 201)
    expect(guest.locator(".public-comment-list").first).to_contain_text("待确认")
    checks["guest_401_cleared_and_reopened"] = True

    editable = share(visible_fields=["rating"], editable_fields=["rating"])
    guest.goto(base + editable["url"])
    expect(cards).to_have_count(2)
    editor = guest.locator(".public-field-editor").first
    editor.locator("summary").click()
    editor.locator("[name=rating]").select_option("3")
    editor.locator("button").click()
    expect(editor.locator("button")).to_be_hidden()
    assert api("GET", f"/api/assets/{first}")["rating"] == 3
    editor.locator("summary").click()
    editor.locator("[name=rating]").select_option("4")
    revoke(editable)
    with guest.expect_response(lambda r: r.request.method == "PATCH") as edit:
        editor.locator("button").click()
    assert edit.value.status == 404
    expect(assets).to_contain_text("已关闭")
    cleared()
    checks["revoked_edit_404_cleared"] = True

    # A valid QR verification submitted before expiry must not repopulate the dialog afterwards.
    manager.route("**/api/shares/*/verify-link", hold, times=1)
    expiring = share(6)
    manager.goto(base + "/#deliveries")
    manager.locator(f'[data-delivery-settings="{expiring["id"]}"]').click()
    manager.locator("#deliveryVerify summary").click()
    original = manager.locator("#deliveryVerify [name=original]")
    original.fill(base + expiring["url"])
    manager.locator("#deliveryVerifyForm button").click()
    assert pending(manager)["ok"]
    expect(manager.locator("#deliverySettingsStatus")).to_contain_text("已过期", timeout=9000)
    release(manager)
    expect(manager.locator("#deliveryVerify")).to_be_hidden()
    assert not original.input_value() and not manager.locator("#deliveryVerified input").input_value()
    assert not manager.locator("#deliveryVerified img").get_attribute("src")
    assert not manager.locator("#deliveryVerified [data-preview]").get_attribute("href")
    checks["expired_verification_discarded"] = True
    shot(manager, "expired-settings")
    assert not errors, errors
    if output:
        (output / "result.json").write_text(json.dumps({**checks, "page_errors": errors}, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as directory, private_app(Path(directory)) as server, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        verify(server[0], server[1], browser, args.output)
        browser.close()
    print("PASS: delayed guest pages, revocation, access codes, draft preservation and expired QR response")
