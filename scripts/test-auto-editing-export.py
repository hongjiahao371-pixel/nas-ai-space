"""Prove opt-in export only writes to our disposable media tree."""
from pathlib import Path
import argparse
import hashlib
import json
import runpy
import secrets
import subprocess
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]


def verify(c, base, library, page, out):
    def api(method,path,**kw):
        r = c.request(method,path,**kw)
        assert r.is_success, (path,r.status_code,r.text[:140])
        return r.json()

    token = api('POST','/api/auth/bootstrap',json={
        'username':'producer', 'display_name':'QA', 'password':secrets.token_urlsafe(24)
    })['token']
    c.headers['Authorization'] = 'Bearer '+token
    c.cookies.clear()
    inbox = library/'incoming'
    inbox.mkdir()
    project = api('POST','/api/projects',json={'name':'素材与剪辑', 'directory':str(inbox)})['id']
    root = '/api/projects/'+str(project)
    page.goto(base+'/assets/styles.css')
    page.evaluate("""t=>{localStorage.setItem('nasAiToken',t);
                    localStorage.setItem('nasAiOnboardingDismissed','1')}""",token)
    page.goto(base+'/#project?project='+str(project))
    page.locator('#projectNasButton').click()
    form = page.locator('#projectNasForm')
    option = form.locator('[name=sidecar]')
    expect(option).not_to_be_checked()
    form.locator('[name=editing]').select_option('720p')
    form.locator('[name=auto_sync]').check()
    option.check()
    form.screenshot(path=out/'export.png')
    form.locator('button.primary').click()
    page.locator('#dialogCancel').click()
    assert not api('GET',root)['nas'].get('ingest',{}).get('sidecar')
    form.locator('button.primary').click()
    page.locator('#dialogConfirm').click()
    expect(form).to_be_hidden()
    assert api('GET',root)['nas']['ingest']['sidecar']
    source = library.parent/'clip.mov'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=480x270:rate=25:duration=2',
                    '-f','lavfi','-i','sine=frequency=580:duration=2','-c:v','libx264','-c:a','aac',
                    '-timecode','01:00:00:00',str(source)],check=True)
    data = source.read_bytes()
    digest = hashlib.sha256(data).digest()
    video = inbox/source.name
    source.rename(video)

    def ready(title):
        for _ in range(140):
            items = api('GET',root+'/assets')['items']
            row = next((item for item in items if item['title']==title),None)
            if row:
                details = api('GET',f"/api/asset-versions/{row['version_id']}/editing-proxy")
                if details['ready']:
                    return details['manifest']
            time.sleep(.5)
        raise AssertionError('ProRes not ready')
    manifest = ready(video.name)
    mov = inbox/manifest['proxy_relative_path']
    for _ in range(60):
        if mov.exists() and mov.stat().st_size==manifest['proxy_bytes']:
            break
        time.sleep(.25)
    assert mov.is_file() and '.nasAIProxy' in mov.parts
    assert list(mov.parent.glob('*.json'))
    streams = json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-of','json',mov]))['streams']
    assert streams[0]['codec_name']=='prores' and int(streams[0]['nb_frames'])==50
    assert any(s['codec_type']=='audio' for s in streams)
    assert hashlib.sha256(video.read_bytes()).digest()==digest
    print('PASS admin consent, original retained, automatic ProRes MOV, 50 frames and audio, sidecar manifest',flush=True)
    # Use the actual downloaded helper with the automatically published ProRes files.
    import sys
    import xml.etree.ElementTree as ET
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.services.review_interchange import _fcpxml
    asset_id = api("GET", root+"/assets")["items"][0]["id"]
    page.goto(base+f"/#project?project={project}&asset={asset_id}")
    page.locator("#openEditingProxy").click()
    modal = page.locator("#editingProxyModal")
    modal.locator("summary").click()
    with page.expect_download() as item:
        modal.locator("a[download]").click()
    tool = library.parent/"editor_link.py"
    item.value.save_as(tool)
    assert tool.read_bytes() == Path("app/static/editor_link.py").read_bytes()
    modal.locator(".modal-card").screenshot(path=out/"link.png")
    modal.locator("[data-close]").click()
    page.locator("#closeAssetReview").click()
    xml = _fcpxml([dict(kind="video", title="剪辑", file_name=video.name, duration=2,
                        frame_rate=25, time_start=.2, author="QA", body="保留此处")],"00:00:00:00",False)
    review = tool.with_name("review.fcpxml")
    review.write_bytes(xml.replace(b"file://localhost/clip.mov",video.as_uri().encode()))
    linked = tool.with_name("linked.fcpxml")
    jsx = tool.with_name("attach.jsx")
    subprocess.run([sys.executable,tool,"--fcpxml",review,"-o",linked,video],check=True)
    root_xml = ET.parse(linked)
    assert root_xml.find(".//media-rep[@kind='original-media']").get("src") == video.as_uri()
    assert root_xml.find(".//media-rep[@kind='proxy-media']").get("src") == mov.as_uri()
    assert root_xml.find(".//marker").attrib==ET.parse(review).find(".//marker").attrib
    subprocess.run([sys.executable,tool,"--premiere","-o",jsx,video],check=True)
    sandbox = page.context.browser.new_page()
    try:
        for confirmed in (False,True):
            result = sandbox.evaluate("""({jsx,src,dst,size,bytes,confirmed})=>{
              const calls=[], messages=[];
              function File(p){this.exists=true;this.fsName=p;this.length=p===src?size:bytes;}
              function clip(path,used=false) {return {getMediaPath:()=>path,hasProxy:()=>used,
                canProxy:()=>true,attachProxy:(file,mode)=>{calls.push([file,mode]);used=true;return 0;}};}
              const children=[clip(src,true),clip('/another/clip.mov'),clip(src)];children.numItems=3;
              const app={project:{rootItem:{children}}};
              const ProjectItemType={BIN:2},confirm=()=>confirmed,alert=m=>messages.push(m);
              eval(jsx);return {calls,messages};
            }""",dict(jsx=jsx.read_text(),src=str(video),dst=str(mov),size=video.stat().st_size,
                       bytes=mov.stat().st_size,confirmed=confirmed))
            assert result["calls"]==([[str(mov),0]] if confirmed else []),result
    finally:
        sandbox.close()
    assert hashlib.sha256(video.read_bytes()).digest()==digest
    print("PASS UI download, FCPXML original + proxy + marker, Premiere JSX mocked API cancel, skip, attach")
    page.locator('#projectNasButton').click()
    expect(option).to_be_checked()
    option.uncheck()
    form.locator('button.primary').click()
    expect(form).to_be_hidden()
    assert not api('GET',root)['nas']['ingest'].get('sidecar')
    (inbox/'next.mov').write_bytes(data)
    other = ready('next.mov')
    time.sleep(1)
    assert not (inbox/other['proxy_relative_path']).exists()
    assert mov.exists() and api('GET',root+'/assets')['total']==2
    print('PASS disabled retains existing export, next video cached only, no recursive import',flush=True)


if __name__=='__main__':
    args=argparse.ArgumentParser()
    args.add_argument('--chromium')
    args.add_argument('--output',type=Path,required=True)
    opt=args.parse_args()
    opt.output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as temp,sync_playwright() as pw:
        path=Path(temp).resolve()
        lib=path/'library'
        with private_app(path,extra_env={'NAS_AI_MUTATION_ROOTS':f'{lib}={lib}',
            'NAS_AI_WATCH_ENABLED':'true','NAS_AI_WATCH_POLL_SECONDS':'5','NAS_AI_WATCH_DEBOUNCE_SECONDS':'1'}) as session:
            browser=pw.chromium.launch(executable_path=opt.chromium)
            page=browser.new_page(viewport={'width':1360,'height':940})
            page.set_default_timeout(9000)
            try:
                verify(*session,page,opt.output)
            finally:
                page.screenshot(path=opt.output/'end.png')
                (opt.output/'server.log').write_bytes((path/'server.log').read_bytes())
                browser.close()
