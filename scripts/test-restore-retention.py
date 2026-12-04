"""Run both installer restore paths on an isolated Docker project with retention set to one."""
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from urllib.request import ProxyHandler, Request, build_opener

REPO = Path(__file__).resolve().parents[1]
HTTP = build_opener(ProxyHandler({}))


def request(base, path, body=None, *, method=None, token=None):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    data = json.dumps(body).encode() if body is not None else None
    with HTTP.open(Request(base + path, data=data, method=method, headers=headers), timeout=90) as response:
        return json.load(response)


def unused_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def wizard_location(project, folder, reset):
    from playwright.sync_api import expect, sync_playwright

    spec = importlib.util.spec_from_file_location('restore_wizard', project/'scripts/setup-web.py')
    wizard_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wizard_module)
    wizard = wizard_module.Wizard([folder])
    with ThreadingHTTPServer(('127.0.0.1', 0), wizard_module.handler_for(wizard)) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=os.environ['NAS_AI_TEST_WIZARD_CHROME'])
                page = browser.new_page(viewport={'width': 760, 'height': 900})
                page.goto(f'http://127.0.0.1:{server.server_port}/#{wizard.token}')
                panel = page.locator('#backupLocation')
                panel.locator('summary').click()
                if reset:
                    panel.get_by_text('换回默认位置', exact=True).click()
                else:
                    panel.get_by_text('可用存储位置', exact=True).click()
                    panel.get_by_role('button', name=folder.name, exact=True).click()
                    expect(panel.locator('input')).to_have_value(str(folder))
                    expect(panel.locator('#targetBackupSpace')).to_contain_text('可用')
                    panel.get_by_text('使用这个位置', exact=True).click()
                page.wait_for_function("document.querySelector('#result').textContent.length > 0", timeout=180000)
                assert page.locator('#result').inner_text() == '操作完成', list(wizard.log)
                assert bool(wizard.status()['external_backup']) != reset
                assert page.locator('#currentBackup').inner_text() == wizard.status()['backup_path']
                expect(panel.locator('#currentBackupSpace')).to_contain_text('可用')
                space = wizard.status()['backup_space']
                assert space['total'] == shutil.disk_usage(wizard.status()['backup_path']).total
                output = REPO/'restore-evidence'
                output.mkdir(exist_ok=True)
                panel.screenshot(path=str(output/f'{project.name}-{"default" if reset else "external"}.png'))
                print('Browser completed backup location change:', project.name, 'default' if reset else 'external', flush=True)
                browser.close()
        finally:
            server.shutdown()
            thread.join()


