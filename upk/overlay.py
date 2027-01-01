"""Build a versioned offline UPK layer from verified 1.24.1 images. No Docker daemon."""
import argparse
import json
from pathlib import Path
import shutil
import shlex
import subprocess
import tarfile
import tempfile
import zipfile

from build import PKG, SRC, TAG, add, require, sha, save

LOCK = PKG / 'locks'
INTEL = 'c0c3f76d93fa3fd6580652a45618618a220fced18babf65774ed169de0432ad5'
OPENVINO = '8d0390f4ab9b8f27814cf0feeddb0bba449ae8cd99933c2c2fae3011d33973b3'
RKNN = '381dae3b7038a98b10f6ec9dcdbb094a49247341856fb294e692ef518218fcfb'
LABELS = '1e3ce2539ea02a81eac8ddc06bb7bfbbc7dfbd1e4e092672284410e8fd73ae57'


STORE_TAG = 'ugos-1.25.0-r10'
OCR_PACKAGES = {'tesseract-ocr-chi-sim', 'tesseract-ocr-eng', 'tesseract-ocr-osd',
                'tesseract-ocr', 'libtesseract5', 'liblept5', 'libarchive13'}


def stage(root, arch, directory, *, store=False):
    """Only extract locked binary packages. Ignore maintainer scripts."""
    for line in (LOCK / (arch+'.lock')).read_text().splitlines():
        url, name, size, checksum = shlex.split(line)
        if store and name.split('_', 1)[0] not in OCR_PACKAGES:
            continue
        file = root / 'deps' / arch / name
        require(file.is_file() and not file.is_symlink() and file.stat().st_size == int(size)
                and 'SHA256:'+sha(file) == checksum, name)
        subprocess.run(['dpkg-deb', '-x', file, directory], check=True)
    if not store:
        assets = root / 'assets'
        labels = assets/'npu/labels.txt'
        require(sha(labels)==LABELS, 'ImageNet labels')
        target = directory / ('opt/imagenet' if arch == 'amd64' else 'opt/rknn')
        target.mkdir(parents=True)
        shutil.copyfile(labels, target / 'labels.txt')
        if arch == 'amd64':
            model = assets/'intel/mobilenet.onnx'
            wheel, = (assets/'intel').glob('openvino-*.whl')
            require(sha(model)==INTEL and sha(wheel)==OPENVINO, 'Intel assets')
            shutil.copyfile(model, target / model.name)
            with zipfile.ZipFile(wheel) as z:
                z.extractall(directory/'opt/openvino-python')
        else:
            model = assets/'npu/mobilenet_v1.rknn'
            require(sha(model)==RKNN, 'MobileNet RK3588')
            shutil.copyfile(model, target / model.name)
    for name in ['usr/bin/tesseract', 'usr/share/tesseract-ocr/5/tessdata/eng.traineddata',
                 'usr/share/tesseract-ocr/5/tessdata/chi_sim.traineddata']:
        require((directory/name).is_file(), name)


def layer(root, arch, role, temp, *, store=False):
    target = temp/'update.tar'
    with tarfile.open(target, 'w') as t:
        if role == 'app':
            tree = temp/'tree'
            tree.mkdir()
            stage(root, arch, tree, store=store)
            for f in sorted(tree.rglob('*')):
                if f.is_symlink():
                    require(not Path(f.readlink()).is_absolute() and f.resolve().is_relative_to(tree.resolve()), str(f))
                    info = tarfile.TarInfo(str(f.relative_to(tree)))
                    info.type, info.linkname, info.mode = tarfile.SYMTYPE, str(f.readlink()), 0o777
                    t.addfile(info)
                elif f.is_file():
                    add(t, str(f.relative_to(tree)), f)
            for name in sorted(str(x.relative_to(SRC/'app')) for directory in ('app','app/services')
                               for x in (SRC/directory).glob('*.py')):
                add(t,'app/app/'+name, SRC/'app'/name)
            # The locked base already contains static/vendor. Refresh the UI
            # alongside the API so a new UPK cannot silently serve the old shell.
            static = SRC / 'app/static'
            require((static / 'index.html').is_file(), 'missing UI source')
            for path in sorted(static.iterdir()):
                if path.suffix in {'.css', '.html', '.js', '.py'} and not path.name.startswith('.'):
                    add(t, 'app/app/static/' + path.name, path)
            add(t,'opt/space_start.py',PKG/'entry/space_start.py')
            if store:
                from store.notices import payload
                for path, data in payload(arch, hardware=False):
                    add(t, path, data)
                add(t,'opt/store_boot.py',PKG/'store/store_boot.py')
                info = json.loads((PKG/'store/legal/operator.json').read_text())
                if info.get("confirmed_for_publication") is True:
                    add(t, 'opt/legal/producer.txt', info["operator_name"].encode())
                for file in ('privacy.html','terms.html','collected.html','shared.html','sdks.html'):
                    add(t,'opt/legal/'+file, PKG/'store/legal'/file)
                for file in ('choice.html', 'choice.js', 'store.css', 'preferences.js'):
                    add(t,'opt/legal/'+file, PKG/'store'/file)
                # Refresh all packaged extension files, but never copy developer profiles or build output.
                for file in sorted((SRC/'integrations/browser-clipper').iterdir()):
                    if file.suffix in {'.js','.css','.html','.png'} or file.name == 'manifest.json':
                        add(t,'app/integrations/browser-clipper/'+file.name,file)
            else:
                add(t,'opt/space_ops.py',PKG/'entry/space_ops.py')
                add(t,'opt/agent.py',PKG/'host/agent.py')
        elif role == 'models':
            add(t,'opt/arm_model_gateway.py', SRC/'docker/arm_model_gateway.py')
            add(t,'opt/start.py', PKG/'gateway/start.py')
    return target


