"""Exercise real project XML exports, nested local files and name collisions on loopback."""
import argparse
from fractions import Fraction
import io
import json
import runpy
import secrets
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from playwright.sync_api import expect, sync_playwright


def seed(c, lib):
    def api(method, path, **kwargs):
        r = c.request(method, path, **kwargs)
        r.raise_for_status()
        return r.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "reviewer", "display_name": "后期", "password": secrets.token_urlsafe(24)})["token"]
    c.headers["Authorization"] = "Bearer " + token
    c.cookies.clear()
    pid = api("POST", "/api/projects", json={"name": "海岸线交付"})["id"]
    clips = lib.parent / "Edit #100% & 素材"
    for i, (rate, code) in enumerate([("25", "01:00:00:00"), ("30000/1001", "02:00:00;00")], 1):
        source = lib / str(i) / "A001.mov"
        source.parent.mkdir()
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        f"testsrc2=size=320x180:duration=2:rate={rate}", "-f", "lavfi", "-i",
                        "sine=duration=2:sample_rate=48000", "-c:v", "libx264", "-threads", "1",
                        "-c:a", "pcm_s16le", "-timecode", code, str(source)], check=True)
        dest = clips / f"机位 {i}"
        dest.mkdir(parents=True)
        shutil.copyfile(source, dest / source.name)
    library = next((r for r in api("GET", "/api/libraries") if r["path"] == str(lib)), None)
    library = library or api("POST", "/api/libraries", json={"path": str(lib), "name": "素材盘"})
    api("POST", f"/api/libraries/{library['id']}/discover")
    for _ in range(100):
        files = [f for f in api("GET", f"/api/files?library_id={library['id']}")["items"] if f["kind"] == "video"]
        if len(files) == 2:
            break
        time.sleep(.15)
    assert len(files) == 2
    files.sort(key=lambda f: f["size"])
    assert files[0]["size"] == (clips / "机位 1/A001.mov").stat().st_size < files[1]["size"]
    ids = []
    for i, src in enumerate(files, 1):
        asset = api("POST", f"/api/projects/{pid}/assets", json={"file_id": src["id"], "title": f"海岸线 · 机位 {i}"})
        aid, vid = asset["id"], asset["cover_version_id"]
        ids.append((aid, vid))
        api("POST", f"/api/assets/{aid}/comments", json={"visibility": "external", "version_id": vid,
            "body": f"镜头 {i} 的意见", "time_start": 1 if i == 1 else 1.001})
    return token, pid, ids, clips


def verify_download(data, fmt, folder):
    paths = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert len(archive.namelist()) == 2 and "media.json" not in archive.namelist()
        for entry in archive.namelist():
            xml = ET.fromstring(archive.read(entry))
            if fmt == "premiere":
                url = xml.findtext(".//file/pathurl")
                assert xml.find(".//audio/track/clipitem") is not None
                code = xml.findtext(".//sequence/timecode/string")
                drop = xml.findtext(".//sequence/timecode/displayformat")
            else:
                url = xml.find(".//media-rep").get("src")
                seq = xml.find(".//sequence")
                drop, code = seq.get("tcFormat"), seq.get("tcStart")
            parsed = urlsplit(url)
            assert parsed.scheme == "file" and not parsed.query and not parsed.fragment
            path = unquote(parsed.path)
            i = 1 if "机位 1/" in path else 2
            assert path == folder + f"/机位 {i}/A001.mov", path
            assert f"镜头 {i} 的意见" in ET.tostring(xml, encoding="unicode")
            assert drop == ("NDF" if i == 1 else "DF")
            if fmt == "premiere":
                assert code == ("01:00:00:00" if i == 1 else "02:00:00;00")
            else:
                assert code == ("3600s" if i == 1 else "8999991/1250s"), code
            paths.append(path)
    assert len(set(paths)) == 2
    return paths


