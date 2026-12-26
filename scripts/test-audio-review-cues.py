"""Exercise real browser controls in a private loopback service (Python Playwright, FFmpeg).

Run from this checkout with the app dependencies installed:
  python -m pip install playwright
  python -m playwright install chromium
  python scripts/test-audio-review-cues.py [--chromium /path/to/chrome]
No NAS, existing library, credentials or cloud services are used.
"""

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree as ET

import httpx
from playwright.sync_api import expect, sync_playwright


@contextmanager
def private_app(work, *, extra_env=None, bind_port=0):
    root = Path(__file__).resolve().parents[1]
    lib = work / "library"
    lib.mkdir()
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=523:duration=5",
            "-c:a",
            "wmav2",
            str(lib / "tone.wma"),
        ],
        check=True,
    )
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", bind_port))
        port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        env = {k: v for k, v in os.environ.items() if not k.startswith("NAS_AI_")}
        env.update(
            NAS_AI_API_TOKEN=secrets.token_hex(24),
            NAS_AI_DATA_DIR=str(work / "data"),
            NAS_AI_SCAN_ROOT=str(lib),
            NAS_AI_QDRANT_URL="http://127.0.0.1:1",
            NAS_AI_AUTO_INDEX_ENABLED="false",
            NAS_AI_WATCH_ENABLED="false",
            NAS_AI_MULTIMODAL_ENABLED="false",
            NAS_AI_AUTOMATIC_BACKUP_ENABLED="false",
            NO_PROXY="*",
            no_proxy="*",
        )
        if extra_env:
            env.update(extra_env)
        with (work / "server.log").open("wb") as log:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "app.main:app",
                    "--fd",
                    str(sock.fileno()),
                    "--no-access-log",
                ],
                cwd=root,
                env=env,
                pass_fds=[sock.fileno()],
                stdout=log,
                stderr=log,
            )
            try:
                with httpx.Client(base_url=base, trust_env=False, timeout=20) as client:
                    for _ in range(100):
                        if proc.poll() is not None:
                            raise RuntimeError("isolated service did not start")
                        try:
                            if (
                                client.get("/api/health", timeout=0.5).status_code
                                == 200
                            ):
                                break
                        except httpx.RequestError:
                            pass
                        time.sleep(0.1)
                    else:
                        raise RuntimeError("isolated service did not become ready")
                    yield client, base, lib
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def expect_position(media, seconds):
    expect(media).to_be_visible(timeout=40_000)
    media.evaluate(
        """async (media, seconds) => {
            const end = performance.now() + 10_000;
            while (performance.now() < end) {
                const target = seconds ?? media.duration;
                if (media.readyState >= 1 && !media.seeking &&
                    Math.abs(media.currentTime - target) < 0.09) return;
                await new Promise(resolve => setTimeout(resolve, 40));
            }
            throw Error('Expected ' + (seconds ?? media.duration) + 's, got ' + media.currentTime);
        }""",
        seconds,
    )


def mark_frame(page, media, start, button, *, draw):
    media.evaluate("(m, t) => { m.pause(); m.currentTime = t; }", start)
    expect_position(media, start)
    button.click()
    media.scroll_into_view_if_needed()
    rect = media.bounding_box()
    x = rect["x"] + rect["width"] * 0.46
    y = rect["y"] + rect["height"] * 0.40
    if draw:
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + 20, y - 12, steps=4)
        page.mouse.move(x + 35, y, steps=4)
        page.mouse.up()
    else:
        page.mouse.click(x, y)


