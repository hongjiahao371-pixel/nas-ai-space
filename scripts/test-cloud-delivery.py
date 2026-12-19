"""Exercise cloud delivery and retry against an ephemeral, private loopback S3 bucket."""
import argparse
import io
import os
import runpy
import secrets
import socket
import subprocess
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from botocore.config import Config
from botocore.session import get_session
from PIL import Image
from playwright.sync_api import expect, sync_playwright


@contextmanager
def local_store(work, rclone):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    address = f"127.0.0.1:{port}"
    endpoint = "http://" + address
    key, secret = secrets.token_hex(16), secrets.token_hex(24)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RCLONE_", "AWS_"))}
    env["RCLONE_AUTH_KEY"] = f'"{key},{secret}"'
    objects = work / "objects"
    objects.mkdir()
    proc = subprocess.Popen([
        rclone, "serve", "s3", str(objects), "--config", str(work / "rclone.conf"), "--addr", address,
    ], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError("rclone stopped before the test")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.2):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise TimeoutError("S3 did not start")
        with closing(get_session().create_client(
            "s3", region_name="us-east-1", endpoint_url=endpoint, aws_access_key_id=key,
            aws_secret_access_key=secret, config=Config(proxies={}, s3={"addressing_style": "path"}),
        )) as store:
            yield store, {
                "NAS_AI_SHARE_CACHE_ENDPOINT": endpoint, "NAS_AI_SHARE_CACHE_BUCKET": "review",
                "NAS_AI_SHARE_CACHE_ACCESS_KEY": key, "NAS_AI_SHARE_CACHE_SECRET_KEY": secret,
                "NAS_AI_TASK_WORKERS": "1",
            }
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def verify(work, client, base, store, endpoint, browser):
    def post(url, **kwargs):
        response = client.post(url, **kwargs)
        response.raise_for_status()
        return response.json()

    token = post("/api/auth/bootstrap", json={
        "username": "editor", "display_name": "Editor", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    project = post("/api/projects", json={"name": "Screening"})["id"]

    def clip(color):
        video = work / f"{color}.mp4"
        subprocess.run([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={color}:s=1280x720:r=25:d=2",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(video),
        ], check=True)
        return post("/api/uploads", headers={"X-Filename": video.name}, content=video.read_bytes())["file"]["id"]

    asset = post(f"/api/projects/{project}/assets", json={"title": "Preview", "file_id": clip("blue")})
    post(f"/api/assets/{asset['id']}/versions", json={"label": "Current", "file_id": clip("red")})
    page = browser.new_page(viewport={"width": 1240, "height": 820})
    page.goto(base + "/assets/styles.css")
    page.evaluate("""token => {
        localStorage.setItem('nasAiToken', token);
        localStorage.setItem('nasAiOnboardingDismissed', '1');
    }""", token)
    page.goto(base + f"/#project?project={project}")
    page.locator("#projectShareButton").click()
    form = page.locator("#shareForm")
    form.locator("[name=scope]").select_option("asset")
    form.locator("[name=asset_id]").select_option(str(asset["id"]))
    form.locator("[name=version_mode]").select_option("locked")
    form.locator("[name=version_id]").select_option(str(asset["cover_version_id"]))
    form.locator("[name=cloud_quality]").select_option("480p")
    form.locator("[name=name]").fill("Review V1")
    form.locator("button.primary").click()
    # The bucket is deliberately missing until the manager sees the failure.
    panel = page.locator("#shareCloudProgress")
    expect(panel).to_contain_text("云缓存未完成 · 480p · 0 / 1", timeout=60000)
    link = page.locator("#shareCreated input").input_value()
    store.create_bucket(Bucket="review")
    panel.locator("[data-retry-cloud]").click()
    expect(panel).to_contain_text("云缓存已就绪 · 480p · 1 / 1", timeout=60000)
    page.locator("#shareModal [data-close]").first.click()
    page.goto(base + "/#deliveries")
    edit = page.locator("[data-edit-share-cloud]")
    expect(edit).to_contain_text("480p 云缓存 · 1 个就绪")
    edit.click()
    progress = page.locator("#deliveryCloudProgress")
    expect(progress).to_contain_text("480p · 1 / 1")
    # Simulate the storage provider evicting this video, without changing the application index.
    objects = store.list_objects_v2(Bucket="review")["Contents"]
    assert len(objects) == 1
    key = objects[0]["Key"]
    # Equal length is not proof of identity. Replace a byte in this isolated bucket.
    def compare(expected):
        progress.locator("[data-compare-cloud]").click()
        page.locator("#dialogConfirm").click()
        expect(progress).to_contain_text(expected, timeout=15000)
    compare("内容一致")
    content = store.get_object(Bucket="review", Key=key)["Body"].read()
    store.put_object(Bucket="review", Key=key, Body=bytes([content[0] ^ 1])+content[1:])
    page.set_viewport_size({"width": 390, "height": 844})
    compare("内容不一致，请重传")
    assert progress.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    if os.environ.get("QA_CLOUD_SCREENSHOT"):
        progress.screenshot(path=os.environ["QA_CLOUD_SCREENSHOT"])
    page.set_viewport_size({"width": 1280, "height": 800})
    store.delete_object(Bucket="review", Key=key)
    progress.locator("[data-verify-cloud]").click()
    expect(progress).to_contain_text("云端缺失")
    progress.locator("[data-repair-cloud-version]").click()
    expect(progress).to_contain_text("大小一致", timeout=60000)
    assert store.head_object(Bucket="review", Key=key)["ContentLength"] == objects[0]["Size"]
    page.set_viewport_size({"width": 390, "height": 844})
    settings = page.locator("#shareCloudForm")
    settings.locator("select").select_option("720p")
    settings.locator("button.primary").click()
    expect(edit).to_contain_text("720p 云缓存 · 1 个就绪", timeout=60000)
    page.reload()
    expect(edit).to_contain_text("720p 云缓存 · 1 个就绪")
    guest = browser.new_page()
    with guest.expect_response(lambda r: r.url.startswith(endpoint + "/") and r.status == 206):
        guest.goto(link)
        video = guest.locator("video")
        video.evaluate("async v => { v.muted = true; await v.play(); }")
    for _ in range(100):
        if video.evaluate("v => v.currentTime > 0.2"):
            break
        time.sleep(.1)
    else:
        raise AssertionError("Guest playback did not advance")
    assert video.evaluate("v => [v.videoWidth, v.videoHeight]") == [1280, 720]
    red, _, blue = Image.open(io.BytesIO(video.screenshot())).convert("RGB").getpixel((128, 120))
    assert blue > red + 80
    picker = guest.locator("[data-public-quality]")
    time_before = video.evaluate("v=>{v.pause();return v.currentTime}")
    picker.select_option(index=guest.locator("[data-local-source]").evaluate("o=>o.index"))
    guest.wait_for_function("()=>document.querySelector('video').readyState>=2")
    assert video.evaluate("v=>v.paused && v.src.includes('local=true')")
    assert abs(video.evaluate("v=>v.currentTime") - time_before) < .07
    picker.select_option(index=guest.locator("[data-cloud-source]").evaluate("o=>o.index"))
    guest.wait_for_function("()=>document.querySelector('video').readyState>=2")
    assert not video.evaluate("v=>v.src.includes('local=true')")
    guest.close()
    for stalled in (False, True):
        guest = browser.new_page(viewport={"width":390, "height":844})
        # An intercepted cloud response simulates a connection that never produces
        # headers, or an expired signature. Let the direct NAS retry through.
        pending = []
        def intercept(route):
            if "local=true" in route.request.url or route.request.resource_type != "media":
                route.continue_()
            elif stalled:
                pending.append(route)
            else:
                route.fulfill(status=403, body="denied")
        guest.route(base + "/api/workspace-media/**", intercept)
        guest.goto(link, wait_until="domcontentloaded")
        video = guest.locator("video")
        if stalled:
            video.evaluate("v=>{v.muted=true;v.play().catch(()=>{});}")
        expect(guest.locator("[data-playback-route]")).to_contain_text(
            "云端缓冲超时" if stalled else "云缓存不可用", timeout=18000)
        expect(guest.locator("[data-public-quality] option:checked")).to_contain_text("NAS 直连")
        guest.wait_for_function("()=>document.querySelector('video').readyState>=2")
        assert video.evaluate("v=>v.src.includes('local=true') && v.videoHeight===720")
        if stalled:
            guest.wait_for_function("()=>document.querySelector('video').currentTime>.1")
        if os.environ.get("QA_CLOUD_SCREENSHOT"):
            guest.locator(".public-quality-slot").screenshot(path=os.environ["QA_CLOUD_SCREENSHOT"]+".route.png")
        guest.close()
    client.put("/api/settings/cloud-cache", json={"idle_days": 7}).raise_for_status()
    page.locator("[data-toggle-delivery]").click()
    page.locator("#dialogConfirm").click()
    expect(page.locator("[data-toggle-delivery]")).to_have_text("重新启用")
    page.goto(base + "/#operations")
    page.locator("#openCloudInventory").click()
    page.locator("#cloudInventorySearch").fill("Preview")
    page.locator("#cloudInventoryState").select_option("idle")
    rows = page.locator("[data-cache-row]").filter(has_text="720p")
    expect(rows).to_have_count(1)
    rows.locator("[data-remove-cache]").click()
    page.locator("#dialogCancel").click()
    expect(rows).to_have_count(1)
    rows.locator("[data-remove-cache]").click()
    page.locator("#dialogConfirm").click()
    expect(rows).to_have_count(0)
    assert not store.list_objects_v2(Bucket="review").get("Contents")
    page.locator("#cloudInventoryModal [data-close]").first.click()
    page.set_viewport_size({"width":1240,"height":820})
    version = asset["cover_version_id"]
    original = post(f"/api/asset-versions/{version}/ticket?variant=original")
    assert client.get(original["url"]).content == (work / "blue.mp4").read_bytes()

    page.goto(base + f"/#project?project={project}")
    page.locator("#projectShareButton").click()
    form.locator("[name=version_mode]").select_option("all")
    form.locator("[name=cloud_quality]").select_option("480p")
    form.locator("[name=name]").fill("Review history")
    with page.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/shares")) as created:
        form.locator("button.primary").click()
    history = created.value.json()
    assert history.get("can_view_versions"), list(history)
    expect(panel).to_contain_text("480p · 2 / 2", timeout=60000)
    path = f"/api/shares/{history['id']}/cloud-cache"
    videos = client.get(path+"?verify=true").json()["videos"]
    assert len(videos)==2 and all(v["state"]=="verified" for v in videos)
    assert post(path+f"/versions/{version}/verify")["result"] == "identical"
    post(path+f"/versions/{version}")
    for _ in range(100):
        report = client.get(path+"?verify=true").json()
        if not report["active"] and report["ready"]==2:
            break
        time.sleep(.25)
    assert report["ready"]==2 and not report["active"]
    for failure in ("none","denied","timeout"):
        guest = browser.new_page(viewport={"width":390,"height":844})
        responses = []
        guest.on("response",lambda r: responses.append(r.status) if r.url.startswith(endpoint+"/") else None)
        guest.goto(base+history["url"])
        button = guest.locator("[data-guest-compare]")
        expect(button).to_be_visible()
        pending = []
        # Only the historical clip fails. The current one must keep its cloud route.
        if failure != "none":
            current = guest.locator(".public-asset video").first.evaluate("v=>v.src")
            def intercept_side(route):
                if route.request.url==current or "local=true" in route.request.url or route.request.resource_type!="media":
                    route.continue_()
                elif failure=="timeout":
                    pending.append(route)
                else:
                    route.fulfill(status=403,body="denied")
            guest.route(base+"/api/workspace-media/**",intercept_side)
        button.click()
        box = guest.locator(".guest-comparison")
        expect(box.locator(".compare-route")).to_have_count(2)
        expect(box.locator(".compare-route").last).to_contain_text("云缓存")
        if failure!="none":
            expect(box.locator(".compare-route").first).to_contain_text("NAS 直连",timeout=16000)
        guest.wait_for_function("""()=>[...document.querySelectorAll('.guest-comparison video')].every(
            v=>v.readyState>=2&&v.videoHeight===480)""",timeout=18000)
        players = box.locator("video")
        assert players.evaluate_all("nodes=>nodes.map(v=>v.src.includes('local=true'))")==[failure!="none",False]
        if failure=="none":
            assert responses.count(206)>=2, responses
        box.get_by_label("同步定位").fill("0.55")
        box.locator("[data-sync-play]").click()
        guest.wait_for_function("""()=>[...document.querySelectorAll('.guest-comparison video')]
            .every(v=>v.currentTime>.75)""")
        if os.environ.get("QA_CLOUD_SCREENSHOT"):
            box.screenshot(path=os.environ["QA_CLOUD_SCREENSHOT"]+"."+failure+".png")
        issued = players.first.evaluate("v=>v.src")
        guest.close()
        print("PASS history + dual playback", failure,flush=True)
    client.put(f"/api/shares/{history['id']}/enabled?enabled=false").raise_for_status()
    assert client.get(issued).status_code == 403


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", default="rclone")
    parser.add_argument("--chromium")
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as directory, sync_playwright() as pw:
        folder = Path(directory)
        with local_store(folder, args.rclone) as (storage, options):
            with private_app(folder, extra_env=options) as (api, url, _):
                chrome = pw.chromium.launch(executable_path=args.chromium)
                verify(folder, api, url, storage, options["NAS_AI_SHARE_CACHE_ENDPOINT"], chrome)
                chrome.close()
    print("Cloud retry, live status, pinned version, signed playback, repair and idle cleanup verified")