def verify(c, base, lib, chrome, out):
    token, pid, ids, clips = seed(c, lib)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        errors, requests, saved = [], [], []

        def session(width, height):
            page = browser.new_page(viewport={"width": width, "height": height}, accept_downloads=True)
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("request", lambda r: requests.append(unquote(r.url) + (r.post_data or "")))
            page.on("download", lambda d: saved.append(d.suggested_filename))
            page.goto(base + "/assets/styles.css")
            page.evaluate("""t=>{localStorage.setItem('nasAiToken',t);localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
            page.goto(base + f"/#project?project={pid}")
            form = page.locator("#reviewExportForm")
            panel = page.locator("#reviewMediaPlan")
            return (page, form, panel, panel.locator(".relink-list input"),
                    form.locator("[name=media_folder]"), form.locator("button.primary"))

        def select_folder(root):
            with page.expect_file_chooser() as chooser:
                panel.locator("#pickReviewFolder").click()
            chooser.value.set_files(root)
            expect(panel.locator("[data-relink-status]")).to_contain_text(root.name)
            assert panel.locator("input[type=file]").input_value() == ""

        def snapshot(name):
            if out:
                page.screenshot(path=out / (name + ".png"))

        def open_export(fmt, folder):
            page.locator("#exportReviewFormats").click()
            form.locator("[name=format]").select_option(fmt)
            form.locator("[name=timeline_origin]").select_option("source")
            directory.fill(folder)
            expect(submit).to_have_text("核对原片")
            submit.click()
            expect(panel).to_be_visible()
            expect(panel.locator("[data-relink-count]")).to_contain_text("2 条待处理")

        page, form, panel, paths, directory, submit = session(1300, 940)
        for fmt, folder in [("premiere", str(clips)), ("fcpxml", r"D:\剪辑 #100% & 素材")]:
            open_export(fmt, folder)
            snapshot(fmt + "-duplicate")
            paths.first.fill("../outside.mov")
            paths.last.fill("outside.mov")
            submit.click()
            expect(paths.first).to_have_attribute("aria-invalid", "true")
            paths.first.fill("OUTSIDE.mov")
            expect(panel.locator("[aria-invalid=true]")).to_have_count(2)
            assert len(saved) == (0 if fmt == "premiere" else 1)
            select_folder(clips)
            expect(paths.first).to_have_value("机位 1/A001.mov")
            expect(paths.last).to_have_value("机位 2/A001.mov")
            paths.first.fill("机位 2/A001.mov")
            expect(panel).to_contain_text("文件大小不符")
            paths.first.fill("机位 1/A001.mov")
            expect(panel.locator("[aria-invalid=true]")).to_have_count(0)
            submit.scroll_into_view_if_needed()
            snapshot(fmt + "-matched")
            with page.expect_download() as d:
                submit.click()
            data = Path(d.value.path()).read_bytes()
            if out:
                (out / (fmt + ".zip")).write_bytes(data)
            root = str(clips) if fmt == "premiere" else "/D:/剪辑 #100% & 素材"
            verify_download(data, fmt, root)
            expect(form).to_be_hidden()
            expect(paths).to_have_count(0)
            assert directory.input_value() == ""

            # Simulate a re-export to verify the local checker; no desktop editor here.
            page.locator("#exportReviewFormats").click()
            form.locator("[name=format]").select_option(fmt)
            receipt = form.locator("#reviewRoundtrip")
            receipt.locator("summary").click()
            status = receipt.locator("[role=status]")
            inputs = receipt.locator("input")
            def provide(index, payload):
                inputs.nth(index).set_input_files(dict(name="receipt.xml",mimeType="application/xml",buffer=payload))
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for entry in archive.namelist():
                    original = archive.read(entry)
                    provide(0, original)
                    xml = ET.fromstring(original)
                    provide(1, ET.tostring(xml, encoding="utf-8"))
                    expect(status).to_contain_text("1 条标记一致")
                    marker = xml.find(".//marker")
                    if fmt == "premiere":
                        marker.find("in").text = "42"
                    else:
                        duration = xml.find(".//format").get("frameDuration")
                        marker.set("start", str(Fraction(marker.get("start")[:-1]) + Fraction(duration[:-1])) + "s")
                    provide(1, ET.tostring(xml, encoding="utf-8"))
                    expect(status).to_contain_text("缺失或有变化 1 条")
                    snapshot(fmt+"-check")
                    xml = ET.fromstring(original)
                    if fmt == "premiere":
                        xml.find(".//sequence/timecode/frame").text = "0"
                    else:
                        xml.find(".//sequence").set("tcStart","0s")
                    provide(1, ET.tostring(xml, encoding="utf-8"))
                    expect(status).to_contain_text("起点或丢帧模式发生变化")
                    provide(1, b'<!DOCTYPE xmeml [<!ENTITY x "blocked">]><xmeml/>')
                    expect(status).to_contain_text("不支持外部定义")
            page.set_viewport_size({"width":390,"height":844})
            assert receipt.evaluate("el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().right<=innerWidth")
            form.locator("[name=format]").select_option("edl")
            expect(receipt).to_be_visible()
            expect(inputs.first).to_have_attribute("accept", ".edl")
            assert not inputs.first.input_value()
            form.locator("[name=format]").select_option("csv")
            expect(receipt).to_be_hidden()
            page.locator("#reviewExportModal [data-close]").first.click()
            page.set_viewport_size({"width":1300,"height":940})

        # Use a fresh picker process and two immutable directory trees. Never
        # mutate a directory already granted to Chromium while testing rescans.
        browser.close()
        duplicates = clips.parent / "duplicate-camera"
        for name in ("机位 1", "备份"):
            shutil.copytree(clips / "机位 1", duplicates / name)
        browser = pw.chromium.launch(executable_path=chrome)
        page, form, panel, paths, directory, submit = session(1300, 940)
        open_export("premiere", str(duplicates))
        select_folder(duplicates)
        page.set_viewport_size({"width": 360, "height": 820})
        choose = panel.locator(".relink-list select")
        expect(choose).to_be_visible()
        expect(paths.first).to_have_value("")
        expect(paths.last).to_have_value("")
        expect(panel).to_contain_text("文件大小不符")
        choose.select_option("机位 1/A001.mov")
        expect(paths.first).to_have_value("机位 1/A001.mov")
        snapshot("mobile")
        assert panel.evaluate("p=>p.scrollWidth<=p.clientWidth+1 && p.getBoundingClientRect().right<=innerWidth")
        form.locator("[name=status]").select_option("open")
        expect(panel).to_be_hidden()
        directory.fill(str(clips))
        page.set_viewport_size({"width": 1300, "height": 940})
        submit.click()
        expect(panel).to_be_visible()
        select_folder(clips)
        expect(paths.first).to_have_value("机位 1/A001.mov")
        expect(paths.last).to_have_value("机位 2/A001.mov")
        page.set_viewport_size({"width": 360, "height": 820})
        # Add an in-scope version after the mapping was displayed.
        aid, _ = ids[0]
        src = c.get(f"/api/assets/{aid}").json()["versions"][0]["file_id"]
        vid = c.post(f"/api/assets/{aid}/versions", json={"file_id": src, "label": "后续版本"}).json()["id"]
        c.post(f"/api/assets/{aid}/comments", json={"version_id": vid, "body": "新增镜头", "time_start": .5}).raise_for_status()
        submit.click()
        expect(paths).to_have_count(3)
        assert len(saved) == 2
        form.locator("[name=format]").select_option("edl")
        expect(directory).to_be_hidden()
        expect(panel).to_be_hidden()
        assert not errors, errors
        assert all("Edit #100%" not in r and "剪辑 #100%" not in r and "outside.mov" not in r for r in requests)
        result = {"chromium": browser.version, "exports": saved, "private_paths_sent": False,
                  "source_rates": [25, "30000/1001"], "same_name": True, "stale_plan_blocked": True}
        print(json.dumps(result, ensure_ascii=False))
        if out:
            (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, url, lib):
        verify(client, url, lib, args.chromium, args.output)
