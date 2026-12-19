"""Verify a real camera clip and operator-supplied review export in a disposable project."""
import argparse
import runpy
import time
import shutil
import hashlib
import secrets
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def run(client, base, browser, args):
    def api(method, path, **kwargs):
        response = client.request(method,path,**kwargs)
        assert response.is_success,(path,response.status_code,response.text[:140])
        return response.json()

    token = api("POST","/api/auth/bootstrap",json={"username":"camera","display_name":"QA",
                "password":secrets.token_urlsafe(24)})["token"]
    client.headers["Authorization"] = "Bearer " + token
    client.cookies.clear()
    project = api("POST","/api/projects",json={"name":"Camera QA"})["id"]
    def digest(path):
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").digest()

    original = digest(args.source)
    if args.source.stat().st_size < 100*1024*1024:
        file = api("POST","/api/uploads",headers={"X-Filename":args.source.name},content=args.source.read_bytes())["file"]
    else:
        lib = args.library
        shutil.copyfile(args.source,lib / args.source.name)
        library = next((i for i in api("GET","/api/libraries") if i["path"]==str(lib)),None)
        library = library or api("POST","/api/libraries",json={"name":"Camera","path":str(lib)})
        api("POST",f"/api/libraries/{library['id']}/discover")
        for _ in range(180):
            rows = api("GET",f"/api/files?library_id={library['id']}")["items"]
            file = next((f for f in rows if f["name"]==args.source.name),None)
            if file:
                break
            time.sleep(.3)
        assert file
    print("Uploaded",args.source.name,flush=True)
    asset = api("POST",f"/api/projects/{project}/assets",json={"file_id":file["id"],"title":"Camera review"})
    version = asset["cover_version_id"]
    prefix = f"/api/asset-versions/{version}"
    url = prefix+"/camera-review?fps="+args.fps+"&frames="
    assert client.post(url+str(args.frames+1),content=args.movie.read_bytes()).status_code==409
    assert client.post(url+str(args.frames),content=b"bad video").status_code==409
    team = browser.new_page(viewport={"width":1360,"height":900})
    team.goto(base+"/assets/styles.css")
    team.evaluate("""t=>{localStorage.setItem('nasAiToken',t);
        localStorage.setItem('nasAiOnboardingDismissed','1')}""", token)
    team.goto(base+f"/#project?project={project}&asset={asset['id']}")
    if args.expect_auto:
        team.locator("#assetReviewModal.open").wait_for()
        assert not team.locator("#pairCamera:enabled:visible").count()
    else:
        team.locator("#pairCamera").click(timeout=15000)
        form = team.locator("#cameraPairForm")
        form.locator("[name=movie]").set_input_files(args.movie)
        form.locator("[name=fps]").fill(args.fps)
        form.locator("[name=frames]").fill(str(args.frames))
        form.locator("[type=checkbox]").check()
        team.locator("#cameraPairModal .modal-card").screenshot(path=args.output/"pair.png")
        with team.expect_response(lambda r:"/camera-review?" in r.url,timeout=120000) as pending:
            form.locator("button").click()
        assert pending.value.status==201, pending.value.text()[:160]
        expect(team.locator("#pairCamera")).to_contain_text("已配对")
    team.wait_for_function("()=>document.querySelector('#reviewCanvas video')?.readyState>=2",timeout=18000)
    team.locator('#reviewCanvas').screenshot(path=args.output/'team.png')
    assert client.post(url+str(args.frames),content=args.movie.read_bytes()).status_code==409
    ticket = api("POST",prefix+"/ticket?variant=original")
    actual_hash = hashlib.sha256()
    with client.stream("GET",ticket["url"],timeout=100) as content:
        content.raise_for_status()
        for block in content.iter_bytes(1024*1024):
            actual_hash.update(block)
    assert actual_hash.digest()==original==digest(args.source)
    actual = api("GET",f"/api/assets/{asset['id']}")["versions"][0]
    if args.expect_auto:
        assert not actual["paired_frames"] and actual["proxy_status"]=="ready"
        expect(team.locator("#pairCamera")).to_be_hidden()
        print("PASS automatic camera decode, manual pairing blocked, original retained")
    else:
        assert actual["paired_frames"] == args.frames and actual["proxy_status"]=="ready"
    print("PASS operator validation, bad frames, corrupt input, team decoded, duplicate denied, original bytes")
    for stamp in (False, True):
        link = api("POST",f"/api/projects/{project}/shares",json={"asset_id":asset["id"],"version_id":version,
            "name":"Client QA","file_watermark":stamp,"watermark_text":"TEST" if stamp else "","can_download":False})
        guest = browser.new_page(viewport={"width":390,"height":844})
        guest.goto(base+link["url"])
        guest.wait_for_function("()=>document.querySelector('.public-asset-stage video')?.readyState>=2",timeout=60000)
        media = guest.locator(".public-asset-stage video")
        assert media.evaluate("v=>v.videoWidth>0")
        guest.locator(".public-asset-stage").screenshot(path=args.output/("marked.png" if stamp else "guest.png"))
        issued = media.evaluate("v=>v.src")
        assert client.get(issued).headers["content-type"].startswith("video/mp4")
        api("PUT",f"/api/shares/{link['id']}/enabled?enabled=false")
        assert client.get(issued).status_code==403
        guest.close()
        print("PASS client playback and revocation, file watermark",stamp)
    if args.expect_auto:
        return
    import httpx
    endpoint = prefix + "/camera-review?key="
    assert httpx.delete(base+endpoint+actual["pair_key"],trust_env=False).status_code in (401,403)
    assert client.delete(endpoint+"0"*24).status_code==409
    team.locator("#pairCamera").click()
    with team.expect_response(lambda r: r.request.method=="DELETE" and "/camera-review?" in r.url) as response:
        team.get_by_role("button",name="确认解除配对",exact=True).click(timeout=5000)
    assert response.value.status==200 and response.value.json()["cache_cleanup_pending"]==0
    assert client.delete(endpoint+actual["pair_key"]).status_code==409
    assert not api("GET",f"/api/assets/{asset['id']}")["versions"][0].get("paired_frames")
    assert original==digest(args.source)
    print("PASS remove in UI, unauthenticated, stale and repeated removal denied, source unchanged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--movie",type=Path,required=True)
    parser.add_argument("--fps",required=True)
    parser.add_argument("--frames",type=int,required=True)
    parser.add_argument("--chromium")
    parser.add_argument("--expect-auto",action="store_true")
    parser.add_argument("--firefox",action="store_true")
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        with private_app(Path(tmp)) as (client,base,lib):
            args.library = lib.resolve()
            browser = pw.firefox.launch() if args.firefox else pw.chromium.launch(executable_path=args.chromium)
            try:
                run(client,base,browser,args)
            finally:
                for index,ctx in enumerate(browser.contexts):
                    for page in ctx.pages:
                        page.screenshot(path=args.output/f"end-{index}.png")
                browser.close()
