"""Exercise the isolated store app with real cookies, SQLite and an extension upload."""
from pathlib import Path
import argparse
import tempfile
import io
import sys

import httpx
from PIL import Image
from playwright.sync_api import sync_playwright, expect

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from listing.capture import private_app

REVISION = "2027-01-01.2"
CHOICE = "/legal/choice"


def exercise(client, password):
    checks = []
    def ok(value, message):
        if not value:
            raise AssertionError(message)
        checks.append(message)

    def set_mode(value, **extra):
        return client.post(CHOICE,headers={"X-Privacy-Choice":REVISION, **extra}, json={"mode":value})

    for path in ("/", "/assets/index.html", "/share/dummy-test", "/#operations"):
        text = client.get(path).text
        ok('id="localMode"' in text and '/assets/app.js' not in text, "gate "+path)
    ok(not client.cookies and not client.get(CHOICE).json()["mode"], "no pre-consent cookies")
    ok(client.get("/api/files").status_code == 403, "no library before selection")
    ok(client.post("/api/auth/bootstrap",json={}).status_code == 403,"no profile before selection")
    for slug in ("terms","privacy","collected","shared","sdks"):
        source = (HERE/"legal"/(slug+".html")).read_bytes()
        for suffix in ("",".html"):
            item = client.get("/legal/"+slug+suffix)
            ok(item.content == source and item.status_code == 200, slug+suffix)
    ok(client.post(CHOICE,json={"mode":"local"}).status_code == 403,"missing revision")
    ok(set_mode("capture", Origin="https://example.org").status_code == 403,"cross origin")
    ok(set_mode("unknown").status_code == 400,"invalid choice")
    ok(set_mode("local").status_code == 200,"local choice")
    ok(client.get("/api/auth/bootstrap").json()["required"], "fresh installation")
    user = dict(username="store-owner",display_name="本地测试",password=password)
    auth = {"X-Session-Cookie":"1"}
    ok(client.post("/api/auth/bootstrap",headers=auth,json=dict(user,password="wrong-pass")).status_code == 403,
       "mismatched installation password refused")
    bootstrap = client.post("/api/auth/bootstrap",headers=auth,json=user)
    ok(bootstrap.status_code == 201 and client.get("/api/auth/me").status_code == 200,"owner session")
    ok(client.get("/api/files").status_code == 200, "basic library")
    ok(client.get("/api/ops/containers").status_code == 404, "no container control")
    ok(client.post("/api/people/analyze").status_code == 404, "no face recognition")
    ok(client.post("/api/projects",json={"name":"privacy"}).status_code == 403, "csrf remains active")
    headers={"X-CSRF-Token":client.cookies["nas_ai_upk_csrf"]}
    library=client.get("/api/libraries").json()[0]['id']
    read_key=client.post("/api/integrations/keys", headers=headers, json={"name":"QA","library_ids":[library]}).json()
    with httpx.Client(base_url=client.base_url,trust_env=False,timeout=15) as other:
        authz={"Authorization":"Bearer "+read_key["token"]}
        ok(other.get("/api/integrations/capabilities",headers=authz).status_code==200,"integration with no interactive login")
        ok(other.get("/api/projects",headers=authz).status_code==403,"limited integration")
        ok(other.get("/api/integrations/capabilities",headers={"X-API-Token":"ais_read_invalid"}).status_code==401,"invalid key refused")
        tls=other.post(CHOICE, headers={"X-Privacy-Choice":REVISION,"Origin":"https://"+client.base_url.netloc.decode()},json={"mode":"local"})
        ok(tls.status_code==200 and 'Secure' in tls.headers['set-cookie'],"TLS proxy preserves Host")
    p=client.post("/api/projects",json={"name":"本地项目"},headers=headers)
    ok(p.status_code == 201, "local project")
    path="/api/projects/"+str(p.json()['id'])+"/capture-keys"
    def key():
        return client.post(path,headers=headers,json={})
    ok(key().status_code == 403, "optional processing off")
    ok(set_mode("capture").status_code == 200,"opt in")
    old = client.cookies["nas_space_privacy"]
    issued=key()
    ok(issued.status_code==201,"issue authorized capture key")
    header={"Authorization":"Bearer "+issued.json()['token']}
    with httpx.Client(base_url=client.base_url,trust_env=False,timeout=15) as ext:
        ok(ext.get("/api/capture/context", headers=header).status_code == 200, "extension without login")
        png=io.BytesIO()
        Image.new('RGB',(60,60),'white').save(png,"PNG")
        upload=ext.post("/api/capture/images",headers={**header,"X-Filename":"demo.png"},content=png.getvalue())
        ok(upload.status_code==201 and upload.json()["project_id"]==p.json()["id"],"project image upload")
        ok(set_mode("local").status_code==200 and client.get("/api/auth/me").status_code==200, "opt out preserves session")
        ok(ext.get("/api/capture/context",headers=header).status_code in (401,403), "opt out revokes capture")
        ok(ext.get(CHOICE,headers={"cookie":"nas_space_privacy="+old}).json()["mode"]=="","old grant cannot return")
        ok(set_mode("capture").status_code==200,"second consent")
        header={"Authorization":"Bearer "+key().json()['token']}
        ok(set_mode("withdraw").status_code==200, "withdraw")
        ok(ext.get("/api/capture/context", headers=header).status_code in (401,403), "withdraw revokes capture")
    ok(not client.cookies and client.get("/api/auth/me").status_code==403,"logout and reset")
    ok(set_mode("local").status_code == 200 and client.get("/api/auth/me").status_code==401, "no retained session")
    ok(client.post("/api/auth/login",headers=auth,json=user).status_code == 200,"login after new choice")
    ok(client.get("/api/projects/"+str(p.json()["id"])).status_code==200,"project preserved")
    return checks


