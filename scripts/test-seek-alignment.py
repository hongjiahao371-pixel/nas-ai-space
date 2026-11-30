#!/usr/bin/env python3
"""Run generated format/link/comparison acceptance in an isolated local service.
Requires application dependencies, FFmpeg and `pip install playwright` plus a
Chromium installation. Use --chromium to point at an existing test browser.
"""
from pathlib import Path
import argparse, io, json, os, socket, subprocess, sys, time
import httpx
from PIL import Image
from playwright.sync_api import sync_playwright, expect
from seek_fixtures import make_fixtures

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--evidence',type=Path,required=True)
parser.add_argument('--chromium',help='Path to a Chromium test binary; default uses Playwright installation')
args=parser.parse_args()
q=args.evidence.resolve()
if q.exists() and any(q.iterdir()):raise SystemExit('Use a new empty evidence directory')
q.mkdir(parents=True,exist_ok=True)
root=Path(__file__).resolve().parents[1]
fixtures=make_fixtures(q/'fixtures')
with socket.socket() as sock:
    sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
base=f'http://127.0.0.1:{port}'
env={**os.environ,'NAS_AI_DATA_DIR':str(q/'data'),'NAS_AI_SCAN_ROOT':str(q/'fixtures'),'NAS_AI_API_TOKEN':'',
 'NAS_AI_QDRANT_URL':'http://127.0.0.1:1','NAS_AI_LOCAL_AI_URL':'','NAS_AI_EMBEDDING_MODEL':'','NAS_AI_VISION_MODEL':'','NAS_AI_CHAT_MODEL':'',
 'NAS_AI_MULTIMODAL_ENABLED':'false','NAS_AI_AUTO_INDEX_ENABLED':'false','NAS_AI_WATCH_ENABLED':'false','NAS_AI_AUTOMATIC_BACKUP_ENABLED':'false',
 'NAS_AI_BACKGROUND_MEMORY_FLOOR_MB':'0','NAS_AI_MIN_FREE_SWAP_MB':'0','NO_PROXY':'*','no_proxy':'*'}
log=(q/'server.log').open('w')
server=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port',str(port),'--no-access-log'],cwd=root,env=env,stdout=log,stderr=log)
c=httpx.Client(base_url=base,trust_env=False,timeout=30)
def req(method,path,**kw):
    r=c.request(method,path,**kw);r.raise_for_status();return r.json()
