"""Render two embedded animation clips and a perspective sheet in all three views."""
import argparse
import io
import json
import runpy
import secrets
import struct
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright, expect


def animated_glb():
    # A triangular part with both a rotation and translation take.
    values = [[-1,-1,0, 1,-1,0, 0,1,0], [0,1], [0,0,0,1, 0,0,1,0], [0,0,0, .6,0,0]]
    blob = b''
    views = []
    for segment in values:
        raw = struct.pack('<%df' % len(segment), *segment)
        views.append(dict(buffer=0, byteOffset=len(blob), byteLength=len(raw)))
        blob += raw
    doc = dict(asset={'version':'2.0'}, scene=0, scenes=[dict(nodes=[0])], nodes=[dict(mesh=0,name='Part')],
               meshes=[dict(primitives=[dict(attributes={'POSITION':0},material=0)])],
               materials=[dict(doubleSided=True,pbrMetallicRoughness=dict(baseColorFactor=[.08,.55,1,1],metallicFactor=0))],
               buffers=[dict(byteLength=len(blob))],bufferViews=views,
               accessors=[dict(bufferView=i, componentType=5126, count=n, type=t)
                          for i,(n,t) in enumerate([(3,'VEC3'),(2,'SCALAR'),(2,'VEC4'),(2,'VEC3')])],
               animations=[dict(name=name,samplers=[dict(input=1,output=i+2)],
                                channels=[dict(sampler=0,target=dict(node=0,path=path))])
                           for i,(name,path) in enumerate([('转动','rotation'),('移动','translation')])])
    doc['accessors'][0].update(min=[-1,-1,0],max=[1,1,0])
    doc['accessors'][1].update(min=[0],max=[1])
    data = json.dumps(doc).encode()
    data += b' ' * (-len(data)%4)
    return struct.pack('<4s4I',b'glTF',2,28+len(data)+len(blob),len(data),0x4e4f534a)+data+struct.pack('<I4s',len(blob),b'BIN\0')+blob


def perspective():
    pairs = [(0,'SECTION'),(2,'ENTITIES')]
    for depth in (0, 5):
        for sign in (-1,1):
            for x,y,u,v in ((-1,sign,1,sign),(sign,-1,sign,1)):
                pairs += [(0,'LINE'),(8,'0'),(62,3 if depth else 5),
                          (10,x),(20,y),(30,depth),(11,u),(21,v),(31,depth)]
    for x in (-1,1):
        for y in (-1,1):
            pairs += [(0,'LINE'),(8,'0'),(62,2),(10,x),(20,y),(30,0),(11,x),(21,y),(31,5)]
    pairs += [(0,'VIEWPORT'),(5,'F1'),(67,1),(8,'0'),(10,0),(20,0),(40,12),(41,8),
              (68,2),(69,2),(16,0),(26,0),(36,10),(42,30),(45,8),(90,1),(0,'ENDSEC'),(0,'EOF')]
    return ''.join(f'{k:3}\n{v}\n' for k,v in pairs)