def verify_video_feedback(request, base, lib, pid, team, guest):
    clip = lib / "frame-review.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi",
        "-i", "testsrc2=size=320x180:rate=30000/1001:duration=4",
        "-f", "lavfi", "-i", "aevalsrc=sin(2*PI*431*t)|sin(2*PI*683*t):s=48000:d=4:c=stereo",
        "-c:a", "aac", "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", "-timecode", "01:00:59;00", str(clip),
    ], check=True)
    fid = request("POST", "/api/uploads", headers={"X-Filename": clip.name}, content=clip.read_bytes())["file"]["id"]
    asset = request("POST", f"/api/projects/{pid}/assets", json={"file_id": fid, "title": "Time range"})
    aid, vid = asset["id"], asset["cover_version_id"]
    other = request("POST", f"/api/assets/{aid}/versions", json={"file_id": fid, "label": "Alternate cut"})["id"]
    request("PATCH", f"/api/asset-versions/{vid}", json={"make_current": True})
    share = request("POST", f"/api/projects/{pid}/shares", json={
        "asset_id": aid, "can_view_versions": True, "name": "Frame review", "can_comment": True, "can_download": False,
    })
    guest.goto(base + "/share/" + share["token"])
    form = guest.locator("[data-public-comment-form]")
    video = guest.locator(".public-asset-stage video")
    stroke = guest.locator("[data-public-drawing] polyline")
    expect_position(video, 0)
    start = 37 * 1001 / 30000
    end = 66 * 1001 / 30000
    mark_frame(guest, video, start, form.locator("[data-public-draw]"), draw=True)
    mark_frame(guest, video, start, form.locator("[data-public-anchor]"), draw=False)
    expect(stroke).to_have_count(1)
    expect(guest.locator(".comment-pin.pending")).to_have_count(1)
    expect(form.locator("[name=time_start]")).to_have_value("1.235")
    video.evaluate("(m, t) => m.currentTime = t", end)
    expect_position(video, end)
    form.locator("[data-public-end-time]").click()
    expect(form.locator("[name=time_end]")).to_have_value("2.202")
    form.locator("[name=guest_name]").fill("Frame reviewer")
    form.locator("[name=body]").fill("Track this area during this interval")
    guest.locator(f"[data-public-version='{other}']").click()
    expect(stroke).to_have_count(0)
    expect(guest.locator(".comment-pin.pending")).to_have_count(0)
    expect(form.locator("[name=body]")).to_be_empty()
    expect(form.locator("[name=time_start]")).to_be_empty()
    guest.locator(f"[data-public-version='{vid}']").click()
    expect_position(video, end)
    expect(stroke).to_have_count(1)
    expect(guest.locator(".comment-pin.pending")).to_have_count(1)
    expect(form.locator("[name=body]")).to_have_value("Track this area during this interval")
    expect(form.locator("[name=time_start]")).to_have_value("1.235")
    expect(form.locator("[name=time_end]")).to_have_value("2.202")
    form.get_by_role("button", name="发布意见").click()
    comment = guest.locator("[data-public-review]").filter(has_text="Track this area")
    jump = comment.locator("[data-jump-public-comment]")
    expect(jump).to_have_text("查看画面标记 · 0:01.235 – 0:02.202")
    stored = request("GET", f"/api/assets/{aid}")["comments"]
    assert len(stored) == 1
    review = stored[0]
    assert (review["time_start"], review["time_end"], review["version_id"]) == (1.235, 2.202, vid)
    assert len(review["drawing"]) == 1 and review["drawing"][0]["space"] == "media"
    assert abs(review["x"] - .46) < .02 and abs(review["y"] - .40) < .02
    guest.reload()
    jump.click()
    expect_position(video, 1.235)
    expect(stroke).to_have_count(1)
    for frame, expected_marks in ((36, 0), (38, 1), (65, 1), (67, 0)):
        seconds = frame * 1001 / 30000
        video.evaluate("(m, t) => m.currentTime = t", seconds)
        expect_position(video, seconds)
        expect(stroke).to_have_count(expected_marks)
        expect(guest.locator(".comment-pin")).to_have_count(expected_marks)

    team.goto(base + f"/#project?project={pid}&asset={aid}&version={vid}&comment={review['id']}")
    video = team.locator("#reviewCanvas video")
    form = team.locator("#reviewCommentForm")
    expect_position(video, 1.235)
    team_jump = team.locator(f"[data-jump-review-comment='{review['id']}']")
    expect(team_jump).to_have_text("查看画面标记 · 0:01.235 – 0:02.202")
    expect(team.locator("#annotationLayer polyline")).to_have_count(1)
    mark_frame(team, video, start, team.locator("#toggleDraw"), draw=True)
    expect(form.locator("[name=time_start]")).to_have_value("1.235")
    video.evaluate("m => m.currentTime = 2.5")
    expect_position(video, 2.5)
    form.locator("[name=body]").fill("Brush time stays at the frame I marked")
    form.get_by_role("button", name="发布意见").click()
    expect(team.locator("[data-review-comment]").filter(has_text="Brush time stays")).to_be_visible()
    saved = next(c for c in request("GET", f"/api/assets/{aid}")["comments"] if "Brush time stays" in c["body"])
    assert saved["time_start"] == 1.235 and len(saved["drawing"]) == 1
    expect(team.locator("#toggleDraw")).to_have_attribute("aria-pressed", "false")

    team.locator("#exportFilteredReview").click()
    export = team.locator("#reviewExportForm")
    export.locator("[name=format]").select_option("premiere")
    export.locator("[name=scope]").select_option("external")
    export.locator("[name=media_folder]").fill(str(lib))
    with team.expect_download() as download:
        export.get_by_role("button", name="导出", exact=True).click()
    sequence = ET.parse(download.value.path()).getroot().find("sequence")
    reference = sequence.find(".//file")
    assert Path(unquote(urlsplit(reference.findtext("pathurl")).path)).samefile(clip)
    assert reference.findtext("timecode/string") == "01:00:59;00"
    tracks = sequence.findall("media/audio/track")
    assert [track.findtext("clipitem/sourcetrack/trackindex") for track in tracks] == ["1", "2"]
    assert all(track.get("premiereTrackType") == "Stereo" for track in tracks)
    assert all(track.find("clipitem/file").get("id") == reference.get("id") for track in tracks)
    assert sequence.findtext("timecode/frame") == "0"
    assert [(m.findtext("in"), m.findtext("out")) for m in sequence.findall("marker")] == [("37", "66")]

    verify_guest_attachment_retry(request, guest, aid, clip)
    verify_attachment_playback(request, team, guest, pid, aid, vid, lib)


