"""Test local social imports from the browser extension against a temporary project.
No external pages or user profiles are accessed. Use an isolated test workstation.
"""

import argparse
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import time
import subprocess
import runpy
import tempfile
import zipfile
import json
import secrets
import uuid
from pathlib import Path
from playwright.sync_api import sync_playwright
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import Select
from PIL import Image
from contextlib import ExitStack

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--chromium", required=True, help="Chrome for Testing executable")
parser.add_argument("--firefox", required=True)
parser.add_argument("--geckodriver", required=True)
parser.add_argument("--output", type=Path)
parser.add_argument("--browser", choices=["chromium", "firefox"])
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
priv = runpy.run_path(str(root / "scripts/test-audio-review-cues.py"))["private_app"]


def wait(f, timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        if f():
            return
        time.sleep(0.15)
    raise ValueError("timeout, status: " + text("#status")[:90])


with tempfile.TemporaryDirectory() as tmp, priv(Path(tmp)) as (client, base, lib):
    q = Path(tmp)
    if args.output:
        args.output.mkdir(exist_ok=True, parents=True)

    def req(m, path, **kw):
        r = client.request(m, path, **kw)
        r.raise_for_status()
        return r.json()

    token = req(
        "POST",
        "/api/auth/bootstrap",
        json=dict(username="social-qa", display_name="QA", password=secrets.token_urlsafe(23)),
    )["token"]
    client.headers["Authorization"] = "Bearer " + token
    for browser, ext in [("chromium", "zip"), ("firefox", "xpi")]:
        package = q / f"clipper-{browser}.{ext}"
        resp = client.get("/api/capture/extension?browser=" + browser)
        resp.raise_for_status()
        package.write_bytes(resp.content)
        with zipfile.ZipFile(package) as z:
            assert not z.testzip()
            assert (
                z.read(("nas-ai-space-clipper/" if ext == "zip" else "") + "clipper.js")
                == (root / "integrations/browser-clipper/clipper.js").read_bytes()
            )
            if ext == "zip":
                z.extractall(tmp)
    jpg = Path(tmp) / "frame.jpg"
    mp4 = Path(tmp) / "scene.mp4"
    Image.new("RGB", (144, 120), "orange").save(jpg)
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=128x128:r=25:d=1",
            "-c:v",
            "libx264",
            str(mp4),
        ],
        check=True,
    )
    # Serve a real page and two media formats on loopback, outside of the NAS API.
    class Gallery(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            files = {
                "/": ("text/html", b'<title>Gallery</title><img src="frame.jpg?qa=signed" alt="A">'
                      b'<img src="frame.jpg?qa=other" alt="B"><video src="scene.mp4" preload="none"></video>'),
                "/frame.jpg": ("image/jpeg", jpg.read_bytes()),
                "/scene.mp4": ("video/mp4", mp4.read_bytes()),
            }
            item = files.get(self.path.split("?")[0])
            if not item:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", item[0])
            self.send_header("Content-Length", str(len(item[1])))
            self.end_headers()
            self.wfile.write(item[1])

    server = ThreadingHTTPServer(("127.0.0.1", 0), Gallery)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    gallery = f"http://127.0.0.1:{server.server_port}/"
    for b in ([args.browser] if args.browser else ["chromium", "firefox"]):
        pid = req("POST", "/api/projects", json={"name": b})["id"]
        folder = req("POST", f"/api/projects/{pid}/folders", json={"name": "作品"})["id"]
        key = req("POST", f"/api/projects/{pid}/capture-keys", json={})
        print("testing", b, flush=True)
        with ExitStack() as stack:
            if b == "chromium":
                pw = stack.enter_context(sync_playwright())
                ext = Path(tmp) / "nas-ai-space-clipper"
                # Pre-grant loopback only in the temporary Chromium fixture.
                manifest = ext / "manifest.json"
                m = json.loads(manifest.read_text())
                m["host_permissions"] = ["http://127.0.0.1/*"]
                manifest.write_text(json.dumps(m))
                ctx = pw.chromium.launch_persistent_context(
                    str(Path(tmp) / "qa"),
                    headless=True,
                    executable_path=args.chromium,
                    args=[
                        "--load-extension=" + str(ext),
                        "--disable-extensions-except=" + str(ext),
                        "--enable-unsafe-extension-debugging",
                    ],
                )
                stack.callback(ctx.close)
                sw = next(
                    (v for v in ctx.service_workers if v.url.endswith("/worker.js")), None
                ) or ctx.wait_for_event("serviceworker", timeout=15000)
                w = ctx.new_page()
                w.goto(sw.url.rsplit("/", 1)[0] + "/clipper.html")
                el = w.locator

                def text(s):
                    return el(s).inner_text()

                def click(s):
                    el(s).click(timeout=5000)

                def put(s, v):
                    el(s).fill(v)

                def select(s, v):
                    el(s).select_option(str(v))

                def upload(files):
                    el("#socialImport [name=files]").set_input_files([str(p) for p in files])

                def shot():
                    el("#socialFiles").screenshot(path=str((args.output or q) / "social-chromium.png"))
            else:
                uid = str(uuid.uuid4())
                o = Options()
                o.binary_location = args.firefox
                o.add_argument("-headless")
                o.set_preference(
                    "extensions.webextensions.uuids", json.dumps({"clipper@nas-ai-space.local": uid})
                )
                o.set_preference("extensions.webextOptionalPermissionPrompts", False)
                d = stack.enter_context(
                    webdriver.Firefox(
                        options=o,
                        service=Service(
                            executable_path=args.geckodriver,
                            service_args=["--allow-system-access"],
                            log_output=str(q / "driver.log"),
                        ),
                    )
                )
                d.install_addon(str(q / "clipper-firefox.xpi"), temporary=True)
                d.switch_to.new_window("tab")
                d.get("moz-extension://" + uid + "/clipper.html")

                def el(s):
                    return d.find_element(By.CSS_SELECTOR, s)

                def text(s):
                    return el(s).text

                def click(s):
                    el(s).click()

                def put(s, v):
                    el(s).clear()
                    el(s).send_keys(v)

                def select(s, v):
                    Select(el(s)).select_by_value(str(v))

                def upload(files):
                    el("#socialImport [name=files]").send_keys("\n".join(str(p) for p in files))

                def shot():
                    el("#socialFiles").screenshot(str((args.output or q) / "social-firefox.png"))

            if b == "chromium":
                w.on("pageerror", lambda e: print("pageerror", str(e)[:130]))
            time.sleep(0.4)
            select("#destination", "nas")
            put("[name=endpoint]", base)
            put("[name=token]", key.get("key") or key.get("token"))
            click("#configuration button")
            print("connecting", flush=True)
            try:
                wait(lambda: "连接成功" in text("#status"), 10)
            except:
                print(text("#status")[:90])
                raise
            select("#folder", folder)
            put("#tags", "双浏览器")
            click("#socialFiles summary")

            def listing():
                return req("GET", f"/api/projects/{pid}/assets")["items"]

            for i, (url, site) in enumerate(
                [
                    ("https://x.com/test/status/123?x=private", "X"),
                    ("https://www.pinterest.com/pin/12345/#private", "Pinterest"),
                    ("https://www.xiaohongshu.com/explore/abc123?xsec_token=private", "小红书"),
                    ("https://www.douyin.com/video/123?share=private", "抖音"),
                    ("https://m.weibo.cn/detail/123#private", "微博"),
                    ("https://www.instagram.com/p/ABC-123/?igsh=private", "Instagram"),
                    ("https://www.bilibili.com/video/BV123abc/?private", "哔哩哔哩"),
                    ("https://item.jd.com/123.html?ref=private", "京东"),
                    ("https://item.taobao.com/item.htm?id=123&track=private", "淘宝"),
                    ("https://detail.tmall.com/item.htm?spm=private&id=123", "天猫"),
                ]
            ):
                put("[name=author]", "QA")
                upload([jpg, mp4])
                if not i:
                    put("[name=permalink]", "https://x.com.example.org/test/status/123")
                    click("#socialImport button")
                    wait(lambda: "完整链接" in text("#socialNote"))
                    assert not listing()
                put("[name=permalink]", url)
                shot()
                click("#socialImport button")
                try:
                    wait(lambda: len(listing()) == (i + 1) * 2, 20)
                except:
                    print(text("#socialNote"), text("#uploads")[:154])
                    raise
                rows = [r for r in listing() if site in r["tags"]]
                assert len(rows) == 2
                data = []
                for item in rows:
                    detail = req("GET", f"/api/assets/{item['id']}")
                    assert "双浏览器" in item["tags"] and detail["folder_id"] == folder
                    desc = detail["description"]
                    assert url.split("?")[0].split("#")[0] in desc and "private" not in desc and "QA" in desc
                    if site in ("天猫","淘宝"):
                        assert "item.htm?id=123" in desc, desc
                    ticket = req(
                        "POST", f"/api/asset-versions/{detail['cover_version_id']}/ticket?variant=original"
                    )
                    data.append(client.get(ticket["url"]).content)
                assert set(data) == {jpg.read_bytes(), mp4.read_bytes()}
                print(b, site, "PASS", flush=True)

            # The second connection has a different destination and a fresh project-scoped key.
            other = req("POST", "/api/projects", json={"name": "Project B " + b})["id"]
            other_folder = req("POST", f"/api/projects/{other}/folders", json={"name": "Other"})["id"]
            empty = req("POST", f"/api/projects/{other}/folders", json={"name": "Empty"})["id"]
            other_key = req("POST", f"/api/projects/{other}/capture-keys", json={})

            def second():
                return req("GET", f"/api/projects/{other}/assets")["items"]

            def js(body):
                if b == "chromium":
                    return w.evaluate("async()=>{" + body + "}")
                out = d.execute_async_script(
                    "const done=arguments[arguments.length-1];(async()=>{" + body
                    + "})().then(done, err=>done({error:String(err)}))")
                if isinstance(out, dict) and "error" in out:
                    raise RuntimeError(out["error"])
                return out

            def picked(folder_id):
                return js("return document.querySelector('#folder').value") == str(folder_id)

            def screen(name, selector):
                path = str((args.output or q) / f"{name}-{b}.png")
                if b == "chromium":
                    el(selector).screenshot(path=path)
                else:
                    el(selector).screenshot(path)

            click("#connectionSummary")
            put("[name=token]", other_key.get("key") or other_key.get("token"))
            click("#configuration button")
            wait(lambda: "Project B" in text("#status"))
            assert js("return document.querySelector('[name=token]').value") == ""
            select("#folder", other_folder)
            click("#socialFiles summary")
            select("#targetProject", 1)
            wait(lambda: picked(folder))
            select("#targetProject", 1)
            wait(lambda: picked(other_folder))
            print(b, "switch project and restore each folder PASS", flush=True)

            if b == "chromium":
                tab = js("return (await chrome.tabs.create({active:false,url:" + json.dumps(gallery) + "})).id")
            elif js("return !!window.browser?.tabs"):
                tab = js("return (await window.browser.tabs.create({active:false,url:" + json.dumps(gallery) + "})).id")
            else:
                # WebDriver's isolated script realm sometimes has no browser.tabs binding.
                addon = d.current_window_handle
                d.switch_to.new_window("tab")
                d.get(gallery)
                with d.context(d.CONTEXT_CHROME):
                    tab = d.execute_script(
                        "const ext=WebExtensionPolicy.getByID('clipper@nas-ai-space.local').extension;"
                        "return ext.tabManager.getWrapper(gBrowser.selectedTab).id;")
                d.switch_to.window(addon)
            time.sleep(0.4)
            url = (w.url if b == "chromium" else d.current_url) + f"?tool=batch&tab={tab}"
            if b == "chromium":
                w.goto(url)
            else:
                d.get(url)
            wait(lambda: "3 项" in text("#selectionCount"))
            assert picked(other_folder)
            select("#kindFilter", "image")
            click(".candidate:first-child input")
            select("#kindFilter", "video")
            click("#selectVisible")
            click("#reviewSelection")
            assert js("return document.querySelectorAll('.candidate.selected').length") == 2
            print(b, "scan, filter, keep checked items, review PASS", flush=True)
            # Hold only the test profile's queue lock until a different project becomes active.
            js("return new Promise(start=>{navigator.locks.request('nas-capture-upload-worker',"
               "()=>new Promise(release=>{document.addEventListener('qa-drain',release,{once:true});start(true)}))})")
            click("#saveSelection")
            wait(lambda: "已加入上传队列" in text("#status"))
            select("#targetProject", 1)
            wait(lambda: picked(folder))
            js("document.dispatchEvent(new Event('qa-drain'))")
            wait(lambda: len(second()) == 2)
            assert len(listing()) == 20
            for row in second():
                detail = req("GET", f"/api/assets/{row['id']}")
                assert detail["folder_id"] == other_folder
            print(b, "pending uploads keep original project and folder PASS", flush=True)
            select("#kindFilter", "all")
            assert js("return document.querySelectorAll('.receipt:not([hidden])').length") == 0
            select("#targetProject", 1)
            wait(lambda: picked(other_folder))
            wait(lambda: js("return document.querySelectorAll('.receipt[data-state=saved]').length") == 2)
            click("#selectNew")
            assert js("return document.querySelector('.candidate.selected').dataset.url").endswith("?qa=other")
            assert js("return document.querySelectorAll('.candidate.selected').length") == 1
            screen("selection", "#batch")
            click("#clearSelection")
            select("#folder", empty)
            wait(lambda: js("return document.querySelectorAll('.receipt:not([hidden])').length") == 0)
            print(b, "same URL hints scoped to project and folder PASS", flush=True)
            req("DELETE", f"/api/projects/{other}/folders/{empty}")
            click("#refreshProject")
            wait(lambda: picked("missing"))
            assert "不可用" in text("#targetWarning")
            screen("missing", "#nasSettings")
            click(".candidate:first-child input")
            click("#saveSelection")
            wait(lambda: "不可用" in text("#status"))
            assert len(second()) == 2
            select("#folder", other_folder)
            wait(lambda: js("return document.querySelector('#targetWarning').hidden"))
            screen("projects", "#nasSettings")
            print(b, "removed folder blocks upload until chosen again PASS", flush=True)

            # Re-authorizing an existing project replaces its key without duplicating the project.
            new_key = req("POST", f"/api/projects/{other}/capture-keys", json={})
            click("#connectionSummary")
            put("[name=token]", new_key.get("key") or new_key.get("token"))
            click("#configuration button")
            wait(lambda: "连接成功" in text("#status"))
            assert picked(other_folder) and js("return document.querySelector('#targetProject').length") == 2
            assert js("return document.querySelector('[name=token]').value") == ""
            # Only the local profile is removed. No assets or server-side keys are deleted.
            click("#connectionSummary")
            if b == "chromium":
                w.once("dialog", lambda dialog: dialog.accept())
            click("#savedProjects li:first-child button")
            if b == "firefox":
                d.switch_to.alert.accept()
            wait(lambda: "已移除" in text("#status"))
            assert js("return document.querySelector('#targetProject').value") == ""
            select("#targetProject", 0)
            wait(lambda: picked(folder))
            assert len(second()) == 2
            print(b, "renew key, remove local connection, recover prior project PASS", flush=True)
    server.shutdown()
    server.server_close()
