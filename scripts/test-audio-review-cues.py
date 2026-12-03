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

import httpx
from playwright.sync_api import expect, sync_playwright


@contextmanager
def private_app(work):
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
        sock.bind(("127.0.0.1", 0))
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
        "Audio library cues (cold/zero/end), project cue, guest comment save, reload, jump and reply controls: verified"
    )