def exercise(page, base, route, host, name, screenshots):
    page.goto('about:blank')
    page.goto(base + route)
    if route.startswith('/share/'):
        page.locator('[data-open-public-model]').first.click()
    panel = page.locator(host).first
    controls = panel.locator('.model-preview-controls')
    expect(controls).to_be_visible(timeout=25000)
    canvas = panel.locator('canvas.model-review-canvas')
    if name.endswith('glb'):
        take = panel.locator('.model-clips select')
        expect(take.locator('option')).to_have_count(2)
        def pixels():
            return Image.open(io.BytesIO(canvas.screenshot())).convert('RGB')
        original = pixels()
        panel.get_by_role('button',name='播放动画').click()
        page.wait_for_timeout(120)
        panel.get_by_role('button',name='暂停动画').click(timeout=2200)
        position = panel.locator('.model-clips input')
        paused = position.input_value()
        page.wait_for_timeout(120)
        assert 0 < float(paused) < 1 and position.input_value() == paused
        panel.get_by_role('button',name='播放动画').click()
        expect(panel.get_by_role('button',name='播放动画')).to_be_visible(timeout=6000)
        assert float(position.input_value()) == 1
        assert ImageChops.difference(original,pixels()).getbbox()
        take.select_option('1')
        panel.locator('.model-clips input').evaluate("el=>{el.value=.7;el.dispatchEvent(new Event('input'))}")
        expect(panel.locator('.model-clips span')).to_contain_text('0.70')
        assert ImageChops.difference(original,pixels()).getbbox()
        panel.get_by_role('button',name='初始姿态').click()
        expect(panel.locator('.model-clips span')).to_contain_text('0.00')
    else:
        picker = panel.locator('[data-cad-layout]')
        expect(picker).to_be_visible()
        picker.select_option(index=1)
        expect(panel.locator('.model-format-notice')).to_have_count(0)
        image = Image.open(io.BytesIO(canvas.screenshot())).convert('RGB')
        # Two identical squares at z=0 and z=5, with camera distance 10.
        # Measure the projected spans, independent of antialiasing and exposure.
        y = image.height // 2
        pixels = [image.getpixel((x,y)) for x in range(image.width)]
        near = [x for x,(r,g,b) in enumerate(pixels) if g>50 and g>1.25*r and g>1.4*b]
        far = [x for x,(r,g,b) in enumerate(pixels) if b>50 and b>2*r and b>2*g]
        assert near and far and abs((max(near)-min(near))/(max(far)-min(far))-2)<.08,(near,far)
    if screenshots:
        page.screenshot(path=screenshots/(name+'-'+host.lstrip('#.')+'.png'))
    print(name,host,'PASS',flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--chromium')
    parser.add_argument('--screens',type=Path)
    args=parser.parse_args()
    if args.screens:
        args.screens.mkdir(exist_ok=True)
    private_app=runpy.run_path(str(Path(__file__).with_name('test-audio-review-cues.py')))['private_app']
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (api,base,lib),sync_playwright() as pw:
        def req(method,url,**kw):
            r=api.request(method,url,**kw)
            r.raise_for_status()
            return r.json()
        token=req('POST','/api/auth/bootstrap',json=dict(username='model-qa',display_name='QA',password=secrets.token_urlsafe(24)))['token']
        api.headers['Authorization']='Bearer '+token
        (lib/'part.glb').write_bytes(animated_glb())
        (lib/'views.dxf').write_text(perspective())
        library=next((x for x in req('GET','/api/libraries') if x['path']==str(lib)),None) or req('POST','/api/libraries',json=dict(name='Test',path=str(lib)))
        req('POST',f"/api/libraries/{library['id']}/discover")
        for _ in range(100):
            files={f['name']:f['id'] for f in req('GET',f"/api/files?library_id={library['id']}")['items']}
            if {'part.glb','views.dxf'}<=files.keys():
                break
            time.sleep(.1)
        project=req('POST','/api/projects',json={'name':'Model QA'})['id']
        browser=pw.chromium.launch(executable_path=args.chromium,args=['--enable-unsafe-swiftshader'])
        member=browser.new_page(viewport=dict(width=1180,height=820))
        visitor=browser.new_page(viewport=dict(width=390,height=844))
        errors=[]
        for page in (member,visitor):
            page.on('pageerror',lambda e:errors.append(e))
        member.goto(base+'/assets/styles.css')
        member.evaluate("t=>{localStorage.setItem('nasAiToken',t);localStorage.setItem('nasAiOnboardingDismissed','1')}",token)
        for name in ['views.dxf','part.glb']:
            fid=files[name]
            aid=req('POST',f'/api/projects/{project}/assets',json=dict(file_id=fid,title=name))['id']
            link=req('POST',f'/api/projects/{project}/shares',json=dict(name='Test',asset_id=aid,can_download=False))
            exercise(member,base,f'/#library?file={fid}','#filePreview',name,args.screens)
            exercise(member,base,f'/#project?project={project}&asset={aid}','#reviewCanvas',name,args.screens)
            exercise(visitor,base,'/share/'+link['token'],'.public-asset-stage',name,args.screens)
        assert not errors,errors
        browser.close()


if __name__=='__main__':
    main()
