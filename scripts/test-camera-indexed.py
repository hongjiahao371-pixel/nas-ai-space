"""Pair indexed sibling movies and local uploads using a placeholder source, never a RAW decoder."""
import argparse
from pathlib import Path
import runpy
import secrets
import subprocess
import tempfile
import time

import httpx
from playwright.sync_api import expect, sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def check(client, base, library, browser, out):
    engine = browser.browser_type.name

    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        assert response.is_success, (response.status_code, response.text[:160])
        return response.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "editor", "display_name": "客户审阅", "password": secrets.token_urlsafe(24)})["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    folder = library / "camera"
    folder.mkdir()
    raw = folder / "Shot_001.XOCN"
    raw.write_bytes(b"Placeholder, not a decodable camera file.")
    for suffix in (".MP4", ".Mov"):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=320x180:rate=25", "-frames:v", "20", "-c:v", "libx264",
                        str(raw.with_suffix(suffix))], check=True)
    originals = {entry: entry.read_bytes() for entry in folder.iterdir()}
    lid = api("POST", "/api/libraries", json={"name": "Camera", "path": str(folder)})["id"]
    tid = api("POST", f"/api/libraries/{lid}/discover")["task_id"]
    for _ in range(200):
        if any(task["id"] == tid and task["status"] == "completed" for task in api("GET", "/api/tasks")):
            break
        time.sleep(.1)
    else:
        raise RuntimeError("Discovery timed out")
    file = next(row for row in api("GET", f"/api/files?library_id={lid}")["items"] if row["name"] == raw.name)
    pid = api("POST", "/api/projects", json={"name": "相机审阅"})["id"]
    asset = api("POST", f"/api/projects/{pid}/assets", json={"file_id": file["id"]})
    version = asset["cover_version_id"]
    endpoint = f"/api/asset-versions/{version}/camera-review"
    candidates = endpoint + "/candidates"
    assert httpx.get(base + candidates, trust_env=False).status_code in (401, 403)
    options = api("GET", candidates)
    assert {row["name"] for row in options} == {"Shot_001.MP4", "Shot_001.Mov"}
    assert all(set(row) == {"name", "size", "selection"} for row in options)
    body = {"selection": options[0]["selection"], "fps": "25", "frames": 20, "confirmed": True}
    for changes, status in [({"confirmed": False}, 422), ({"frames": 19}, 409),
                            ({"fps": "24"}, 409), ({"selection": "0"*64}, 409)]:
        assert client.post(candidates, json={**body, **changes}).status_code == status

    def current():
        return api("GET", f"/api/assets/{asset['id']}")["versions"][0]

    assert not current()["paired_frames"]
    print("PASS", engine, "discovery, no automatic use, confirmation, FPS/frame mismatch and stale selection", flush=True)
    page = browser.new_page(viewport={"width": 1360, "height": 900})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(15000)
    page.goto(base+"/assets/styles.css")
    page.evaluate("""t=>{localStorage.setItem('nasAiToken',t);
        localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
    page.goto(base + f"/#project?project={pid}&asset={asset['id']}")
    get = page.locator
    for attempt, selection in enumerate([options[0]["selection"], options[1]["selection"], ""]):
        get("#pairCamera").click()
        form = get("#cameraPairForm")
        picker = form.locator("[name=candidate]")
        expect(picker.locator("option")).to_have_count(3)
        expect(picker).to_have_value("")
        upload = form.locator("[name=movie]")
        expect(upload).to_be_visible()
        if selection:
            picker.select_option(selection)
            expect(upload).to_be_hidden()
        else:
            upload.set_input_files(raw.with_suffix(".MP4"))
        form.locator("[name=fps]").fill("25")
        check_box = form.locator("[name=confirmed]")
        check_box.check()
        form.locator("[name=frames]").fill("20")
        expect(check_box).not_to_be_checked()
        check_box.check()
        get("#cameraPairModal .modal-card").screenshot(path=out / f"{engine}-pair-{attempt}.png")
        with page.expect_response(lambda r: r.request.method == "POST" and endpoint in r.url, timeout=60000) as posted:
            form.locator("[type=submit]").click()
        response = posted.value
        assert response.status == 201, response.text()[:180]
        if selection:
            assert response.url.endswith("/candidates")
            assert len(response.request.post_data_buffer) < 256
        expect(get("#pairCamera")).to_contain_text("已配对")
        page.wait_for_function("()=>document.querySelector('#reviewCanvas video')?.readyState>=2")
        get("#reviewCanvas").screenshot(path=out / f"{engine}-team-{attempt}.png")
        paired = current()
        assert paired["paired_frames"] == 20 and paired["proxy_status"] == "ready"
        assert client.post(candidates, json=body).status_code == 409
        if attempt == 0:
            link = api("POST", f"/api/projects/{pid}/shares", json={
                "name": "QA", "asset_id": asset["id"], "version_id": version, "can_download": False})
            guest = browser.new_page(viewport={"width": 390, "height": 844})
            guest.goto(base + link["url"])
            guest.wait_for_function("()=>document.querySelector('.public-asset-stage video')?.readyState>=2")
            media = guest.locator(".public-asset-stage video")
            issued = media.evaluate("v=>v.src")
            assert media.evaluate("v=>v.videoWidth>0")
            guest.screenshot(path=out / f"{engine}-client.png")
            api("PUT", f"/api/shares/{link['id']}/enabled?enabled=false")
            assert client.get(issued).status_code == 403
            guest.close()
            print("PASS", engine, "client playback and revocation", flush=True)
        get("#pairCamera").click()
        page.get_by_role("button", name="确认解除配对", exact=True).click()
        expect(get("#pairCamera")).to_have_text("配对审阅视频")
        assert not current()["paired_frames"]
        assert all(path.read_bytes() == data for path, data in originals.items())
        print("PASS", engine, ["MP4", "MOV", "manual upload"][attempt],
              "team playback, duplicate refused, detach, original bytes", flush=True)
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", required=True)
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as pw:
        for engine in ([pw.chromium, pw.firefox] if args.firefox else [pw.chromium]):
            with tempfile.TemporaryDirectory() as folder, private_app(Path(folder).resolve()) as env:
                browser = engine.launch(**({"executable_path": args.chromium} if engine == pw.chromium else {}))
                try:
                    check(*env, browser, args.output)
                finally:
                    browser.close()
