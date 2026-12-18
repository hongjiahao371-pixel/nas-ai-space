"""Check delivery templates and project AI scope on an isolated HTTP service."""
import argparse
import io
import runpy
import tempfile
import time
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect, sync_playwright


def run(client, base, chrome, output):
    seed = runpy.run_path(str(Path(__file__).with_name('test-delivery-rights.py')))['seed']
    token, link, _, original = seed(client)
    sid = link['id']
    project = client.get('/api/projects').json()[0]['id']
    for i in range(17):
        client.post('/api/projects', json={'name': f'Camera {i:02d}'}).raise_for_status()
    path = f'/api/shares/{sid}/settings'
    guest = '/api/public/shares/' + link['token']

    def version():
        return client.post(guest, json={}).json()['assets'][0]['versions'][0]

    def check_mark(side):
        for _ in range(100):
            v = version()
            if v['download_url']:
                break
            assert not v['media_url']
            time.sleep(.15)
        content = client.get(v['download_url']).content
        assert content != original
        with Image.open(io.BytesIO(content)) as im:
            red = [(x,y) for y in range(im.height) for x in range(im.width)
                   if im.getpixel((x,y))[0] > 180 and im.getpixel((x,y))[1] < 120]
            assert len(red) > 200
            assert all((x < im.width/2 and y < im.height/2) if side == 'tl' else
                       (x > im.width/2 and y > im.height/2) for x,y in red)
        return v

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome)
        page = browser.new_page(viewport={'width': 1240, 'height': 900})
        page.set_default_timeout(9000)
        errors = []
        page.on('pageerror', lambda e: (print('page error', str(e)[:200]), errors.append(str(e))))
        page.goto(base + '/assets/styles.css')
        page.evaluate("""t=>{localStorage.setItem("nasAiToken",t);
                         localStorage.setItem("nasAiOnboardingDismissed","1")}""", token)
        page.goto(base + '/#operations')
        page.locator('#openWorkspaceBranding').click()
        brand = page.locator('#workspaceBrandingForm')
        expect(brand).to_be_visible()
        data = io.BytesIO()
        Image.new('RGBA', (96,48), '#ff0000').save(data, 'PNG')
        with page.expect_response('**/api/branding/preview') as preview:
            brand.locator('[name=stamp_image]').set_input_files(
                {'name':'identity.png', 'mimeType':'image/png', 'buffer':data.getvalue()})
        assert preview.value.ok
        brand.locator('[name=stamp_position]').select_option('tl')
        brand.locator('[name=stamp_scale]').fill('39')
        brand.locator('[name=watermark_resolution]').select_option('480p')
        expect(brand.locator('.stamp-sample img')).to_be_visible()
        if output:
            brand.locator('.stamp-panel').screenshot(path=output / 'template.png')
        brand.locator('button.primary').click()
        expect(brand).to_be_hidden()
        page.goto(base + f'/#project?project={project}')
        page.locator('#projectShareButton').click()
        page.locator('#shareApplyTemplate').click()
        form = page.locator('#shareForm')
        expect(form.locator('[name=use_stamp_image]')).to_be_checked()
        expect(form.locator('[name=watermark_scale]')).to_have_value('39')
        form.locator('[name=name]').fill('新建打样')
        with page.expect_response('**/api/projects/*/shares') as created:
            form.locator('button.primary').click()
        assert created.value.ok
        new = created.value.json()
        assert client.get(f"/api/shares/{new['id']}/settings").json()['stamp_digest']
        print('Template, workspace preview and new delivery OK',flush=True)
        page.reload()
        page.goto(base + '/#deliveries')
        page.locator(f'[data-delivery-id="{sid}"] [data-delivery-settings]').click()
        panel = page.locator('#deliverySettingsForm')
        visitor = browser.new_page(viewport={'width':390,'height':844})
        visitor.goto(base + link['url'])
        visitor.locator('.public-field-editor summary').first.click()
        visitor.locator('[data-public-edit] select[name=rating]').select_option('5')
        with visitor.expect_response(lambda r: r.request.method == 'PATCH') as posted:
            visitor.locator('[data-public-edit] button').click()
        assert posted.value.ok
        page.locator('#toggleSelections').click()
        expect(page.locator('#selectionRows')).to_contain_text('5 星')
        page.locator('#selectionRating').select_option('0-0')
        expect(page.locator('#selectionInfo')).to_contain_text('没有符合')
        page.locator('#selectionRating').select_option('4-5')
        expect(page.locator('#selectionRows')).to_contain_text('海湾')
        if output:
            page.locator('#deliverySelections').screenshot(path=output/'ratings.png')
        with page.expect_download() as downloaded:
            page.locator('#exportSelections').click()
        import zipfile
        with zipfile.ZipFile(downloaded.value.path()) as book:
            assert '海湾' in book.read('xl/sharedStrings.xml').decode()
        visitor.close()
        print('Visitor star selection, manager filters and actual Excel download OK', flush=True)
        before = version()
        assert client.get(before['download_url']).content == original
        panel.locator('[name=file_watermark]').check()
        page.locator('#deliveryApplyTemplate').click()
        expect(panel.locator('[name=watermark_graphic]')).to_have_value('workspace')

        def save():
            panel.locator('button.primary').click()
            with page.expect_response(lambda r: r.url.endswith(path) and r.request.method == 'PATCH') as res:
                page.locator('#dialogConfirm').click()
            assert res.value.ok, res.value.text()[:160]
            expect(panel.locator('button.primary')).to_be_enabled()

        save()
        assert client.get(before['download_url']).status_code == 403
        stamped = check_mark('tl')
        panel.locator('[name=watermark_position]').select_option('br')
        panel.locator('[name=watermark_scale]').fill('22')
        panel.locator('[name=watermark_resolution]').select_option('720p')
        save()
        assert client.get(stamped['download_url']).status_code == 403
        assert client.get(path).json()['watermark_resolution'] == '720p'
        check_mark('br')
        panel.locator('[name=file_watermark]').uncheck()
        save()
        assert not version()['download_url'] and not client.get(path).json()['file_watermark']
        print('Existing link, downloaded pixels, stale tickets and removal OK', flush=True)

        page.reload()
        page.goto(base + '/#tasks')
        page.locator('#openIndexProjects').click()
        rows = page.locator('#indexScopeList input')
        expect(rows).to_have_count(15)
        rows.first.check()
        page.locator('#scopeNext').click()
        expect(rows).to_have_count(3)
        rows.last.check()
        page.locator('#scopeSave').click()
        page.locator('#dialogConfirm').click()
        expect(page.locator('#indexScopeSummary')).to_contain_text('已排除 2 个')
        page.locator('#indexScopeFilter [name=excluded_only]').check()
        expect(rows).to_have_count(2)
        assert all(r.is_checked() for r in rows.all())
        assert all(r.is_disabled() for r in page.locator('[data-reindex]').all())
        page.set_viewport_size({'width':390, 'height':844})
        assert page.locator('#indexProjectsModal .modal-card').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
        if output:
            page.screenshot(path=output / 'scope-mobile.png')
        page.locator('#scopeSelectPage').uncheck()
        page.locator('#scopeSave').click()
        page.locator('#dialogConfirm').click()
        expect(rows).to_have_count(0)
        page.locator('#indexScopeFilter [name=q]').fill('海岸')
        page.locator('#indexScopeFilter [name=excluded_only]').uncheck()
        expect(rows).to_have_count(1)
        page.locator('[data-reindex]').click()
        with page.expect_response('**/api/index/projects/*/reset') as reset:
            page.locator('#dialogConfirm').click()
        assert reset.value.status == 202 and reset.value.json()['files'] == 1, reset.value.text()
        print('Scope, cross-page selection, filter, mobile, restore and scoped reset OK', flush=True)
        assert not errors, errors
        browser.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--chromium')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(exist_ok=True, parents=True)
    private_app = runpy.run_path(str(Path(__file__).with_name('test-audio-review-cues.py')))['private_app']
    env = {'NAS_AI_MULTIMODAL_ENABLED':'true', 'NAS_AI_MULTIMODAL_URL':'http://127.0.0.1:1'}
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp), extra_env=env) as (client, url, _):
        run(client, url, args.chromium, args.output)
