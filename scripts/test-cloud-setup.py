"""Check cloud storage onboarding with a disposable S3 service on 127.0.0.1.

Requires rclone with anonymous requests denied as 401 or 403, e.g. 1.76.1.
"""
import argparse
import runpy
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def verify(client, base, store, browser, output):
    response = client.post("/api/auth/bootstrap", json={
        "username": "admin", "display_name": "Admin", "password": secrets.token_urlsafe(24),
    })
    response.raise_for_status()
    token = response.json()["token"]
    client.headers["Authorization"] = "Bearer " + token
    page = browser.new_page(viewport={"width": 1360, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/assets/styles.css")
    page.evaluate("token => localStorage.setItem('nasAiToken', token)", token)
    page.goto(base + "/#operations")
    loc = page.locator
    check, result = loc("#checkCloudStore"), loc("#cloudProbeResult")
    expect(loc("#cloudLimitsSummary")).to_contain_text("20 项")
    check.click()
    expect(result).to_contain_text("检查未通过", timeout=12000)
    print("PASS unavailable bucket", result.inner_text(), flush=True)
    store.create_bucket(Bucket="review")
    store.put_object(Bucket="review", Key="unchanged.txt", Body=b"original")
    check.click()
    expect(result).to_contain_text("检查通过", timeout=12000)
    assert [item["Key"] for item in store.list_objects_v2(Bucket="review")["Contents"]] == ["unchanged.txt"]
    with store.get_object(Bucket="review", Key="unchanged.txt")["Body"] as stream:
        assert stream.read() == b"original"
    print("PASS private write, read, anonymous denial, cleanup, unrelated object preserved", flush=True)
    loc("#cloudLimits summary").click()
    form = loc("#cloudLimitsForm")
    form.locator("[name=max_assets]").fill("23")
    form.locator("[name=object_mib]").fill("1024")
    form.locator("[name=share_mib]").fill("12")
    form.locator("button").click()
    expect(loc("#cloudLimitsResult")).to_contain_text("不能超过")
    assert client.get("/api/settings/cloud-cache").json()["limits"]["max_assets"] == 20
    form.locator("[name=share_mib]").fill("8192")
    form.locator("button").click()
    expect(loc("#cloudLimitsResult")).to_contain_text("已保存")
    assert client.get("/api/settings/cloud-cache").json()["limits"] == {
        "max_assets": 23, "max_object_bytes": 1024**3, "max_share_bytes": 8*1024**3,
    }
    for size in (1360, 390, 320):
        page.set_viewport_size({"width": size, "height": 840})
        panel = loc("article:has(#cloudChecks)")
        assert panel.evaluate("e=>e.scrollWidth<=e.clientWidth+1"), size
        if output:
            output.mkdir(parents=True, exist_ok=True)
            panel.evaluate("e=>e.scrollIntoView({block:'center',behavior:'instant'})")
            panel.screenshot(path=output / f"cloud-{size}.png", animations="disabled")
    page.reload()
    expect(loc("#cloudLimitsSummary")).to_contain_text("23 项")
    expect(loc("#cloudLimitsSummary")).to_contain_text("8192 MiB")
    assert not errors, errors
    print("PASS limit validation, persistence and desktop/mobile layout", flush=True)
    page.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", default="rclone")
    parser.add_argument("--chromium")
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    local_store = runpy.run_path(str(Path(__file__).with_name("test-cloud-delivery.py")))["local_store"]
    with tempfile.TemporaryDirectory() as directory, sync_playwright() as pw:
        work = Path(directory)
        with local_store(work, args.rclone) as (storage, options):
            with private_app(work, extra_env=options) as (api, url, _):
                browser = pw.firefox.launch() if args.firefox else pw.chromium.launch(executable_path=args.chromium)
                verify(api, url, storage, browser, args.output)
                browser.close()
