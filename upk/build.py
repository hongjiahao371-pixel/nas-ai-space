#!/usr/bin/env python3
"""OCI helpers for overlay.py, with the legacy 1.24.1 base builder."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import zipfile

PKG = Path(__file__).resolve().parent
SRC = PKG.parent
TAG = 'ugos-1.25.0-r9'
PINS = json.loads((PKG / 'pins.json').read_text())
def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def sha(x):
    if isinstance(x, bytes):
        return hashlib.sha256(x).hexdigest()
    with x.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def encoded(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':')).encode()

def add(tar, dest, src):
    info = tarfile.TarInfo(dest)
    if isinstance(src, bytes):
        info.size = len(src)
        tar.addfile(info, io.BytesIO(src))
    else:
        require(not src.is_symlink() and src.is_file(), str(src))
        info.size = src.stat().st_size
        info.mode = 0o755 if src.stat().st_mode & 0o111 else 0o644
        with src.open('rb') as f:
            tar.addfile(info, f)

def create_layer(base, arch, role, output):
    shared = base / 'shared'
    with tarfile.open(output,'w',format=tarfile.PAX_FORMAT) as t:
        if role == 'models':
            for name, digest in PINS['weights'].items():
                src = shared / 'weights' / name
                require(sha(src) == digest, name)
                add(t, 'weights/' + name, src)
            rt = json.loads((SRC/'deploy/embeddinggemma2-manifest.json').read_text())['runtimes'][arch]
            name = rt['url'].split('/')[-1]
            src = base / arch / name
            require(sha(src) == rt['sha256'], name)
            raw = io.BytesIO()
            with zipfile.ZipFile(raw, 'w') as z:
                z.writestr(zipfile.ZipInfo(name), src.read_bytes())
            add(t, 'offline.zip', raw.getvalue())
            add(t, 'opt/start.py', PKG/'gateway/start.py')
        elif role == 'app':
            add(t,'opt/space_start.py',PKG/'entry/space_start.py')
            add(t,'opt/speech_adapter.py',SRC/'docker/speech_adapter.py')
            for name,digest in PINS['whisper'].items():
                src = shared/'whisper'/name
                require(sha(src) == digest, name)
                add(t, 'speech/' + name, src)
            root = base / arch / 'speech'
            for module in ('av', 'faster_whisper', 'ctranslate2', 'waitress', 'flask', 'onnxruntime', 'tokenizers'):
                require((root / module / '__init__.py').is_file(), 'speech module ' + module)
            for path in sorted(root.rglob('*')):
                rel = path.relative_to(root)
                if path.is_dir() or rel.parts[0] == 'bin' or '__pycache__' in rel.parts or path.name in ('direct_url.json','.lock','.gitignore') or path.suffix == '.pyc':
                    continue
                require(not path.name.endswith(('.pyo', '.env', '.pem.key')), str(rel))
                add(t,'opt/speechlibs/' + str(rel),path)
        else:
            raise ValueError(role)

def save(out, arch, role, conf, layers, *, revision=None):
    revision = revision or TAG
    tag = 'nasaispace/'+role+':'+revision
    require(conf['architecture'] == arch and conf['os']=='linux', 'wrong platform')
    require(len(layers)==len(conf['rootfs']['diff_ids']), 'layer count mismatch')
    cfg = encoded(conf)
    digest = sha(cfg)
    blob = 'blobs/sha256/'
    meta = {'mediaType':'application/vnd.oci.image.manifest.v1+json','schemaVersion':2,
            'config':{'mediaType':'application/vnd.oci.image.config.v1+json','digest':'sha256:'+digest,'size':len(cfg)},
            'layers':[x[0] for x in layers]}
    manifest = encoded(meta)
    ref = {'mediaType':meta['mediaType'],'digest':'sha256:'+sha(manifest),'size':len(manifest),
           'platform':{'architecture':arch,'os':'linux'},
           'annotations':{'io.containerd.image.name':'docker.io/'+tag,'org.opencontainers.image.ref.name':revision}}
    index = {'schemaVersion':2,'mediaType':'application/vnd.oci.image.index.v1+json','manifests':[ref]}
    legacy = [{'Config':blob+digest,'RepoTags':[tag],'Layers':[blob+d['digest'][7:] for d,p in layers]}]
    with tarfile.open(out.with_suffix('.tmp'),'w') as dst:
        add(dst, 'oci-layout',encoded({'imageLayoutVersion':'1.0.0'}))
        add(dst, 'index.json',encoded(index))
        add(dst, 'manifest.json',encoded(legacy))
        add(dst,blob+digest,cfg)
        add(dst,blob+sha(manifest),manifest)
        written = set()
        for d,p in layers:
            if d['digest'] not in written:
                add(dst,blob+d['digest'][7:],p)
                written.add(d['digest'])
    os.replace(out.with_suffix('.tmp'),out)
    out.chmod(0o644)
    print(arch, role, 'sha256:'+digest, out.stat().st_size, flush=True)

def extract_vectors(base, arch, temp, out):
    # Copy only content addressed blobs referenced by the approved qdrant image.
    with tarfile.open(base / arch / 'vectors.tar') as tf:
        m, = json.load(tf.extractfile('manifest.json'))
        cfg = tf.extractfile(m['Config']).read()
        require(sha(cfg) == PINS[arch]['vectors'], 'unexpected qdrant build')
        conf = json.loads(cfg)
        layers = []
        for i, (path, expected) in enumerate(zip(m['Layers'],conf['rootfs']['diff_ids'],strict=True)):
            p = temp / ('qdrant-%d' % i)
            with tf.extractfile(path) as f, p.open('wb') as target:
                shutil.copyfileobj(f, target, length=2**20)
            dg = sha(p)
            require('sha256:'+dg == expected, 'expected uncompressed docker save vector layer')
            layers.append(({'digest':expected,'mediaType':'application/vnd.oci.image.layer.v1.tar','size':p.stat().st_size},p))
        save(out,arch,'vectors',conf,layers)

def build(base, arch, role, temp, out):
    if role == 'vectors':
        return extract_vectors(base, arch, temp, out)
    directory = base / ('linux-'+arch+('-media' if role == 'models' else ''))
    def read(d):
        dg = d['digest'][7:]
        require(len(dg)==64 and all(s in 'abcdef0123456789' for s in dg), 'OCI reference')
        path = directory/'blobs/sha256'/dg
        require(sha(path)==dg and path.stat().st_size==d['size'], str(path))
        return path
    rec, = json.loads((directory/'index.json').read_bytes())['manifests']
    require(rec['digest'][7:] == PINS[arch][role], 'unexpected public manifest')
    image = json.loads(read(rec).read_bytes())
    conf = json.loads(read(image['config']).read_bytes())
    layers = [(d,read(d)) for d in image['layers']]
    overlay = temp / (arch+'-'+role+'.tar')
    create_layer(base,arch,role,overlay)
    diff = 'sha256:'+sha(overlay)
    conf['rootfs']['diff_ids'].append(diff)
    conf.setdefault('history',[]).append({'created_by':'NAS AI Space offline UPK '+TAG})
    layers.append(({'digest':diff,'mediaType':'application/vnd.oci.image.layer.v1.tar','size':overlay.stat().st_size},overlay))
    save(out,arch,role,conf,layers)

if __name__ == '__main__':
    # This historical builder supplies only the locked base, never a release layer.
    TAG = 'ugos-1.24.1'
    parser = argparse.ArgumentParser()
    parser.add_argument('inputs',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('arch', choices=['amd64','arm64'])
    parser.add_argument('roles', nargs='*', default=['vectors','app','models'])
    args=parser.parse_args()
    dest=args.output / ('rootfs_'+args.arch) / 'images'
    dest.mkdir(parents=True,exist_ok=True)
    for role in args.roles:
        require(role in ('vectors','app','models'), role)
        with tempfile.TemporaryDirectory(dir=args.output.parent) as td:
            build(args.inputs, args.arch, role, Path(td),dest / (role+'.tar'))
