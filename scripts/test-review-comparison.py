"""Exercise real comparison players and media boundaries against an empty temporary project."""
import argparse
import runpy
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect, sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def run(client, base, root, browser, evidence):
    def api(method, path, **kwargs):
        result = client.request(method, path, **kwargs)
        assert result.is_success, (path, result.status_code, result.text[:180])
        return result.json()

    token = api("POST", "/api/auth/bootstrap", json={
        "username": "director", "display_name": "QA", "password": secrets.token_urlsafe(24)
    })["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = api("POST", "/api/projects", json={"name": "版本对比"})["id"]
    prefix = f"/api/projects/{project}"
    team = browser.new_page(viewport={"width": 1360, "height": 930})
    guest = browser.new_page(viewport={"width": 390, "height": 844})
    errors = []
    for tab in (team, guest):
        tab.on("pageerror", lambda e: errors.append(str(e)))
        tab.set_default_timeout(15000)
    team.goto(base + "/assets/styles.css")
    team.evaluate("""t=>{localStorage.setItem('nasAiToken',t);
                        localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)

    def wave(tab, parent):
        slider = tab.locator(parent + " audio-waveform input").first
        expect(slider).to_be_enabled(timeout=20000)
        slider.fill("1.75")
        media = tab.locator(parent + " audio").first
        assert abs(media.evaluate("a => a.currentTime") - 1.75) < .05
        response = client.get(media.evaluate("a=>a.src") + "/waveform")
        assert response.is_success and "no-store" in response.headers["cache-control"]
        peaks = response.json()["peaks"]
        assert 100 < len(peaks) <= 1024 and max(peaks) > 0 and min(peaks) == 0
        return str(response.url)

    documents = ("pdf", "docx", "pptx", "xlsx")
    for ext in ("wav", "png", "mp4", *documents):
        for index, color in enumerate(("navy", "teal")):
            file = root / f"take-{index}.{ext}"
            if ext == "png":
                Image.new("RGB", (460, 260), color).save(file)
            elif ext == "docx":
                from docx import Document
                document = Document()
                document.add_heading("Contract " + color)
                if index:
                    document.add_page_break()
                    document.add_paragraph("Page two")
                document.save(file)
            elif ext == "pptx":
                from pptx import Presentation
                slides = Presentation()
                for number in range(index + 1):
                    slide = slides.slides.add_slide(slides.slide_layouts[1])
                    slide.shapes.title.text = f"{color} proposal #{number}"
                slides.save(file)
            elif ext == "xlsx":
                import xlsxwriter
                with xlsxwriter.Workbook(file) as book:
                    for number in range(index + 1):
                        book.add_worksheet().write_row(0,0,[color, number])
            elif ext == "pdf":
                Image.new("RGB", (470, 640), color).save(file, save_all=True,
                    append_images=[Image.new("RGB", (470, 640), "orange")] if index else [])
            else:
                args = ["-f","lavfi","-i",f"sine=frequency={440+index*220}:duration=4",
                        "-af","adelay=500:all=1"]
                if ext == "mp4":
                    args = ["-f","lavfi","-i","testsrc2=size=480x270:rate=25:duration=4",
                            *args, "-c:v","libx264","-c:a","aac"]
                subprocess.run(["ffmpeg","-v","error",*args,str(file)],check=True)
            fid = api("POST", "/api/uploads", headers={"X-Filename": file.name}, content=file.read_bytes())["file"]["id"]
            if not index:
                asset = api("POST", prefix+"/assets", json={"file_id": fid,"title": "海岸 · " + ext})
                aid, first = asset["id"], asset["cover_version_id"]
            else:
                api("POST", f"/api/assets/{aid}/versions", json={"file_id":fid, "label":"调整版"})
        if ext == "wav":
            team.goto(base + f"/#library?file={fid}")
            wave(team, "#filePreview")
            team.locator("#fileModal [data-close]").click()
        team.goto(base + f"/#project?project={project}&asset={aid}")
        expect(team.locator("#reviewAssetTitle")).to_have_text("海岸 · " + ext)
        if ext == "wav":
            wave(team, "#reviewCanvas")
        team.locator("#compareVersions").click()
        expect(team.locator("#reviewCanvas .compare-plane")).to_have_count(2, timeout=50000)
        if ext in documents:
            team.locator(".compare-tools [data-next]").click()
            expect(team.locator(".compare-plane").first).to_contain_text("没有对应预览页")
            expect(team.locator(".compare-plane img")).to_have_count(1)
            team.wait_for_function("document.querySelector('.compare-plane img')?.naturalWidth>0")
            team.locator(".compare-tools [data-prev]").click()
            expect(team.locator(".compare-plane img")).to_have_count(2)
        team.locator("#reviewCanvas").screenshot(path=evidence/f"team-{ext}.png")
        team.locator("#compareVersions").click()
        team.locator("#closeAssetReview").click()
        def share(**kwargs):
            return api("POST", prefix+"/shares",json={"name":"验收","asset_id":aid,
                       "can_download":False, "can_comment":True, **kwargs})
        history = share(can_view_versions=True,watermark_text="SAMPLE")
        guest.goto(base + history["url"])
        if ext == "wav":
            ticket = wave(guest, ".public-asset-stage")
        guest.locator("[data-guest-compare]").click()
        box = guest.locator(".guest-comparison")
        expect(box).to_be_visible()
        expect(box.locator(".compare-plane")).to_have_count(2)
        assert box.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        if ext in ("mp4","png"):
            mode = box.get_by_label("对比方式")
            mode.select_option("split")
            expect(box.locator(".review-watermark:visible")).to_have_count(2)
            mode.select_option("diff")
            expect(box.locator(".review-watermark:visible")).to_have_count(1)
            assert box.locator(".compare-overlay").evaluate("el=>getComputedStyle(el).mixBlendMode") == "difference"
            mode.select_option("wipe")
            box.locator(".compare-slider").fill("68")
            assert "32%" in box.locator(".compare-overlay").get_attribute("style")
        if ext in ("wav", "mp4"):
            if ext == "wav":
                wave(guest, ".guest-comparison")
            box.locator("[data-sync-play]").click()
            guest.wait_for_function("""()=>[...document.querySelectorAll('.guest-comparison video,.guest-comparison audio')]
                .every(m=>!m.paused && m.currentTime>.4)""")
            box.locator("[data-switch-audio]").click()
            players = box.locator("video,audio")
            assert players.evaluate_all("a=>a.map(m=>m.muted)") == [False,True]
            box.locator("[data-sync-play]").click()
            box.get_by_label("同步定位").fill("2.25")
            guest.wait_for_function("""()=>[...document.querySelectorAll('.guest-comparison video,.guest-comparison audio')]
                .every(m=>m.paused && Math.abs(m.currentTime-2.25)<.05)""")
        if ext in documents:
            assert box.locator(".compare-pages button").evaluate_all("buttons=>buttons[0].offsetTop===buttons[1].offsetTop")
            images = box.locator(".compare-plane img")
            expect(images).to_have_count(2)
            guest.wait_for_function("""()=>[...document.querySelectorAll('.guest-comparison .compare-plane img')]
                .every(m=>m.naturalWidth>0)""")
            ticket = images.first.evaluate("m=>m.src")
            assert "no-store" in client.get(ticket).headers["cache-control"]
            box.locator("[data-next]").click()
            expect(images).to_have_count(1)
            expect(box.locator(".compare-plane").first).to_contain_text("没有对应预览页")
            box.locator("[data-prev]").click()
            expect(images).to_have_count(2)
            guest.wait_for_function("""()=>[...document.querySelectorAll('.guest-comparison .compare-plane img')]
                .every(m=>m.naturalWidth>0)""")
        if ext in documents or ext == "png":
            zoom = box.get_by_label("同步缩放")
            zoom.select_option("4")
            panels = box.locator(".compare-plane > img")
            expect(panels).to_have_count(2)
            guest.wait_for_function("""()=>[...document.querySelectorAll('.guest-comparison .compare-plane > img')]
                .every(m=>m.style.transform.includes('scale(4)'))""")
            stage = box.locator(".version-compare")
            rect = stage.bounding_box()
            x, y = rect["x"] + rect["width"] / 3, rect["y"] + rect["height"] / 3
            guest.mouse.move(x,y)
            guest.mouse.down()
            guest.mouse.move(x+40, y+25, steps=4)
            guest.mouse.up()
            assert panels.evaluate_all("""imgs=>imgs.every(img=>{
                const matrix=new DOMMatrix(getComputedStyle(img).transform)
                return matrix.a===4 && (matrix.e>10 || matrix.f>10)
            })""")
            box.screenshot(path=evidence/f"zoom-{ext}.png")
            zoom.select_option("1")
            assert panels.evaluate_all("imgs=>imgs.every(img=>!img.style.transform)")
        box.screenshot(path=evidence/f"guest-{ext}.png")
        box.locator("header button").click()
        expect(box).to_have_count(0)
        api("PUT", f"/api/shares/{history['id']}/enabled?enabled=false")
        if ext == "wav" or ext in documents:
            assert client.get(ticket).status_code == 403
        if ext in ("pdf", "png"):
            protected = share(can_view_versions=True, file_watermark=True, watermark_text="STAMPED")
            for _ in range(80):
                info = api("GET", f"/api/shares/{protected['id']}/watermarks")
                if info["ready"] == 2:
                    break
                time.sleep(.25)
            assert info["ready"] == info["total"] == 2, info
            guest.goto(base + protected["url"])
            guest.locator("[data-guest-compare]").click()
            expect(box.locator("iframe")).to_have_count(0)
            expect(box.locator(".compare-plane img")).to_have_count(2)
            guest.wait_for_function("""()=>[...document.querySelectorAll('.guest-comparison .compare-plane img')]
                .every(m=>m.naturalWidth>0)""")
            assert box.locator(".compare-plane img").evaluate_all("""imgs=>imgs.every(m=>{
                const c=document.createElement('canvas');c.width=m.naturalWidth;c.height=m.naturalHeight;
                const ctx=c.getContext('2d');ctx.drawImage(m,0,0);
                return ctx.getImageData(0,0,c.width,c.height).data.some((v,i)=>i%4===0 && v>60)
            })""")
            if ext == "pdf":
                url = box.locator(".compare-plane img").first.evaluate("m=>m.src.split('?')[0]")
                assert client.get(url + "/pages").status_code == 404
            box.screenshot(path=evidence/f"protected-{ext}.png")
            if ext == "pdf":
                box.locator("[data-next]").click()
                expect(box.locator(".compare-plane img")).to_have_count(1)
                expect(box.locator(".compare-plane").first).to_contain_text("没有对应预览页")
            box.locator("header button").click()
            api("PUT", f"/api/shares/{protected['id']}/enabled?enabled=false")
            print("PASS stamped versions", ext)
        for limited in (share(can_view_versions=False), share(version_id=first)):
            guest.goto(base + limited["url"])
            expect(guest.locator("[data-public-version]")).to_have_count(1)
            expect(guest.locator("[data-guest-compare]")).to_have_count(0)
        print("PASS",ext,"team + mobile guest, version limits, comparison controls",flush=True)
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium")
    parser.add_argument("--firefox", action="store_true")
    parser.add_argument("--output",type=Path,required=True)
    options = parser.parse_args()
    options.output.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        root = Path(tmp)
        with private_app(root) as (client,base,_):
            browser = pw.firefox.launch() if options.firefox else pw.chromium.launch(executable_path=options.chromium)
            try:
                run(client,base,root,browser,options.output)
            finally:
                for i,ctx in enumerate(browser.contexts):
                    for tab in ctx.pages:
                        tab.screenshot(path=options.output/f"end-{i}.png")
                browser.close()
