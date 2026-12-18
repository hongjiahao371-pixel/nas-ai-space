"""Run project proxy preparation with real media, Chromium and an isolated service."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import runpy
import secrets
import subprocess
import tempfile
import time
from zipfile import ZipFile

from playwright.sync_api import sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def exercise(client, base, library, browser, shots):
    def request(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    def wait(predicate):
        for _ in range(300):
            value = predicate()
            if value:
                return value
            time.sleep(.2)
        raise AssertionError("Timed out waiting for index or task")

    token = request("POST", "/api/auth/bootstrap", json={
        "username": "batch", "password": secrets.token_hex(18), "display_name": "测试",
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    for name, rate, code in [("day", "25", "01:00:00:00"), ("night", "30000/1001", "01:00:00;00")]:
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"testsrc2=size=1280x720:rate={rate}:duration=1", "-f", "lavfi", "-i",
                        "sine=duration=1", "-c:v", "libx264", "-threads", "2", "-c:a", "aac",
                        "-timecode", code, str(library / (name + ".mov"))], check=True, timeout=30)
    (library / "old.mov").write_bytes((library / "day.mov").read_bytes())
    (library / "offline.mov").write_bytes((library / "night.mov").read_bytes())
    lib = next((x for x in request("GET", "/api/libraries") if x["path"] == str(library)), None)
    lib = lib or request("POST", "/api/libraries", json={"name": "剪辑", "path": str(library)})
    request("POST", f"/api/libraries/{lib['id']}/discover")

    def files():
        entries = request("GET", f"/api/files?library_id={lib['id']}")["items"]
        return len(entries) == 5 and {x["name"]: x["id"] for x in entries}

    ids = wait(files)
    project = request("POST", "/api/projects", json={"name": "样片代理"})["id"]
    path = f"/api/projects/{project}/assets"
    assets = [request("POST", path, json={"file_id": ids[name], "title": title}) for name, title in (
        ("old.mov", "日景"), ("night.mov", "夜景"), ("tone.wma", "录音"), ("offline.mov", "离线机位"),
    )]
    old = assets[0]["cover_version_id"]
    current = request("POST", f"/api/assets/{assets[0]['id']}/versions", json={"file_id": ids["day.mov"]})["id"]
    (library / "offline.mov").unlink()
    originals = {file.name: hashlib.sha256(file.read_bytes()).digest() for file in library.iterdir() if file.is_file()}
    batch = path + "/proxies"
    args = {"asset_ids": [a["id"] for a in assets], "purpose": "editing", "profile": "720p"}
    bad = {**args, "asset_ids": [assets[0]["id"], 9999999]}
    assert client.post(batch, json=bad).status_code == 409
    assert client.post(batch, json={**args, "profile": "480p"}).status_code == 400
    user = {"username": "reader", "display_name": "只读", "password": secrets.token_hex(14)}
    uid = request("POST", "/api/users", json=user)["id"]
    request("PUT", f"/api/projects/{project}/members", json={"user_id": uid, "role": "viewer"})
    reader = request("POST", "/api/auth/login", json=user)["token"]
    client.cookies.clear()
    denied = client.post(batch, json=args, headers={"Authorization": "Bearer " + reader})
    assert denied.status_code in (403, 404)
    assert not any(t["type"] == "editing_proxy" for t in request("GET", "/api/tasks"))
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto(base + "/assets/styles.css")
    page.evaluate("""token => { localStorage.setItem('nasAiToken',token);
        localStorage.setItem('nasAiOnboardingDismissed','1'); }""", token)
    page.goto(f"{base}/#project?project={project}")
    page.locator("#selectProjectPage").check()
    for purpose, profile in [("playback", "480p"), ("editing", "720p"), ("editing", "1080p")]:
        page.locator("#batchProxyOpen").click()
        page.locator("#batchProxyForm [name=purpose]").select_option(purpose)
        page.locator("#batchProxyForm [name=profile]").select_option(profile)
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=shots / "batch-options.png")
        with page.expect_response(lambda response: response.url.endswith(batch)) as pending:
            page.locator("#batchProxyForm button").click()
        result = pending.value.json()
        assert result["counts"] == {"queued": 2, "ready": 0, "existing": 0, "skipped": 1, "unavailable": 1}, result
        assert {item["version_id"] for item in result["items"] if "task_id" in item} == {
            current, assets[1]["cover_version_id"],
        }
        page.locator("#batchProxyResult").wait_for()
        if shots:
            page.set_viewport_size({"width": 390, "height": 844})
            page.screenshot(path=shots / "batch-mobile.png")
            page.set_viewport_size({"width": 1440, "height": 900})
        payload = {**args, "purpose": purpose, "profile": profile}
        repeated = request("POST", batch, json=payload)["counts"]
        assert repeated["existing"] + repeated["ready"] == 2
        task_ids = {item["task_id"] for item in result["items"] if "task_id" in item}

        def completed():
            tasks = [t for t in request("GET", "/api/tasks") if t["id"] in task_ids]
            assert not any(t["status"] == "failed" for t in tasks), [t.get("error") for t in tasks]
            return sum(t["status"] == "completed" for t in tasks) == 2

        wait(completed)
        assert request("POST", batch, json=payload)["counts"]["ready"] == 2
        if purpose == "editing":
            page.locator("#checkBatchProxies").click()
            page.locator("#downloadBatchProxies:enabled").wait_for(timeout=6000)
            if shots:
                page.set_viewport_size({"width": 390, "height": 844})
                page.screenshot(path=shots / "ready-mobile.png")
                page.set_viewport_size({"width": 1440, "height": 900})
            with page.expect_download(timeout=6000) as event:
                page.locator("#downloadBatchProxies").click()
            with ZipFile(event.value.path()) as archive:
                assert archive.testzip() is None
                raw_list = archive.read("manifest.json")
                assert str(library).encode() not in raw_list
                manifest = json.loads(raw_list)
                assert len(manifest) == 2 and len({item["path"].split("/")[0] for item in manifest}) == 2
                movies = {item["version_id"]: archive.read(item["path"]) for item in manifest}
            assert client.get(event.value.url).status_code == 404
            check = {"version_ids": list(movies), "profile": profile}
            inspect_url = batch + "/inspect"
            assert client.post(inspect_url, json=check, headers={"Authorization":"Bearer "+reader}).status_code == 403
            assert client.post(inspect_url, json={**check, "version_ids":[old]}).status_code == 409
            ready = request("POST", inspect_url, json=check)["items"]
            assert all(item["writable"] for item in ready)
            package = {**check, "revisions": [item["revision"] for item in ready]}
            assert client.post(batch + "/download", json={**package, "revisions":["0"*24]*2}).status_code == 409
            sidecar = f"/api/asset-versions/{current}/editing-proxy/sidecar"
            assert client.post(sidecar, json={"profile":profile, "expected_revision":"0"*24}).status_code == 409
            assert client.post(sidecar, json={"profile":profile}, headers={"Authorization":"Bearer "+reader}).status_code == 403
            targets = {}
            for vid, frames, timecode in [(current, 25, "01:00:00:00"), (assets[1]["cover_version_id"], 30, "01:00:00;00")]:
                url = request("POST", f"/api/asset-versions/{vid}/editing-proxy/download", json={"profile": profile})["url"]
                with ZipFile(io.BytesIO(client.get(url).content)) as archive:
                    video = next(name for name in archive.namelist() if name.endswith(".mov"))
                    assert archive.read(video) == movies[vid]
                    targets[vid] = library / video
                    # Read the QuickTime timecode track from a seekable file.
                    with tempfile.NamedTemporaryFile(suffix=".mov") as local:
                        local.write(archive.read(video))
                        local.flush()
                        raw = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                                                      "-of", "json", local.name])
                    streams = json.loads(raw)["streams"]
                    stream = next(s for s in streams if s["codec_type"] == "video")
                    assert stream["codec_name"] == "prores" and int(stream["nb_frames"]) == frames
                    codes = {s.get("tags", {}).get("timecode") for s in streams} - {None}
                    assert codes == {timecode}, codes
                    assert stream["avg_frame_rate"] == ("25/1" if frames == 25 else "30000/1001")
                    assert any(s["codec_type"] == "audio" for s in streams)
            conflict = profile == "1080p"
            if conflict:
                targets[current].parent.mkdir(parents=True)
                targets[current].write_bytes(b"existing")
            page.locator("#writeBatchProxies").click()
            page.locator("#dialogConfirm").click()
            expected = "写入成功 1 项，失败 1 项" if conflict else "写入成功 2 项，失败 0 项"
            page.get_by_text(expected, exact=True).wait_for(timeout=6000)
            for vid, target in targets.items():
                assert target.read_bytes() == (b"existing" if conflict and vid == current else movies[vid])
            assert not request("GET", f"/api/asset-versions/{old}/editing-proxy?profile={profile}")["ready"]
        page.locator("#batchProxyModal [data-close]").click()
        print(purpose, profile, result["counts"], flush=True)
    twin = request("POST", path, json={"file_id": ids["day.mov"], "title": "同名日景"})
    pair = {"version_ids": [current, twin["cover_version_id"]], "profile":profile}
    request("POST", batch, json={**payload,"asset_ids":[twin["id"]]})
    def twins_ready():
        items = request("POST", inspect_url, json=pair)["items"]
        return all(r["status"] == "ready" for r in items) and [r["revision"] for r in items]
    pair["revisions"] = wait(twins_ready)
    members = f"/api/projects/{project}/members"
    request("PUT", members, json={"user_id":uid, "role":"editor"})
    editor = {"Authorization":"Bearer " + reader}
    access = request("POST", inspect_url, json={k:pair[k] for k in ("version_ids","profile")}, headers=editor)
    assert not any(row["writable"] for row in access["items"])
    revoked = request("POST", batch + "/download", json=pair, headers=editor)["url"]
    request("PUT", members, json={"user_id":uid, "role":"viewer"})
    assert client.get(revoked).status_code == 403
    assert client.get(revoked).status_code == 404
    link = request("POST", batch + "/download", json=pair)["url"]
    with ZipFile(io.BytesIO(client.get(link).content)) as archive:
        assert len({p for p in archive.namelist() if p.endswith("/day.mov")}) == 2
    link = request("POST", batch + "/download", json=pair)["url"]
    request("POST", f"/api/assets/{twin['id']}/versions", json={"file_id":ids["night.mov"]})
    assert client.get(link).status_code == 409
    print("Same-name proxies, ticket invalidation, permissions and sidecar conflict verified", flush=True)
    assert originals == {file.name: hashlib.sha256(file.read_bytes()).digest() for file in library.iterdir() if file.is_file()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp), extra_env={
        "NAS_AI_MUTATION_ROOTS": f"{Path(tmp)}/library={Path(tmp)}/library"
    }) as service, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=options.chromium)
        try:
            exercise(*service, browser, options.screenshots)
        finally:
            browser.close()