def verify_guest_attachment_retry(request, page, asset_id, clip):
    frame = clip.with_name("review-frame.png")
    page.locator(".public-asset-stage").first.screenshot(path=frame)
    attempts = []

    def interrupted(route):
        name = unquote(route.request.headers["x-filename"])
        attempts.append(name)
        if attempts.count(name) == 1:
            if name == frame.name:
                # The server committed this file before the receipt was lost.
                assert route.fetch().status == 201
            route.abort("failed")
        else:
            route.continue_()

    page.route("**/comments/*/attachments", interrupted)
    form = page.locator("[data-public-comment-form]")
    form.locator("[name=guest_name]").fill("QA")
    message = "Image and video attachments"
    form.locator("textarea").fill(message)
    form.locator("input[type=file]").set_input_files([frame, clip])
    form.locator("button.primary").click()
    pending = page.locator("[data-review-uploads] .attachment-upload-row")
    expect(pending).to_have_count(1)
    expect(pending).to_contain_text(clip.name)
    expect(page.locator(".public-comment").filter(has_text=message).locator("img.comment-attachment-image")).to_be_visible()
    page.reload()
    picker = page.locator("[data-pick-attachment]")
    expect(picker).to_have_count(1)
    picker.set_input_files(clip)
    expect(pending).to_have_count(0)
    thread = page.locator(".public-comment").filter(has_text=message)
    expect(thread).to_have_count(1)
    expect(thread.locator("img.comment-attachment-image")).to_be_visible()
    expect(thread.locator("video.comment-attachment-video")).to_be_visible()
    matches = [c for c in request("GET", f"/api/assets/{asset_id}")["comments"] if c["body"] == message]
    assert len(matches) == 1
    assert sorted(a["original_name"] for a in matches[0]["attachments"]) == sorted([frame.name, clip.name])
    assert attempts == [frame.name, clip.name, clip.name]
    page.unroute("**/comments/*/attachments", interrupted)
    print("Review attachment retry: saved image receipt, interrupted video and reload recovery verified")


def verify_attachment_playback(request, team, page, project_id, asset_id, version_id, lib):
    source = lib / "camera.mov"
    subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=192x108:r=25:d=2",
        "-f", "lavfi", "-i", "sine=frequency=523:duration=2", "-c:a", "pcm_s16le", "-c:v", "prores_ks",
        "-threads", "1", "-pix_fmt", "yuv422p10le", str(source),
    ], check=True)
    comment = request("POST", f"/api/assets/{asset_id}/comments", json={
        "body": "Camera review clip", "version_id": version_id, "visibility": "external",
    })
    request("POST", f"/api/comments/{comment['id']}/attachments", headers={"X-Filename": source.name},
            content=source.read_bytes())
    page.reload()
    video = page.locator(f'[data-public-review="{comment["id"]}"] video.comment-attachment-video')
    expect(video).to_be_visible()
    # Some Chromium builds accept the sound track even when they cannot display the picture.
    expect(video).to_have_js_property("videoWidth", 192, timeout=45_000)
    video.evaluate("async v => { v.muted=true; await v.play(); }")
    video.evaluate("""async v => {
        const limit = performance.now() + 5000;
        while (v.currentTime < 0.12 && performance.now() < limit) await new Promise(r => setTimeout(r, 40));
        if (v.currentTime < 0.12) throw Error('Comment video did not play');
    }""")
    video.evaluate("v => {v.pause(); v.currentTime=1.2}")
    expect_position(video, 1.2)
    expect(page.get_by_role("link", name="下载原附件")).to_have_count(0)
    original = video.get_attribute("data-original")
    assert page.request.get(urljoin(page.url, original)).body() == source.read_bytes()
    assert page.request.get(urljoin(page.url, video.get_attribute("src")), headers={"Range": "bytes=0-63"}).status == 206
    team.goto(urljoin(page.url, f"/#project?project={project_id}&asset={asset_id}"))
    row = team.locator(f'[data-review-comment="{comment["id"]}"]')
    with team.expect_download() as download:
        row.get_by_role("link", name="下载原附件").click()
    saved = download.value
    assert saved.suggested_filename == source.name and Path(saved.path()).read_bytes() == source.read_bytes()
    print("Comment attachment: ProRes picture, playback, seek, range and original download verified")