try:
    for _ in range(100):
        try:
            if c.get('/api/health').is_success:break
        except httpx.HTTPError:pass
        time.sleep(.1)
    login=req('POST','/api/auth/bootstrap',json={'username':'qa-owner','display_name':'QA Owner','password':'Temporary-Fixture-Only'})
    token=login['token'];c.cookies.clear();c.headers['Authorization']='Bearer '+token
    lib=req('POST','/api/libraries',json={'name':'Acceptance fixtures','path':str(q/'fixtures')})
    req('POST',f"/api/libraries/{lib['id']}/discover")
    for _ in range(150):
        files=req('GET','/api/files?limit=200')['items']
        if len(files)==len(fixtures):break
        time.sleep(.1)
    assert len(files)==len(fixtures)
    project=req('POST','/api/projects',json={'name':'Seek alignment acceptance'})
    folder=req('POST',f"/api/projects/{project['id']}/folders",json={'name':'Direct-link folder'})
    assets={};byname={f['name']:f for f in files}
    for f in files:
        assets[f['name']]=req('POST',f"/api/projects/{project['id']}/assets",json={'file_id':f['id'],'title':f['name'],'folder_id':folder['id']})
    video=assets['video-1.mp4']
    for name in ['video-2.mp4','video-3.mp4']:
        req('POST',f"/api/assets/{video['id']}/versions",json={'file_id':byname[name]['id'],'label':name})
    req('POST',f"/api/assets/{assets['image-1.png']['id']}/versions",json={'file_id':byname['image-2.png']['id']})
    video=req('GET',f"/api/assets/{video['id']}")
    comment=req('POST',f"/api/assets/{video['id']}/comments",json={'version_id':video['versions'][-1]['id'],'body':'Pinned comment on oldest version','time_start':1.25})
    reply=req('POST',f"/api/assets/{video['id']}/comments",json={'parent_id':comment['id'],'version_id':comment['version_id'],'body':'Direct reply link'})
    req('PUT',f"/api/comments/{comment['id']}/resolve",json={'resolved':True})
    seed={'project':project['id'],'folder':folder['id'],'assets':{n:{'id':a['id'],'version':a['cover_version_id']} for n,a in assets.items()},'files':{n:f['id'] for n,f in byname.items()},'video':video,'comment':comment,'reply':reply}
    out=q/'browser';out.mkdir()
    checks=[]
    def record(name,**kw):
     row={'check':name,**kw};checks.append(row);print(json.dumps(row),flush=True);(out/'checks.json').write_text(json.dumps(checks,indent=2))
    def wait_js(page, expression):
     for _ in range(150):
      try:
       if page.evaluate(expression):return
      except Exception:pass
      time.sleep(.1)
     raise AssertionError('Condition not reached: '+expression)
    def asseturl(name,extra=''):
     return base+f"/#project?project={seed['project']}&asset={seed['assets'][name]['id']}"+extra
    with sync_playwright() as pw:
     browser=pw.chromium.launch(executable_path=args.chromium,headless=True,args=['--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader'])
     ctx=browser.new_context(viewport={'width':1440,'height':1000},permissions=['clipboard-read','clipboard-write'])
     ctx.add_init_script('localStorage.setItem("nasAiToken",'+json.dumps(token)+');localStorage.setItem("nasAiOnboardingDismissed","1");')
     page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
     try:
      page.goto(base+f"/#project?project={seed['project']}&folder={seed['folder']}")
      expect(page.locator('#projectTitle')).to_have_text('Seek alignment acceptance',timeout=30000)
      expect(page.locator(f'[data-project-folder="{seed["folder"]}"]')).to_have_class('folder-item active')
      page.locator('#copyProjectLocation').click();wait_js(page, 'navigator.clipboard.readText().then(x=>x.includes("#project?"))');time.sleep(.1);link=page.evaluate('navigator.clipboard.readText()');assert f'folder={seed["folder"]}' in link and 'token' not in link;record('folder-link',url=link)
      page.goto(asseturl('video-1.mp4',f"&version={seed['comment']['version_id']}&comment={seed['comment']['id']}"))
      expect(page.locator(f'[data-review-comment="{seed["comment"]["id"]}"].linked-comment')).to_be_visible(timeout=30000)
      expect(page.locator('#reviewVersionSelect')).to_have_value(str(seed['comment']['version_id']))
      wait_js(page, 'Math.abs(document.querySelector("#reviewCanvas video").currentTime-1.25)<.1')
      page.locator(f'[data-copy-comment-link="{seed["reply"]["id"]}"]').click();wait_js(page, 'navigator.clipboard.readText().then(x=>x.includes("#project?"))');time.sleep(.1);link=page.evaluate('navigator.clipboard.readText()');assert f'comment={seed["reply"]["id"]}' in link
      page.goto(link);expect(page.locator(f'[data-review-comment="{seed["reply"]["id"]}"].linked-comment')).to_be_visible();page.screenshot(path=str(out/'comment-direct.png'));record('old-version-resolved-comment-and-reply-link',time=page.locator('#reviewCanvas video').evaluate('(el)=>el.currentTime'))
      page.locator('#closeAssetReview').click()
      page.goto(base+f"/#library?file={seed['files']['image-1.png']}")
      expect(page.locator('#fileName')).to_have_text('image-1.png');page.locator('#copyFileLocation').click();wait_js(page, 'navigator.clipboard.readText().then(x=>x.includes("#library?"))');assert f"file={seed['files']['image-1.png']}" in page.evaluate('navigator.clipboard.readText()');page.locator('#fileModal [data-close]').click();record('library-file-link')
      page.goto(asseturl('video-1.mp4'));expect(page.locator('#reviewAssetTitle')).to_have_text('video-1.mp4')
      wait_js(page, 'state.currentAsset?.title === "video-1.mp4" && document.querySelector("#assetReviewModal").classList.contains("open") && document.querySelector("#reviewCanvas video")?.readyState >= 1')
      page.evaluate('async()=>{const v=state.currentVersionId;await Promise.all([loadReviewVersion(v),loadReviewVersion(v)])}')
      expect(page.locator('#reviewCanvas video')).to_have_count(1)
      record('overlapping-review-requests-have-one-player')
      page.locator('#compareVersions').click()
      expect(page.locator('#reviewCanvas video')).to_have_count(2)
      wait_js(page, 'Array.from(document.querySelectorAll("#reviewCanvas video")).every(v=>v.readyState>=2)')
      page.locator('#playPause').click();wait_js(page, 'Array.from(document.querySelectorAll("#reviewCanvas video")).every(v=>!v.paused && v.currentTime>.5)')
      times=page.locator('#reviewCanvas video').evaluate_all('(items)=>items.map(x=>x.currentTime)');assert abs(times[0]-times[1])<.16,times
      page.locator('#playPause').click();wait_js(page, 'Array.from(document.querySelectorAll("#reviewCanvas video")).every(v=>v.paused)')
      page.locator('#reviewCanvas video').nth(1).evaluate('(v)=>{v.currentTime=2;v.playbackRate=1.5}')
      wait_js(page, 'Array.from(document.querySelectorAll("#reviewCanvas video")).every(v=>Math.abs(v.currentTime-2)<.05&&v.playbackRate===1.5)')
      page.locator('#stepForward').click();wait_js(page, 'Array.from(document.querySelectorAll("#reviewCanvas video")).every(v=>v.currentTime>2.02)')
      versions=seed['video']['versions'];page.locator('[data-compare-left]').select_option(str(versions[-1]['id']))
      wait_js(page, 'document.querySelectorAll("#reviewCanvas video").length===2 && Array.from(document.querySelectorAll("#reviewCanvas video")).every(v=>v.readyState>=2)')
      page.screenshot(path=str(out/'video-comparison.png'));record('video-sync-play-pause-seek-rate-frame-and-version-selection',times=times)
      page.locator('#compareVersions').click();expect(page.locator('#reviewCanvas video')).to_have_count(1);page.locator('#closeAssetReview').click()
      page.goto(asseturl('image-1.png'));expect(page.locator('#reviewAssetTitle')).to_have_text('image-1.png');page.locator('#compareVersions').click();page.locator('.compare-slider').fill('70');assert '30%' in page.locator('.compare-overlay').get_attribute('style');record('image-compare-wipe');page.locator('#closeAssetReview').click()
      for name in ['ascii-mesh.ply','binary-mesh.ply','ascii-points.ply','binary-points.ply','ascii.pcd','binary.pcd','compressed.pcd','points.xyz','cube.vtk','cube.vtp','cube.amf','compressed.amf','cube.dae','materials.mtl','cube.usda','cube.usd','cube.usdz']:
       page.goto(asseturl(name));expect(page.locator('#reviewAssetTitle')).to_have_text(name)
       try:expect(page.locator('#reviewCanvas .model-preview-controls')).to_be_visible(timeout=15000)
       except Exception:
        print(page.locator('#reviewCanvas').inner_text(),flush=True);raise
       canvas=page.locator('#reviewCanvas canvas');png=canvas.screenshot();img=Image.open(io.BytesIO(png)).convert('RGB');img=img.crop((10,80,img.width-10,img.height-70));colors=img.getcolors(img.width*img.height);assert sum(count for count,rgb in colors if max(rgb)>60) >= (8 if ('points.ply' in name or name.endswith(('.pcd','.xyz'))) else 100),(name,colors[:3])
       before=canvas.screenshot();page.locator('[data-model-rotate]').click();time.sleep(.3);page.locator('[data-model-rotate]').click();after=canvas.screenshot();assert before!=after,name
       if 'points.ply' in name or name.endswith(('.pcd','.xyz')):
        size=page.locator('[data-model-points]');expect(size).to_be_visible();size.fill('7');assert after!=canvas.screenshot()
       (out/(name+'.png')).write_bytes(png);record('model-preview',file=name,colors=len(colors),rotation=True)
       page.locator('#closeAssetReview').click()
      for name in ['font.ttf','font.ttc','image.tif','image.jp2','image.ico','image.icns','image.jpe','image.apng']:
       page.goto(asseturl(name));expect(page.locator('#reviewAssetTitle')).to_have_text(name);wait_js(page, '(()=>{const i=document.querySelector("#reviewCanvas > img");return i&&i.naturalWidth>0})()');page.screenshot(path=str(out/(name+'.png')));record('image-or-font-preview',file=name);page.locator('#closeAssetReview').click()
      for name in ['unsupported.usd','invalid.ply']:
       page.goto(asseturl(name));expect(page.locator('#reviewCanvas .empty-state')).to_contain_text('素材暂时无法预览');record('invalid-or-unsupported-is-explicit',file=name);page.locator('#closeAssetReview').click()
      assert not errors,errors
      record('no-page-errors')
     except Exception:
      page.screenshot(path=str(out/'failure.png'));(out/'page-errors.json').write_text(json.dumps(errors));raise
     finally:ctx.close();browser.close()
finally:
    c.close();server.terminate()
    try:server.wait(timeout=15)
    except subprocess.TimeoutExpired:server.kill();server.wait(timeout=5)
    log.close()
