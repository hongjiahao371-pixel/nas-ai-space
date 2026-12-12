"""Real guest frame controls and comment markers, using two MP4s in an isolated loopback service."""
import argparse
import runpy
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def seed(client, library, team=None):
    def api(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "producer", "display_name": "制作组", "password": secrets.token_urlsafe(24),
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = api("POST", "/api/projects", json={"name": "样片校对"})["id"]

    def upload(name, rate):
        video = library / name
        subprocess.run([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi",
            "-i", f"testsrc2=size=640x360:rate={rate}:duration=3", "-vf", "hue=h=n*20",
            "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", str(video),
        ], check=True)
        return api("POST", "/api/uploads", headers={"X-Filename": name}, content=video.read_bytes())["file"]["id"]

    asset = api("POST", f"/api/projects/{project}/assets", json={
        "title": "片尾动效", "file_id": upload("cut1.mp4", "30000/1001"),
    })
    aid, v1 = asset["id"], asset["cover_version_id"]
    if team is not None:
        team.update(token=token, route=f"/#project?project={project}&asset={aid}")
    v2 = api("POST", f"/api/assets/{aid}/versions", json={"file_id": upload("cut2.mp4", "25")})["id"]
    for _ in range(150):
        versions = api("GET", f"/api/assets/{aid}")["versions"]
        if all(v.get("frame_rate") for v in versions):
            break
        time.sleep(.2)
    else:
        raise AssertionError("Index did not report source frame rates")

    def mark(version, text, start, end=None, visibility="external"):
        return api("POST", f"/api/assets/{aid}/comments", json={
            "version_id": version, "visibility": visibility, "body": text,
            "time_start": start, "time_end": end, "comment_type": "range" if end else "point",
        })["id"]

    old = mark(v1, "初版客户留言", 1.001)
    mark(v2, "团队内部审阅", .7, visibility="team")
    last = mark(v2, "检查最后一帧", 2.96)
    first = mark(v2, "片头请保留", 0)
    middle = mark(v2, "转场提前两帧", 1.2, 1.8)
    twin = mark(v2, "检查同一帧的字幕安全区", 1.2)
    mark(v2, "超出时长的旧标记", 10)
    api("POST", f"/api/assets/{aid}/comments", json={
        "version_id": v2, "parent_id": middle, "body": "已收到", "visibility": "external",
    })

    def share(**options):
        return api("POST", f"/api/projects/{project}/shares", json={
            "asset_id": aid, "name": "片尾动效审阅", "can_download": False, **options,
        })["token"]

    public = share(can_view_versions=True, can_comment=True, visible_fields=["metadata"])
    readonly = share(version_id=v1, can_comment=False, visible_fields=[], layout="grid")
    client.headers.pop("Authorization")
    for key in (public, readonly):
        data = api("POST", f"/api/public/shares/{key}", json={})["assets"][0]
        assert "团队内部审阅" not in str(data)
        if key == readonly:
            assert [v["id"] for v in data["versions"]] == [v1]
            assert "frame_rate" not in data["versions"][0]
        else:
            rates = {v["id"]: v["frame_rate"] for v in data["versions"]}
            assert rates[v2] == 25 and abs(rates[v1] - 30000 / 1001) < .0001
    return public, readonly, v1, v2, old, first, middle, twin, last


def verify(client, base, library, chrome, output):
    team = {}
    public, readonly, v1, v2, old, first, middle, twin, last = seed(client, library, team)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={"width": 1380, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base + "/share/" + public)
        card = page.locator("[data-public-asset]")
        controls = card.locator(".public-frame-controls")
        video = card.locator(".public-asset-stage > video")
        back = controls.locator('[data-public-frame-step="-1"]')
        forward = controls.locator('[data-public-frame-step="1"]')
        code = controls.locator("[data-public-timecode]")
        picker = controls.locator("[data-public-cue-picker]")
        cues = controls.locator("[data-public-cue]")

        def position(seconds, label=None):
            page.wait_for_function("""s => {
                const m = document.querySelector('.public-asset-stage > video');
                return m && m.paused && m.readyState >= 2 && !m.seeking && Math.abs(m.currentTime - s) < .002;
            }""", arg=seconds, timeout=10_000)
            if label:
                expect(code).to_have_text(label)

        def frame_sample(player=video):
            return player.evaluate("""m => {
                const canvas = document.createElement('canvas');
                canvas.width = 16; canvas.height = 9;
                const c = canvas.getContext('2d');
                c.drawImage(m, 0, 0, 16, 9);
                return [...c.getImageData(0, 0, 16, 9).data];
            }""")

        def check_ids(ids):
            expect(cues).to_have_count(len(ids))
            assert cues.evaluate_all("items => items.map(b => Number(b.dataset.publicCue))") == ids

        def shot(name):
            if output:
                controls.evaluate("b => b.scrollIntoView({block:'center'})")
                page.screenshot(path=output / f"chromium-{name}.png")

        expect(controls).to_contain_text("25 fps")
        check_ids([first, middle, twin, last])
        expect(card).not_to_contain_text("团队内部审阅")
        expect(card).not_to_contain_text("初版客户留言")
        expect(back).to_be_disabled()
        forward.click()
        position(.04, "00:00:00:01")
        frame1 = frame_sample()
        forward.click()
        position(.08, "00:00:00:02")
        assert frame1 != frame_sample()
        back.click()
        position(.04, "00:00:00:01")
        assert frame1 == frame_sample()
        video.evaluate("m => { m.muted = true; return m.play(); }")
        page.wait_for_function("""() => {
            const m = document.querySelector('.public-asset-stage > video');
            return !m.paused && m.currentTime > .2 &&
                document.querySelector('[data-public-timecode]').textContent !== '00:00:00:01';
        }""")
        picker.select_option(str(middle))
        position(1.2, "00:00:01:05")
        controls.locator(f'[data-public-cue="{twin}"]').click()
        expect(picker).to_have_value(str(twin))
        forward.click()
        position(1.24, "00:00:01:06")
        shot("frame")
        form = card.locator("[data-public-comment-form]")
        form.locator("[data-public-current-time]").click()
        expect(form.locator('[name="time_start"]')).to_have_value("1.24")
        form.locator('[name="guest_name"]').fill("访客")
        form.locator("textarea").fill("这里调整为淡入")
        form.locator("button.primary").click()
        expect(cues).to_have_count(5)
        expect(picker).to_contain_text("这里调整为淡入")
        controls.locator(f'[data-public-cue="{last}"]').click()
        position(2.96, "00:00:02:24")
        expect(forward).to_be_disabled()
        controls.locator(f'[data-public-cue="{first}"]').click()
        position(0, "00:00:00:00")
        expect(back).to_be_disabled()
        card.locator(f'[data-public-version="{v1}"]').click()
        expect(controls).to_contain_text("29.97 fps")
        check_ids([old])
        cues.click()
        position(1.001, "00:00:01:00")
        sample = frame_sample()
        forward.click()
        position(31 * 1001 / 30000, "00:00:01:01")
        assert frame_sample() != sample
        back.press(",")
        position(1.001, "00:00:01:00")
        assert frame_sample() == sample
        shot("2997")
        card.locator(f'[data-public-version="{v2}"]').click()
        expect(controls).to_contain_text("25 fps")
        expect(cues).to_have_count(5)
        page.goto(base + "/share/" + readonly)
        expect(controls).to_contain_text("按 25 fps 估算")
        expect(form).to_have_count(0)
        check_ids([old])
        for width in (320, 390):
            page.set_viewport_size({"width": width, "height": 810})
            cues.click()
            position(1.001)
            forward.click()
            position(1.04)
            back.click()
            position(1)
            assert controls.evaluate("""bar => [document.documentElement, bar, ...bar.querySelectorAll('button,select')]
                .every(e => {const r=e.getBoundingClientRect(); return e.scrollWidth <= e.clientWidth + 1
                    && r.left>=-1 && r.right<=innerWidth+1})""")
            shot(str(width))
        # Reversing a frame step at 0.8 used to seek to 0.799999 in the team
        # player. Compare decoded frames, not just the displayed time.
        editor = browser.new_page(viewport={"width": 1440, "height": 960})
        editor.on("pageerror", lambda error: errors.append(str(error)))
        editor.goto(base + "/assets/styles.css")
        editor.evaluate("""t => {localStorage.setItem('nasAiToken', t);
            localStorage.setItem('nasAiOnboardingDismissed', '1')}""", team["token"])
        player = editor.locator("#reviewCanvas video")

        def at(seconds, timecode):
            editor.wait_for_function("""s => {
                const m = document.querySelector('#reviewCanvas video');
                return m && m.readyState >= 2 && m.paused && !m.seeking && Math.abs(m.currentTime-s)<.002;
            }""", arg=seconds)
            expect(editor.locator("#reviewTimecode")).to_have_text(timecode)

        for version, rate, start, code_now, code_next in (
            (v2, 25, .8, "00:00:00:20", "00:00:00:21"),
            (v1, 30000 / 1001, 1.001, "00:00:01:00", "00:00:01:01"),
        ):
            editor.goto(base + team["route"] + f"&version={version}&time={start}")
            expect(player).to_have_count(1)
            editor.wait_for_function("() => document.querySelector('#reviewCanvas video')?.readyState >= 2")
            at(start, code_now)
            sample = frame_sample(player)
            editor.locator("#stepForward").click()
            at(start + 1 / rate, code_next)
            assert frame_sample(player) != sample
            editor.locator("#stepBack").click()
            at(start, code_now)
            assert frame_sample(player) == sample
            if output:
                editor.screenshot(path=output / f"team-{round(rate)}.png")
            editor.goto(base + "/assets/styles.css")
        assert not errors, errors
        browser.close()
    print("PASS guest frame review: decoded frames, timecode, cues, permissions, versions, 320/390 px")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as temp, private_app(Path(temp)) as (client, url, lib):
        verify(client, url, lib, args.chromium, args.output)