def exercise(project, mode, external, incremental=False):
    project.mkdir()
    name = 'restore-check-' + secrets.token_hex(5)
    key = secrets.token_hex(24)
    port, vector_port = unused_port(), unused_port()
    while port == vector_port:
        vector_port = unused_port()
    base = f'http://127.0.0.1:{port}'
    vectors = f'http://127.0.0.1:{vector_port}'
    for folder in ('media', 'uploads', 'recycle', 'custom data'):
        (project / folder).mkdir()
    shutil.copytree(REPO / 'scripts', project / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copyfile(REPO/'compose.backups.yml', project/'compose.backups.yml')
    storage = project.parent / (project.name + ' backup disk')
    storage.mkdir()
    module = project/'app/services/backup_store.py'
    module.parent.mkdir(parents=True)
    shutil.copyfile(REPO/'app/services/backup_store.py', module)
    control = project / 'scripts/nas-ai'
    (project / '.nas-ai-profile').write_text('cpu\n')
    config = {
        'NAS_AI_DATA_PATH': str(project / 'custom data'), 'COMPOSE_PROJECT_NAME': name,
        'NAS_AI_PORT': port, 'NAS_AI_API_TOKEN': key, 'NAS_AI_SEARCH_MODE': mode,
        'NAS_AI_APP_IMAGE': 'nas-ai-space:test', 'NAS_AI_BUILD_LOCAL': 'true',
        'NAS_LIBRARY_PATH': project/'media', 'NAS_UPLOAD_PATH': project/'uploads', 'NAS_RECYCLE_PATH': project/'recycle',
    }
    env = project / '.env'
    env.write_text(''.join(f'{k}="{v}"\n' for k, v in config.items()))
    env.chmod(0o600)
    official = (REPO / 'docker-compose.yml').read_text()
    def image(service):
        return re.search(r'^    image: (' + service + r':[^\s]+)$', official, re.M)[1]
    app_env = {'NAS_AI_API_TOKEN': key, 'NAS_AI_QDRANT_URL': 'http://qdrant:6333',
               'NAS_AI_LOCAL_AI_URL': 'http://ollama:11434/v1', 'NAS_AI_DATA_DIR': '/app/data',
               'NAS_AI_MULTIMODAL_ENABLED': str(mode == 'media').lower(),
               'NAS_AI_AUTOMATIC_BACKUP_ENABLED': '${QA_SCHEDULED:-false}', 'NAS_AI_AUTOMATIC_BACKUP_RETENTION': '1',
               'NAS_AI_WATCH_ENABLED': 'false', 'NAS_AI_AUTO_INDEX_ENABLED': 'false'}
    app = {'image': 'nas-ai-space:test', 'environment': app_env,
           'ports': [f'127.0.0.1:{port}:8000'], 'volumes': ['${NAS_AI_DATA_PATH}:/app/data']}
    if external:
        app['user'] = f'{os.getuid()}:{os.getgid()}'
    services = {'app': app, 'ollama': {'image': image('ollama/ollama')},
                'qdrant': {'image': image('qdrant/qdrant'), 'volumes': ['vectors:/qdrant/storage'],
                           'ports': [f'127.0.0.1:{vector_port}:6333'], 'healthcheck': {
                               'test': ['CMD', 'bash', '-c', 'exec 3<>/dev/tcp/127.0.0.1/6333'], 'interval': '1s',
                               'timeout': '3s', 'retries': 30}}}
    (project/'docker-compose.yml').write_text(json.dumps({'name': name, 'services': services,
        'volumes': {'vectors': {'name': '${NAS_AI_QDRANT_VOLUME:-' + name + '_original}'}}}))
    if mode == 'media':
        worker = {'image': app['image'], 'environment': app_env, 'volumes': app['volumes'],
                  'command': ['python', '-m', 'app.services.multimodal_worker']}
        if external:
            worker['user'] = app['user']
        (project/'compose.media.yml').write_text(json.dumps({'services': {'multimodal-indexer': worker}}))

    def run(*args):
        subprocess.run(['bash', str(control), *args], cwd=project, check=True, timeout=600)
    try:
        run('compose-exec', 'up', '-d')
        for _ in range(90):
            try:
                if request(base, '/api/health').get('ok'):
                    break
            except OSError:
                pass
            time.sleep(1)
        login = {'username':'restoreqa', 'display_name':'QA', 'password':secrets.token_urlsafe(24)}
        user = request(base, '/api/auth/bootstrap', login)['token']
        request(base, '/api/projects', {'name':'交付初稿'}, token=user)
        collections = [('nas_ai_chunks', 1024), ('nas_ai_media_gemma2_q8_v1', 768)] if mode == 'media' else []
        def point(collection, dims, revision):
            vector = [0.0] * dims
            vector[revision] = 1.0
            return {'id':17, 'vector':vector, 'payload':{'revision':revision}}
        for collection, dims in collections:
            url = '/collections/' + collection
            request(vectors, url, {'vectors': {'size':dims, 'distance':'Cosine'}}, method='PUT')
            request(vectors, url + '/points?wait=true', {'points':[point(collection, dims, 0)]}, method='PUT')
        # Previously indexed data must survive even with the model endpoint removed.
        policy = ("from app.config import settings; from app.services.multimodal import MultimodalService; "
                  "service=MultimodalService(settings); ")
        def media_policy(code):
            run('compose-exec','run','--rm','--no-deps','--entrypoint','python','app','-c',policy + code)
        if collections:
            media_policy("service.set_policy({'paused':True,'batch_size':4})")
        if incremental:
            request(base, '/api/operations/backups/format/incremental', method='PUT', token=key)
            baseline = request(base, '/api/operations/backups', {}, token=key)
        first = request(base, '/api/operations/backups', {}, token=key)
        if incremental:
            for initial, latest in [(baseline, first)] + ([(baseline['recovery'], first['recovery'])] if collections else []):
                assert latest['storage'] == 'incremental' and latest['reused_bytes'] > 0
                assert initial['name'] != latest['name']
            catalog = request(base, '/api/operations/backups', token=key)
            assert baseline['name'] not in catalog['database']
            if collections:
                assert baseline['recovery']['name'] not in catalog['recovery']
                assert request(base, '/api/operations/recovery/'+first['recovery']['name']+'/verify', {}, token=key)['verified']
        selected = first['recovery']['name'] if collections else first['name']
        def verify_paths(left, right, relative):
            test = ("from pathlib import Path; import sys,filecmp; p=Path(sys.argv[1]); "
                    "assert filecmp.cmp(Path('/left')/p,Path('/right')/p,shallow=False)")
            if incremental:
                test = """from pathlib import Path
from app.services.backup_store import BackupStore
import filecmp,sys,tempfile
name=Path(sys.argv[1]).name
with tempfile.TemporaryDirectory() as tmp:
    output=Path(tmp)
    for side in ('left', 'right'):
        BackupStore(Path('/')/side).export(name,output/side)
    assert filecmp.cmp(output/'left',output/'right',shallow=False)
"""
            run('compose-exec','run','--rm','--no-deps','-v',str(left)+':/left:ro','-v',str(right)+':/right:ro',
                '--entrypoint','python','app','-c',test,str(relative))
        store = project/'custom data'/'backups'
        if external:
            if os.environ.get('NAS_AI_TEST_WIZARD_CHROME'):
                wizard_location(project, storage, False)
            else:
                run('backup-location', str(storage))
            stores = list(storage.glob('nas-ai-space-backups-*'))
            assert len(stores) == 1
            store = stores[0]
            # The original point must also remain on the original disk, untouched.
            relative = Path('recovery', selected) if collections else Path(selected)
            verify_paths(project/'custom data'/'backups', store, relative)
        request(base, '/api/projects', {'name':'客户修订'}, token=user)
        for collection, dims in collections:
            request(vectors, '/collections/' + collection + '/points?wait=true',
                    {'points':[point(collection, dims, 1)]}, method='PUT')
        if collections:
            media_policy("service.set_policy({'paused':True,'batch_size':7})")
        run('restore', selected, '--yes')
        if collections:
            media_policy("assert service.policy()['batch_size']==4")
        projects = request(base, '/api/projects', token=user)
        assert [p['name'] for p in projects] == ['交付初稿'], projects
        for collection, dims in collections:
            result = request(vectors, '/collections/' + collection + '/points',
                             {'ids':[17], 'with_payload':True, 'with_vector':True})['result'][0]
            wanted = point(collection, dims, 0)
            assert all(result[k] == wanted[k] for k in wanted), collection
        # Read with the image user, including on hosts where app data is owner-only.
        inspection = """import glob,json,sqlite3,sys
from pathlib import Path
root=Path('/old')
assert not list(root.glob('.restore-input-*'))
dbs=list(root.glob('nas-ai-space-*.db'))
if (root/'incremental.sqlite3').exists():
    from app.services.backup_store import BackupStore
    import tempfile
    tmp=tempfile.TemporaryDirectory()
    contents=BackupStore(root)
    assert sys.argv[1] not in {p['name'] for p in contents.list()}
    items=contents.list('database');assert len(items)==1 and not dbs
    dbs=[Path(tmp.name)/'restore.db'];contents.export(items[0]['name'],dbs[0])
assert len(dbs)==1
with sqlite3.connect(dbs[0].as_uri()+'?mode=ro&immutable=1',uri=True) as db:assert {x[0] for x in db.execute('SELECT name FROM projects')}=={'交付初稿','客户修订'}
assert not list(root.glob(sys.argv[1])) and not list((root/'recovery').glob(sys.argv[1]))
print('Safety backup retains both projects; selected backup rotated and staging cleaned.')
"""
        run('compose-exec','run','--rm','--no-deps','-v',str(store)+':/old:ro',
            '--entrypoint','python','app','-c',inspection,selected)
        if external:
            # An actual scheduler cycle writes to the selected disk after its interval expires.
            old = request(base, '/api/operations/backups', token=key)
            if incremental:
                slot = (datetime.now(timezone.utc) + timedelta(minutes=1)).replace(second=0, microsecond=0)
                if slot.timestamp() - time.time() < 10:
                    slot += timedelta(minutes=1)
                schedule = {'mode': 'calendar', 'weekdays': [slot.isoweekday()], 'timezone': 'UTC',
                            'start': slot.strftime('%H:%M'), 'end': slot.strftime('%H:%M'), 'repeat_minutes': 0}
                saved = request(base, '/api/operations/backups/schedule', schedule, method='PUT', token=key)
                assert saved['plan'] == schedule and not saved['installation_enabled']
                assert datetime.fromisoformat(saved['next_at']) == slot
            else:
                with env.open('a') as f:
                    f.write('QA_SCHEDULED=true\n')
                for kind, names in old.items():
                    for name_to_age in names:
                        path = store / ('recovery' if kind == 'recovery' else '') / name_to_age
                        os.utime(path, (1, 1))
                run('compose-exec', 'up', '-d', '--no-deps', 'app')
            for _ in range(125):
                try:
                    new = request(base, '/api/operations/backups', token=key)
                    kinds = ['database', 'recovery'] if collections else ['database']
                    if all(set(new[k]) - set(old[k]) for k in kinds):
                        if not incremental:
                            break
                        last = request(base, '/api/operations/backups/schedule', token=key)['last_run']
                        if all(last.get(k, {}).get('slot') == slot.isoformat() for k in kinds):
                            break
                except OSError:
                    pass
                time.sleep(1)
            else:
                raise AssertionError('Scheduled backup did not create a new point on the chosen disk')
            if incremental:
                last = request(base, '/api/operations/backups/schedule', token=key)['last_run']
                for kind in kinds:
                    assert last[kind]['slot'] == slot.isoformat() and last[kind]['name'] in new[kind]
            for kind in kinds:
                relative_dir = Path('recovery') if kind == 'recovery' else Path()
                filename, = set(new[kind]) - set(old[kind])
                if incremental:
                    import sqlite3
                    with sqlite3.connect(store / 'incremental.sqlite3') as db:
                        assert db.execute('SELECT count(*) FROM points WHERE name=?',(filename,)).fetchone()[0] == 1
                    assert not (store / relative_dir / filename).exists()
                else:
                    assert (store / relative_dir / filename).is_file()
                assert not (project/'custom data'/'backups'/relative_dir/filename).exists()
            # Reopen the app on the default path and locate the safety copy there, too.
            safety = request(base, '/api/operations/backups', token=key)
            safety_name = safety['recovery'][0] if collections else safety['database'][0]
            assert safety_name != selected
            if os.environ.get('NAS_AI_TEST_WIZARD_CHROME'):
                wizard_location(project, storage, True)
            else:
                run('backup-location', '--default')
            after = request(base, '/api/operations/backups', token=key)
            assert safety_name in after['recovery' if collections else 'database'], after
            current_data = project / 'custom data'
            if collections:
                current_data, = (project / '.nas-ai-restores').glob('*/data')
            verify_paths(store, current_data/'backups', Path('recovery',safety_name) if collections else Path(safety_name))
            assert [p['name'] for p in request(base,'/api/projects',token=user)] == ['交付初稿']
        print(json.dumps({'mode':mode,'backup_disk':'changed and returned' if external else 'default','scheduled_on_new_disk':external,'incremental':incremental,'calendar_fired':incremental,'restored_projects':len(projects),'verified_vector_collections':len(collections),
                          'media_policy_restored':bool(collections),'retention':1,'safety_copy':'verified'},ensure_ascii=False),flush=True)
    finally:
        subprocess.run(['bash',str(control),'compose-exec','down','-v','--remove-orphans'],cwd=project,check=False)
        subprocess.run(['docker','volume','rm',name+'_original'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(['docker','run','--rm','--network','none','-v',str(project)+':/qa','--entrypoint','chown',
                        'nas-ai-space:test','-R',f'{os.getuid()}:{os.getgid()}','/qa'],check=True)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='restore-retention-') as root:
        for mode in ('text', 'media'):
            for external in (False, True):
                project = Path(root) / (mode + ('-external' if external else '-default'))
                exercise(project, mode, external)
            exercise(Path(root)/(mode + '-incremental'), mode, True, incremental=True)
