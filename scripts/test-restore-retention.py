"""Run both installer restore paths on an isolated Docker project with retention set to one."""
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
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


def exercise(project, mode):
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
               'NAS_AI_AUTOMATIC_BACKUP_ENABLED': 'false', 'NAS_AI_AUTOMATIC_BACKUP_RETENTION': '1',
               'NAS_AI_WATCH_ENABLED': 'false', 'NAS_AI_AUTO_INDEX_ENABLED': 'false'}
    app = {'image': 'nas-ai-space:test', 'environment': app_env,
           'ports': [f'127.0.0.1:{port}:8000'], 'volumes': ['${NAS_AI_DATA_PATH}:/app/data']}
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
        first = request(base, '/api/operations/backups', {}, token=key)
        selected = first['recovery']['name'] if collections else first['name']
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
root=Path('/old/backups')
assert not list(root.glob('.restore-input-*'))
dbs=list(root.glob('nas-ai-space-*.db'));assert len(dbs)==1
with sqlite3.connect(dbs[0].as_uri()+'?mode=ro&immutable=1',uri=True) as db:assert {x[0] for x in db.execute('SELECT name FROM projects')}=={'交付初稿','客户修订'}
assert not list(root.glob(sys.argv[1])) and not list((root/'recovery').glob(sys.argv[1]))
print('Safety backup retains both projects; selected backup rotated and staging cleaned.')
"""
        run('compose-exec','run','--rm','--no-deps','-v',str(project/'custom data')+':/old:ro',
            '--entrypoint','python','app','-c',inspection,selected)
        print(json.dumps({'mode':mode,'restored_projects':len(projects),'verified_vector_collections':len(collections),
                          'media_policy_restored':bool(collections),'retention':1,'safety_copy':'verified'},ensure_ascii=False),flush=True)
    finally:
        subprocess.run(['bash',str(control),'compose-exec','down','-v','--remove-orphans'],cwd=project,check=False)
        subprocess.run(['docker','volume','rm',name+'_original'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(['docker','run','--rm','--network','none','-v',str(project)+':/qa','--entrypoint','chown',
                        'nas-ai-space:test','-R',f'{os.getuid()}:{os.getgid()}','/qa'],check=True)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='restore-retention-') as root:
        for mode in ('text', 'media'):
            exercise(Path(root)/mode, mode)