def browser_check(browser, base, shots=None):
    for width in (1440,390):
        tab=browser.new_context(viewport={"width":width,"height":900}).new_page()
        calls,errors=[],[]
        tab.on('pageerror',lambda err: errors.append(str(err)))
        tab.on("request",lambda req: calls.append(req.url))
        tab.goto(base+"/#operations",wait_until="networkidle")
        expect(tab.locator('#localMode')).to_be_visible()
        assert all(url.startswith(base+"/") and "/api/" not in url and "/assets/" not in url for url in calls),calls
        assert tab.evaluate("!localStorage.length && !sessionStorage.length && document.documentElement.scrollWidth<=innerWidth")
        if shots:
            tab.screenshot(path=shots/f"choice-{width}.png", full_page=True)
        tab.locator("#localMode").click()
        expect(tab.locator("#loginForm")).to_be_visible()
        tab.locator("#tokenModal .store-settings").click()
        expect(tab.locator('#current')).to_contain_text("仅使用本地功能")
        tab.locator('#captureMode').click()
        expect(tab.locator("#loginForm")).to_be_visible()
        tab.locator("#tokenModal .store-settings").click()
        expect(tab.locator('#current')).to_contain_text("已启用联网采集")
        if shots:
            tab.screenshot(path=shots/f"settings-{width}.png",full_page=True)
        second = tab.context.new_page()
        second.goto(base+"/share/isolated-check")
        expect(second.locator('#localMode')).to_have_count(0)
        tab.locator("#withdraw").click()
        expect(second.locator('#localMode')).to_be_visible()
        second.close()
        expect(tab.locator('#localMode')).to_be_visible()
        expect(tab.locator('#current')).to_be_hidden()
        tab.wait_for_load_state('networkidle')
        assert not tab.context.cookies() and not errors,errors
        tab.context.close()
        print("PASS browser",width,flush=True)


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--chromium")
    p.add_argument("--out", type=Path)
    args=p.parse_args()
    if args.out:
        args.out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (api,base,_,password):
        checks=exercise(api,password)
        print("PASS store",len(checks),flush=True)
        with sync_playwright() as pw:
            b=pw.chromium.launch(executable_path=args.chromium)
            browser_check(b,base,args.out)
            b.close()