def render(out, arch, *, store=False):
    if store:
        common = out/'rootfs_common'
        common.mkdir(parents=True,exist_ok=True)
        package = PKG/'store'
        project = (package/'project.yaml').read_text().replace('[amd64, arm64]', '['+arch+']')
        compose = (package/'docker-compose.yaml').read_text()
        require(compose.count(':'+STORE_TAG) == 5, 'store image tag mismatch')
        if arch == 'amd64':
            compose = compose.replace('mem_limit: 3300m','mem_limit: 4608m')
        else:
            compose = compose.replace('      - NAS_AI_STORE_BUILD=1',
                                      '      - NAS_AI_STORE_BUILD=1\n      - NAS_AI_ARM_PROFILE=ugos-rk3588')
        (out/'project.yaml').write_text(project)
        (common/'docker-compose.yaml').write_text(compose)
        shutil.copyfile(package/'listing/icon.png', common/'icon.png')
        return
    shutil.copytree(PKG/'ugos',out,dirs_exist_ok=True)
    project=out/'project.yaml'
    project.write_text(project.read_text().replace('[amd64, arm64]', '['+arch+']'))
    compose=out/'rootfs_common/docker-compose.yaml'
    s=compose.read_text()
    if arch == 'amd64':
        env='NAS_AI_INTEL_CLASSIFIER=auto'
        s=s.replace('mem_limit: 3300m','mem_limit: 4608m')
        devices=('dri/renderD128',)
    else:
        env='NAS_AI_RKNN=auto\n      - NAS_AI_ARM_PROFILE=ugos-rk3588'
        s=s.replace('      - ./data:/app/data', '      - /usr/lib/librknnrt.so:/opt/lib/librknnrt.so:ro\n      - ./data:/app/data',1)
        devices=('dri/renderD129','dri/card1','dma_heap/system')
    s=s.replace('      - OMP_THREAD_LIMIT=1','      - OMP_THREAD_LIMIT=1\n      - '+env,1)
    nodes = ''.join(f'      - /dev/{node}:/dev/{node}:rw\n' for node in devices)
    s=s.replace('    ports:', '    devices:\n'+nodes+'    ports:',1)
    compose.write_text(s)


def update(root, arch, role, temp, dest, *, store=False):
    revision = STORE_TAG if store else TAG
    base = root/'base'/arch/'images'/(role+'.tar')
    hashes = {n:h for h,n in map(str.split, (LOCK/(arch+'.images.sha256')).read_text().splitlines())}
    require(sha(base)==hashes[base.name], 'base checksum '+str(base))
    with tarfile.open(base) as archive:
        def read(name):
            return json.load(archive.extractfile(name))
        ref, = read('index.json')['manifests']
        meta = read('blobs/sha256/'+ref['digest'][7:])
        conf = read('blobs/sha256/'+meta['config']['digest'][7:])
        layers = []
        for i,desc in enumerate(meta['layers']):
            f = temp / ('layer-%d'%i)
            with archive.extractfile('blobs/sha256/'+desc['digest'][7:]) as stream, f.open('wb') as dst:
                shutil.copyfileobj(stream,dst,length=2**20)
            require(f.stat().st_size==desc['size'], 'layer size mismatch')
            if store and role == "app" and i == len(meta["layers"]) - 1:
                from store.speech_layer import filter_layer
                f = filter_layer(f)
                digest = "sha256:" + sha(f)
                desc = dict(desc, digest=digest, size=f.stat().st_size)
                conf["rootfs"]["diff_ids"][i] = digest
            layers.append((desc,f))
    if role != 'vectors':
        overlay=layer(root,arch,role,temp,store=store)
        digest='sha256:'+sha(overlay)
        conf['rootfs']['diff_ids'].append(digest)
        conf['history'].append({'created_by':'NAS AI Space offline UPK '+revision})
        conf.setdefault('config',{}).setdefault('Labels',{})['org.opencontainers.image.version']=revision.removeprefix('ugos-').split('-r')[0]
        conf['config']['Labels'].pop('org.opencontainers.image.revision',None)
        layers.append(({'digest':digest,'mediaType':'application/vnd.oci.image.layer.v1.tar','size':overlay.stat().st_size}, overlay))
    save(dest/base.name,arch,role,conf,layers,revision=revision)


if __name__ == '__main__':
    p=argparse.ArgumentParser()
    p.add_argument('root',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('arch',choices=['amd64','arm64'])
    p.add_argument('roles',nargs='*',default=['vectors','models','app'])
    p.add_argument('--store',action='store_true')
    args=p.parse_args()
    render(args.out,args.arch,store=args.store)
    dest=args.out/('rootfs_'+args.arch)/'images'
    dest.mkdir(parents=True,exist_ok=True)
    for role in args.roles:
        require(role in ('app','models','vectors'),role)
        with tempfile.TemporaryDirectory(dir=args.root) as temp:
            update(args.root,args.arch,role,Path(temp),dest,store=args.store)
