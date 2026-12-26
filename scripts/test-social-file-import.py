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
    local = q / "renamed.png"
    Image.new("RGB", (144, 120), "blue").save(local)
    broken = q / "damaged.jpg"
    broken.write_bytes(b"not a picture")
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
        restricted_count = 0

        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path.startswith("/restricted/"):
                Gallery.restricted_count += 1
                self.send_error(403)
                return
            files = {
                "/": ("text/html", b'<title>Gallery</title><div id="gate" role="dialog"><input type="password">'
                      b'<button id="dismiss" onclick="document.querySelector(&quot;#gate&quot;).hidden=true">close</button></div>'
                      b'<button id="show" onclick="document.querySelector(&quot;#gate&quot;).hidden=false">show</button>'
                      b'<img src="frame.jpg?qa=signed" alt="A">'
                      b'<img src="frame.jpg?qa=other" alt="B"><video src="scene.mp4" preload="none"></video>'),
                "/frame.jpg": ("image/jpeg", jpg.read_bytes()),
                "/scene.mp4": ("video/mp4", mp4.read_bytes()),
                "/limited": ("text/html", b'<title>Moving</title><img src="restricted/frame.jpg?private=1" alt="Orange">'
                             b'<img src="restricted/blue.png?private=2" alt="Blue"><img src="frame.jpg?allowed=1">'
                             b'<video src="restricted/scene.mp4?private=3" preload="none"></video>'),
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
                # The temporary fixture uses loopback and an intercepted X test page only.
                manifest = ext / "manifest.json"
                m = json.loads(manifest.read_text())
                m["host_permissions"] = ["http://127.0.0.1/*", "https://x.com/*"]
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

                def upload(files, selector="#socialImport [name=files]"):
                    el(selector).set_input_files([str(p) for p in files])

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

                def upload(files, selector="#socialImport [name=files]"):
                    el(selector).send_keys("\n".join(str(p) for p in files))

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

            clipper = w.url if b == "chromium" else d.current_url
            navigate = w.goto if b == "chromium" else d.get

            def open_gallery(address):
                if b == "chromium":
                    source = ctx.new_page()
                    source.goto(address, wait_until="domcontentloaded")
                    source.bring_to_front()
                    tab = js("return (await chrome.tabs.query({active:true,currentWindow:true}))[0].id")
                    w.bring_to_front()
                elif js("return !!window.browser?.tabs"):
                    tab = js("return (await window.browser.tabs.create({active:false,url:" + json.dumps(address) + "})).id")
                else:
                    # WebDriver's isolated script realm sometimes has no browser.tabs binding.
                    addon = d.current_window_handle
                    d.switch_to.new_window("tab")
                    d.get(address)
                    with d.context(d.CONTEXT_CHROME):
                        tab = d.execute_script(
                            "const ext=WebExtensionPolicy.getByID('clipper@nas-ai-space.local').extension;"
                            "return ext.tabManager.getWrapper(gBrowser.selectedTab).id;")
                    d.switch_to.window(addon)
                if b == "firefox":
                    time.sleep(0.4)
                navigate(clipper + f"?tool=batch&tab={tab}")
                return tab

            if b == "chromium":
                # Intercept the work URL before opening it. No connection to X.
                fixture = "https://x.com/qa/status/111?private=1"
                sample = ('<article data-testid="tweet"><a href="/qa/status/111"><time>today</time></a>'
                          '<div data-testid="tweetPhoto"><img src="' + gallery + 'frame.jpg"></div></article>')
                ctx.route("https://x.com/**", lambda route: route.fulfill(content_type="text/html", body=sample))
                open_gallery(fixture)
                wait(lambda: "1 项" in text("#selectionCount"))
                click(".candidate:first-child input")
                original = next(t for t in ctx.pages if t.url == fixture)
                original.evaluate("document.body.appendChild(document.createElement('input')).type='password'")
                click("#saveSelection")
                wait(lambda: "登录" in text("#scanProblem"))
                assert not second()
                click("#useOriginal")
                assert el("#socialImport [name=permalink]").input_value() == fixture.split("?")[0]
                upload([jpg])
                put("#socialImport [name=author]", "QA")
                original.evaluate('history.pushState({}, "", "/qa/status/112")')
                click("#retryScan")
                wait(lambda: not el("#socialImport [name=permalink]").input_value())
                assert not el("#socialImport [name=author]").input_value()
                assert not el("#socialImport [name=files]").input_value()
                click("#useOriginal")
                assert el("#socialImport [name=permalink]").input_value().endswith("/qa/status/112")
                assert not second()
                print(b, "post changes clear pending originals, login returns before upload PASS", flush=True)

            open_gallery(gallery)
            wait(lambda: "登录" in text("#scanProblem"))
            screen("recovery", "#scanRecovery")

            def source_click(button):
                if button == "#dismiss":
                    click("#backToSource")
                if b == "chromium":
                    tab = next(t for t in ctx.pages if t.url == gallery)
                    tab.locator(button).click()
                    w.bring_to_front()
                else:
                    addon = d.current_window_handle
                    try:
                        for handle in d.window_handles:
                            d.switch_to.window(handle)
                            if d.current_url == gallery:
                                click(button)
                                break
                        else:
                            raise AssertionError("source tab not found")
                    finally:
                        d.switch_to.window(addon)

            def no_upload():
                assert js("return !document.querySelectorAll('.candidate').length && document.querySelector('#saveSelection').disabled")
                assert not second()

            no_upload()
            source_click("#dismiss")
            no_upload()
            click("#retryScan")
            wait(lambda: "3 项" in text("#selectionCount"))
            click(".candidate:first-child input")
            source_click("#show")
            click("#scan")
            wait(lambda: "登录" in text("#scanProblem"))
            no_upload()
            source_click("#dismiss")
            click("#retryScan")
            wait(lambda: "3 项" in text("#selectionCount"))
            assert js("return !document.querySelectorAll('.candidate.selected').length && document.querySelector('#scanRecovery').hidden")
            print(b, "login gate, return to source, retry, stale selection discarded PASS", flush=True)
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

            # A 403 must never trigger another remote fetch. Recover only failed rows with
            # explicitly picked local files, even after reopening and changing destinations.
            tab = open_gallery(gallery + "limited?private=secret")
            wait(lambda: "4 项" in text("#selectionCount"))
            put("#tags", "本机原件")
            put("#promptText", "全批次描述")
            click(".candidate:first-child input")
            put("#promptText", "专属描述")
            click("#selectVisible")
            put(".candidate:first-child textarea", "橙色")
            put(".candidate:nth-child(2) textarea", "蓝色")
            click("#saveSelection")

            def count(selector):
                return js("return document.querySelectorAll(" + json.dumps(selector) + ").length")

            wait(lambda: count(".discard") == 3 and len(listing()) == 21)
            fetches = Gallery.restricted_count
            queue = """
                const request = r => new Promise((resolve,reject)=>{
                    r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error);
                });
                const db=await request(indexedDB.open('nas-capture-uploads'));
                const store=(name='records',mode='readonly')=>db.transaction(name,mode).objectStore(name);
            """
            read_records = queue + "return await request(store().getAll())"
            failed = [row for row in js(read_records) if row["status"] == "failed"]
            assert "private" not in json.dumps(failed) and len(failed) == 3
            assert not js(queue + "return await request(store('payloads').count())")
            assert "403" in text("#uploadList")
            click("#problems")
            wait(lambda: count(".upload-row") == 3)
            screen("failures", "#uploads")
            navigate(clipper + f"?tab={tab}")
            wait(lambda: picked(folder))
            select("#folder", "")
            wait(lambda: picked(""))
            click("#uploads summary")
            wait(lambda: count(".discard") == 3 and count(".repair") == 1)
            click(".repair")
            wait(lambda: count("#repairDialog[open]") == 1)
            assert "作品" in text("#repairTarget") and "private" not in text("#repairSource")
            assert gallery + "limited" in text("#repairSource")
            upload([local, mp4, jpg], "#repairFiles")
            pair = lambda i: f".repair-row:nth-child({i}) select"
            values = "return Array.from(document.querySelectorAll('.repair-row select'), s=>s.value)"
            wait(lambda: js(values) == ["2", "", "1"])
            assert count(".repair-row:nth-child(3) option") == 2
            select(pair(2), 2)
            assert "只能配对一次" in text("#repairNote") and count("#repairSend:disabled") == 1
            select(pair(2), 0)
            screen("match", "#repairDialog")
            click("#repairSend")
            wait(lambda: count(".repair") == 0 and len(listing()) == 24)
            assert len(second()) == 2 and picked("")
            assert Gallery.restricted_count == fetches
            originals = []
            for item in listing():
                if "本机原件" not in item["tags"]:
                    continue
                detail = req("GET", f"/api/assets/{item['id']}")
                assert detail["folder_id"] == folder and gallery + "limited" in detail["description"]
                assert "private" not in detail["description"]
                ticket = req("POST", f"/api/asset-versions/{detail['cover_version_id']}/ticket?variant=original")
                original = client.get(ticket["url"]).content
                originals.append(original)
                if "橙色" in item["tags"]:
                    assert original == jpg.read_bytes() and "专属描述" in detail["description"]
                else:
                    assert "全批次描述" in detail["description"]
                if "蓝色" in item["tags"]:
                    assert original == local.read_bytes()
            assert sorted(originals) == sorted([jpg.read_bytes(), jpg.read_bytes(), local.read_bytes(), mp4.read_bytes()])
            print(b, "3 failed + 1 saved, manual matching, duplicate guard, original folder and metadata PASS", flush=True)

            # An explicit rejection of a damaged upload can be repaired without losing author or post.
            click("#socialFiles summary")
            put("[name=author]", "原作者")
            put("[name=permalink]", "https://x.com/test/status/321?private=1")
            upload([broken])
            click("#socialImport button")
            wait(lambda: count(".repair") == 1)
            task_id = next(r["id"] for r in js(read_records) if r.get("repair"))
            navigate(clipper + f"?repair={task_id}")
            wait(lambda: count("#repairDialog[open]") == 1)
            assert "原作者" in text("#repairSource")
            upload([jpg], "#repairFiles")
            select(pair(1), 0)
            click("#repairSend")
            wait(lambda: count(".repair") == 0 and len(listing()) == 25)
            latest = req("GET", f"/api/assets/{max(r['id'] for r in listing())}")
            assert "https://x.com/test/status/321" in latest["description"]
            assert "原作者" in latest["description"] and "private" not in latest["description"]
            print(b, "NAS rejection, corrected image, original author and sanitized post PASS", flush=True)

            # A vanished destination must never fall back to the root folder.
            gone = req("POST", f"/api/projects/{pid}/folders", json={"name": "临时"})["id"]
            click("#refreshProject")
            wait(lambda: count(f"#folder option[value='{gone}']"))
            select("#folder", gone)
            click("#socialFiles summary")
            put("[name=permalink]", "https://x.com/test/status/123")
            upload([broken])
            click("#socialImport button")
            wait(lambda: count(".repair") == 1)
            req("DELETE", f"/api/projects/{pid}/folders/{gone}")
            click(".repair")
            wait(lambda: count("#repairDialog[open]") == 1)
            upload([jpg], "#repairFiles")
            select(pair(1), 0)
            click("#repairSend")
            wait(lambda: "原文件夹已变更" in text("#repairNote"))
            assert len(listing()) == 25 and len(second()) == 2
            click("#repairClose")
            if b == "chromium":
                w.once("dialog", lambda dialog: dialog.accept())
            click(".discard")
            if b == "firefox":
                d.switch_to.alert.accept()
            wait(lambda: count(".repair") == 0)
            assert not any(r.get("repair") for r in js(read_records))
            # Simulate restart with a lost receipt and wait for the live worker to recover it.
            js(queue + """await request(store('records','readwrite').add({
                projectId:1,title:'中断',endpoint:'http://127.0.0.1',status:'sending'
            }))""")
            navigate(clipper + f"?tab={tab}")
            wait(lambda: count(".upload-row [data-status=unknown]") == 1)
            assert count(".repair") == 0 and len(listing()) == 25
            print(b, "missing folder blocked, metadata discarded, unknown receipt not replayed PASS", flush=True)
    server.shutdown()
    server.server_close()
