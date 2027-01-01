"""Exercise the real admin controls with delayed and out-of-order resource responses.

Run python scripts/test-container-memory.py [--chromium /path/to/chrome] [--output /path]
Only the local test app is used. Container actions are intercepted before reaching Docker.
"""

import argparse
from pathlib import Path
import runpy
import secrets
import tempfile

from playwright.sync_api import expect, sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
OPS = "/api/ops/containers"


def snapshot(limit, *, unavailable=False):
    def service(name, mb):
        return dict(service=name, status="running", health="healthy", name="fixture-" + name,
                    mem_usage_bytes=64 << 20, mem_limit_bytes=mb << 20, min_mb=512, restart_count=0)

    speech = dict(service="speech", status="unavailable") if unavailable else service("speech", limit)
    return {"containers": [speech, service("indexer", 640)]}


def exercise(page, base, password, width, output):
    errors, posts, delayed = [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(8000)
    status, data = 200, snapshot(832)
    hold = False

    def intercept(route):
        request = route.request
        if request.method == "POST":
            assert request.url == base + OPS + "/speech/memory"
            posts.append(request.post_data_json)
        elif not hold:
            return route.fulfill(status=status, json=data)
        delayed.append(route)

    page.route("**" + OPS + "**", intercept)
    page.goto(base)
    get = page.locator
    get("#loginForm [name=username]").fill("memory-owner")
    get("#loginForm [name=password]").fill(password)
    get("#loginForm .primary").click()
    expect(get(".workspace-pill i")).to_have_text("OWNER")
    page.evaluate("location.hash = 'operations'")
    box = get('[data-memory-input="speech"]')
    other = get('[data-memory-input="indexer"]')
    save = get('[data-apply-memory="speech"]')
    restart = get('[data-restart-container="speech"]')
    expect(box).to_have_value("832")
    page.evaluate("""() => {
      window.original = document.querySelector('[data-memory-input="speech"]');
    }""")

    def refresh():
        page.evaluate("() => loadContainers()")

    def edited(value):
        expect(box).to_have_value(value)
        expect(box).to_be_focused()
        assert box.evaluate("input => input === window.original")

    def pending(method):
        for _ in range(100):
            if delayed:
                route = delayed.pop(0)
                assert route.request.method == method
                return route
            page.wait_for_timeout(20)
        raise AssertionError("No pending " + method)

    # Type again before POST returns, while a normal poll reads the previous limit.
    other.fill("672")
    box.fill("864")
    save.click()
    post = pending("POST")
    box.fill("832")
    refresh()
    edited("832")
    expect(save).to_be_disabled()
    expect(restart).to_be_disabled()
    expect(other).to_have_value("672")
    hold = True
    post.fulfill(json={"service": "speech", "mem_limit_mb": 864})
    stale = pending("GET")
    hold = False
    expect(save).to_be_enabled()
    edited("832")
    data = snapshot(864)
    data["containers"].reverse()
    # The first readback is still pending. Let the actual 10 s poll update the usage label.
    meter = get(".container-row").filter(has=box).locator(".container-mem small")
    expect(meter).to_contain_text("864.0 MB", timeout=16000)
    edited("832")
    expect(box).to_have_attribute("value", "864")
    expect(other).to_have_value("672")
    if output:
        get(".container-panel").screenshot(path=output / f"edit-{width}.png", animations="disabled")
    print("PASS", width, "draft equal to previous limit, focus, independent rows, polling, busy state")

    # Save the second edit before the first follow-up GET is delivered.
    save.click()
    post = pending("POST")
    data = snapshot(832)
    post.fulfill(json={"service": "speech", "mem_limit_mb": 832})
    expect(meter).to_contain_text("832.0 MB")
    stale.fulfill(json=snapshot(864))
    page.wait_for_timeout(160)
    expect(box).to_have_value("832")
    expect(box).to_have_attribute("value", "832")
    assert posts == [{"mb": 864}, {"mb": 832}]
    data = snapshot(928)
    refresh()
    expect(box).to_have_value("928")
    print("PASS", width, "rapid second POST, stale GET, external update after successful save")

    # Empty and invalid drafts, failed apply, brief loss of the agent and recovery.
    for value in ("", "511", "527.5", "8193"):
        box.fill(value)
        refresh()
        edited(value)
        save.click()
    assert len(posts) == 2
    box.fill("912")
    save.click()
    post = pending("POST")
    box.fill("899")
    post.fulfill(status=409, json={"detail": "当前用量过高"})
    expect(save).to_be_enabled()
    refresh()
    edited("899")
    data = snapshot(928, unavailable=True)
    refresh()
    expect(box).to_be_disabled()
    expect(save).to_be_disabled()
    expect(restart).to_be_disabled()
    expect(other).to_be_enabled()
    status, data = 503, {"detail": "临时断开"}
    refresh()
    expect(other).to_be_disabled()
    expect(get("#containersBadge")).to_have_text("资源代理不可用")
    status, data = 200, snapshot(944)
    refresh()
    expect(box).to_be_enabled()
    expect(save).to_be_enabled()
    expect(restart).to_be_enabled()
    expect(box).to_have_value("899")
    expect(other).to_have_value("672")
    box.press("Escape")
    expect(box).to_have_value("944")
    assert not delayed and not errors and posts[-1] == {"mb": 912}
    print("PASS", width, "bounds, failed read/write recovery and Escape to latest committed limit")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (api, base, _):
        password = secrets.token_urlsafe(24)
        api.post("/api/auth/bootstrap", json=dict(username="memory-owner", password=password,
                                                   display_name="工作室")).raise_for_status()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.chromium)
            try:
                for width in (1440, 390):
                    page = browser.new_page(viewport=dict(width=width, height=900))
                    exercise(page, base, password, width, args.output)
                    page.close()
            finally:
                browser.close()
