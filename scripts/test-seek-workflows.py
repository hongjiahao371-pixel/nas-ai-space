"""End-to-end acceptance with an isolated server, real FFmpeg and separate guest contexts."""
import argparse
import io
import runpy
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).parent
private_app = runpy.run_path(str(HERE / "test-audio-review-cues.py"))["private_app"]
seed = runpy.run_path(str(HERE / "test-delivery-rights.py"))["seed"]


def wait_for(get, check, timeout=45):
    until = time.monotonic() + timeout
    while True:
        result = get()
        if check(result):
            return result
        assert time.monotonic() < until, str(result)[:500]
        time.sleep(.35)


def exercise(client, base, library, browser, output):
    token, link, aid, _ = seed(client)
    def api(method, path, **kw):
        response = client.request(method, path, **kw)
        assert response.is_success, (path, response.status_code, response.text[:300])
        return response.json()

    owner = browser.new_page(viewport={"width": 1360, "height": 940})
    errors = []
    owner.on("pageerror", lambda error: errors.append(str(error)))
    owner.set_default_timeout(12000)
    owner.goto(base + "/assets/styles.css")
    owner.evaluate("""t=>{localStorage.setItem("nasAiToken",t);
                      localStorage.setItem("nasAiOnboardingDismissed","1")}""", token)
    folder = library / "incoming"
    folder.mkdir()
    Image.new("RGB", (640, 480), "#0084aa").save(folder / "still.png")
    subprocess.run(["ffmpeg","-loglevel","error","-f","lavfi","-i","testsrc2=size=640x360:rate=25",
                    "-f","lavfi","-i","sine=frequency=440","-t","3","-c:v","libx264","-c:a","aac",
                    str(folder / "short.mp4")], check=True)
    policy = dict(auto_sync=True, playback="480p", editing="720p")
    project = api("POST", "/api/projects", json={"name":"新片", "directory":str(folder), "ingest":policy})["id"]
    root = f"/api/projects/{project}"
    def assets():
        return api("GET", root + "/assets")["items"]
    items = wait_for(assets, lambda data: len(data) == 2)
    still = next(it for it in items if it["title"] == "still.png")
    video = next(it for it in items if it["title"] == "short.mp4")
    owner.goto(base + "/#project?project=" + str(project))
    owner.locator("#projectNasButton").click()
    form = owner.locator("#projectNasForm")
    expect(form.locator("[name=auto_sync]")).to_be_checked()
    expect(form.locator("[name=editing]")).to_have_value("720p")
    form.screenshot(path=output / "intake.png")
    form.locator("button.primary").click()
    expect(form).to_be_hidden()
    # Establish the watcher's baseline and finish any bind-time scan first.
    time.sleep(6)
    (folder / "day").mkdir()
    (folder / "still.png").rename(folder / "day" / "renamed.png")
    Image.new("RGB", (400, 300), "#ffff00").save(folder / "new.png")
    items = wait_for(assets, lambda data: len(data) == 3)
    moved = next(it for it in items if it["id"] == still["id"])
    assert moved["title"] == "renamed.png" and moved["folder_id"], moved
    print("PASS auto first sync, new file, rename + move preserved project ID", flush=True)
    prefix = f"/api/asset-versions/{video['version_id']}"
    edit = wait_for(lambda: api("GET",prefix+"/editing-proxy"),lambda data:data["ready"])
    rev = api("POST",prefix+"/ticket")["playback_revision"]
    preview = wait_for(lambda: api("POST",prefix+"/playback/480p?revision="+rev),lambda data:data["status"]=="ready")
    assert client.get(preview["url"]).content[4:8] == b"ftyp" and edit["manifest"]
    print("PASS automatic playback + ProRes", flush=True)
    api("PUT",root+"/nas",json={"ingest":{"auto_sync":True}})
    clip = library.parent / "long.avi"
    subprocess.run(["ffmpeg","-loglevel","error","-f","lavfi","-i","testsrc2=size=960x540:rate=25",
                    "-f","lavfi","-i","sine=frequency=523","-t","35","-c:v","mpeg4","-q:v","8","-c:a","mp3",str(clip)],check=True)
    clip.rename(folder / clip.name)
    rows = wait_for(assets, lambda data: len(data)==4)
    long = next(it for it in rows if it["title"]=="long.avi")
    owner.reload()
    owner.locator(f'.asset-card[data-asset="{long["id"]}"] h3').click()
    with owner.expect_response("**/api/live-preview/*") as incoming:
        owner.get_by_text("立即试看", exact=False).click()
    assert incoming.value.status == 200
    wait_for(lambda: owner.evaluate("document.querySelector('[data-live-preview]')?.currentTime"), lambda t: t and t>.25, 12)
    info = owner.locator("[data-live-preview]").evaluate("v=>[v.videoWidth,v.videoHeight,v.currentTime]")
    assert info[0] and client.get(incoming.value.url).status_code == 404
    playing = api("GET", f"/api/assets/{long['id']}")["versions"][0]
    assert playing["proxy_status"] != "ready", "first decoded frame must precede the full proxy"
    owner.screenshot(path=output / "stream.png")
    print("PASS live FFmpeg decoded by browser, one-use access", info, flush=True)
    owner.reload()
    guests = [browser.new_page(viewport={"width":390,"height":844}) for _ in range(2)]
    def vote(tab, name, stars):
        tab.goto(base + link["url"])
        form = tab.locator(".public-field-editor")
        form.locator("summary").click()
        form.locator("[name=reviewer_name]").fill(name)
        form.locator("select").select_option(str(stars))
        form.locator("button").click()
        expect(form.locator("button")).to_be_hidden()
    vote(guests[0],"阿青",5)
    vote(guests[1],"阿蓝",3)
    for tab, stars in zip(guests, ("5", "3")):
        tab.reload()
        tab.locator(".public-field-editor summary").click()
        expect(tab.locator("[data-public-edit] select")).to_have_value(stars)
    sid = link["id"]
    rating_url = f"/api/shares/{sid}/ratings"
    result = api("GET",rating_url)
    assert result["total"]==2 and all(r["average"]==4 and r["votes"]==2 for r in result["items"]),result
    with zipfile.ZipFile(io.BytesIO(client.get(rating_url+"?export=true").content)) as book:
        names = book.read("xl/sharedStrings.xml").decode()
        assert "阿青" in names and "阿蓝" in names
    owner.goto(base + "/#deliveries")
    owner.locator(f'[data-delivery-id="{sid}"] [data-delivery-settings]').click()
    owner.locator("#toggleSelections").click()
    expect(owner.locator("#selectionRows")).to_contain_text("阿青")
    owner.locator("#deliverySelections").screenshot(path=output/"votes.png")
    vote(guests[1],"阿蓝",0)
    assert api("GET",rating_url)["items"][0]["votes"]==1
    print("PASS independent ratings, reload, aggregate, Excel, clearing", flush=True)
    checks = f"/api/shares/{sid}/preflight"
    report = api("GET", checks)
    assert report["ready"] == report["checked"] == 1 and report["active"], report
    assert "访客可以下载原件" in [x["text"] for x in report["issues"]]
    expect(owner.locator("#settingsPreflight")).to_contain_text("1 / 1")
    owner.locator("#settingsPreflight summary").click()
    owner.locator("#settingsPreflight").screenshot(path=output / "preflight.png")
    protected = api("POST",root+"/shares",json={"name":"水印检查", "asset_id":moved["id"],
                    "file_watermark":True,"watermark_text":"Demo","can_download":False,"access_code":"841063"})
    info = f"/api/shares/{protected['id']}/preflight"
    report = wait_for(lambda: api("GET",info), lambda r:r["ready"] == 1)
    assert report["protected"] and not report["can_download"]
    assert client.get(info+"?revision=stale").status_code == 409
    (folder / "day" / "renamed.png").rename(folder / "day" / "offline.png")
    report = api("GET",info)
    assert report["ready"]==0 and any(i["level"]=="block" for i in report["issues"]),report
    assert browser.new_page().request.get(base+info).status in (401,403)
    probe = api("POST",f"/api/shares/{sid}/probe",json={"origin":base})
    assert link["url"] not in probe["url"] and probe["qr"].startswith("data:image/png")
    status_url = f"/api/shares/{sid}/probe/" + probe["id"]
    assert not api("GET",status_url)["confirmed"]
    visitor = browser.new_page()
    visitor.goto(probe["url"])
    wait_for(lambda:api("GET",status_url), lambda r:r["confirmed"])
    assert client.get(f"/api/shares/{protected['id']}/probe/"+probe["id"]).status_code == 404
    print("PASS anonymous QR access check from separate browser context, cross-link denial")
    print("PASS preflight permissions, stamped derivative, stale state, offline source, guest denial",flush=True)
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path, required=True)
    opts = parser.parse_args()
    opts.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        try:
            with private_app(Path(tmp), extra_env={
                "NAS_AI_WATCH_ENABLED":"true", "NAS_AI_WATCH_POLL_SECONDS":"5",
                "NAS_AI_WATCH_DEBOUNCE_SECONDS":"1",
            }) as (client, base, library):
                browser = pw.chromium.launch(executable_path=opts.chromium)
                exercise(client, base, library, browser, opts.output)
                browser.close()
        finally:
            log = Path(tmp) / "server.log"
            if log.exists():
                (opts.output / "server.log").write_bytes(log.read_bytes())