def verify(c, base, lib, chrome):
    def request(method, url, **kwargs):
        resp = c.request(method, url, **kwargs)
        resp.raise_for_status()
        return resp.json()

    token = request(
        "POST",
        "/api/auth/bootstrap",
        json={
            "username": "audio-qa",
            "display_name": "QA",
            "password": secrets.token_urlsafe(30),
        },
    )["token"]
    c.headers["Authorization"] = "Bearer " + token
    c.cookies.clear()
    library = next(
        (i for i in request("GET", "/api/libraries") if i["path"] == str(lib)), None
    ) or request("POST", "/api/libraries", json={"path": str(lib), "name": "QA"})
    request("POST", f"/api/libraries/{library['id']}/discover")
    for _ in range(80):
        rows = request("GET", f"/api/files?library_id={library['id']}")["items"]
        if len(rows) == 1:
            break
        time.sleep(0.2)
    assert len(rows) == 1 and rows[0]["name"] == "tone.wma"
    fid = rows[0]["id"]
    pid = request("POST", "/api/projects", json={"name": "Audio cues"})["id"]
    a = request(
        "POST", f"/api/projects/{pid}/assets", json={"file_id": fid, "title": "Tone"}
    )
    s = request(
        "POST",
        f"/api/projects/{pid}/shares",
        json={
            "asset_id": a["id"],
            "version_id": a["cover_version_id"],
            "name": "Guest QA",
            "can_comment": True,
            "can_download": False,
        },
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=chrome, args=["--autoplay-policy=no-user-gesture-required"]
        )
        with browser.new_context() as team:
            team.add_init_script(
                'localStorage.setItem("nasAiToken",'
                + json.dumps(token)
                + ');localStorage.setItem("nasAiOnboardingDismissed","1")'
            )
            page = team.new_page()
            for target, expected in ((2.25, 2.25), (0, 0), (120, None)):
                page.goto("about:blank")
                page.goto(base + f"/#library?file={fid}&time={target}")
                expect_position(page.locator("#filePreview audio"), expected)
            page.goto("about:blank")
            page.goto(
                base
                + f"/#project?project={pid}&asset={a['id']}&version={a['cover_version_id']}&time=1.75"
            )
            expect_position(page.locator("#reviewCanvas audio"), 1.75)
        with browser.new_context() as guest:
            page = guest.new_page()
            page.goto(base + "/share/" + s["token"])
            el = page.locator(".public-asset-stage audio")
            expect(el).to_be_visible(timeout=40000)
            el.evaluate("""async media => {
                media.muted = true;
                await media.play();
                media.pause();
                media.currentTime = 2.25;
            }""")
            expect_position(el, 2.25)
            form = page.locator("[data-public-comment-form]")
            expect(form.locator("[data-public-anchor]")).to_be_hidden()
            expect(form.locator("[data-public-draw]")).to_be_hidden()
            form.locator("[data-public-current-time]").click()
            expect(form.locator("[name=time_start]")).to_have_value("2.25")
            form.locator("[name=guest_name]").fill("QA")
            form.locator("[name=body]").fill("Return to this sound")
            form.get_by_role("button", name="发布意见").click()
            marker = page.locator("[data-jump-public-comment]").first
            expect(marker).to_be_visible()
            page.reload()
            marker.click()
            expect_position(el, 2.25)
            form = page.locator("[data-public-comment-form]")
            page.locator("[data-reply-public]").first.click()
            expect(form.locator("[data-public-current-time]")).to_be_disabled()
            form.locator("[data-public-cancel-context]").click()
            expect(form.locator("[data-public-current-time]")).to_be_enabled()
        with browser.new_context() as team, browser.new_context() as guest:
            team.add_init_script(
                'localStorage.setItem("nasAiToken",' + json.dumps(token)
                + ');localStorage.setItem("nasAiOnboardingDismissed","1")'
            )
            verify_video_feedback(request, base, lib, pid, team.new_page(), guest.new_page())
        browser.close()


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--chromium")
    opts = args.parse_args()
    with (
        tempfile.TemporaryDirectory(prefix="nas-audio-review-") as folder,
        private_app(Path(folder)) as (c, base, lib),
    ):
        verify(c, base, lib, opts.chromium)
    print(
        "Audio library cues (cold/zero/end), project cue, guest comment save, reload and replies, video brush, pin, range, saved frame and cross-role jump verified"
    )
