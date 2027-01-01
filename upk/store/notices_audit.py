"""Inventory the actual UPK layers and check the offline notices, with no extraction.

Run after verify_package.py. The output is a component inventory for review,
not automatic approval of license terms or source delivery.
"""
import argparse
from email.parser import BytesHeaderParser
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
from urllib.parse import quote
import zipfile

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store.notices import ARCHES, DEST, payload
from store.speech_layer import is_pyav, MODULE, LOCAL
from verify_package import (CHUNK, IMAGES, LIMIT, CheckedInfo, Reader, drain, members, path_parts,
                            read_footer, read_header, require, small, unpack)

HARDWARE = ('opt/imagenet/', 'opt/openvino-python/', 'opt/rknn/', 'opt/lib/librknnrt.so')
MODEL_EXTENSIONS = ('.gguf', '.onnx', '.rknn', '.safetensors', '.pt', '.tflite')
SOURCE_ARCHIVES = {
    'app/app/static/vendor/cad/libredwg/corresponding-source.tar.gz':
        'deb6d63828243f62d1e208bd637d0f1eeb4c05e3ea80a217b5b90cac7e649541',
    'app/app/static/vendor/cad/occt-corresponding-source.tar.gz':
        '7c767bc52deed78cda5ebbc8135d582b1e06b1911f1c599f5518d7975fdb22d9',
    'app/app/static/vendor/cad/web-ifc-corresponding-source.tar.gz':
        '98be65b730186b24cb0a132f32585b51f726d52377481cfa1006820b85763a82',
    'usr/local/share/nas-ai-space/gopro-gpr/source.tar.gz':
        '802b2b1af16bd4c955f039134ef2cca2a6e3ecd1e5179f0266d640b2e1919192',
    'usr/local/share/nas-ai-space/indd-utils/source.tar.gz':
        '1bcf722a3a28dd7d1a7b0bd592d76a7ba4131f01757503b60ce07c26aaf90093',
}


def _packages(data, ubuntu):
    """Debian's Source header can have a different version from the binary."""
    rows = []
    for section in data.decode().split('\n\n'):
        fields = dict(line.split(': ', 1) for line in section.splitlines() if ': ' in line and line[0] != ' ')
        if not fields.get('Status', '').endswith(' ok installed'):
            continue
        name, version = fields['Package'], fields['Version']
        src = fields.get('Source', name).split()
        revision = src[1].strip('()') if len(src) > 1 else version
        archive = ('https://launchpad.net/ubuntu/+source/' if ubuntu else
                   'https://snapshot.debian.org/package/')
        rows.append(dict(name=name, version=version, source=src[0], source_version=revision,
                         lookup=archive + quote(src[0], safe='') + '/' + quote(revision, safe='')))
    return sorted(rows, key=lambda item: item['name'])


def _sha(stream):
    digest = hashlib.sha256()
    drain(Reader(stream, digest=digest))
    return digest.hexdigest()


class Inventory:
    def __init__(self, arch):
        self.arch = arch
        self.audio_backend = None
        files = dict(payload(arch))
        self.manifest = json.loads(files[DEST + 'manifest.json'])
        self.expected = {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}
        self.expected.update({k: v['sha256'] for k, v in self.manifest['model_files'].items()})
        self.expected['offline.zip'] = self.manifest['llama_cpp']['sha256']
        self.verified = set()
        self.errors = set()
        self.sources = {}
        self.packages = {}
        self.wheels = {}

    def entry(self, role, name, data, size):
        """Check each physical copy, including files hidden by later layers."""
        if is_pyav(name):
            self.errors.add("unexpected bundled PyAV: " + name)
        elif name == MODULE:
            if _sha(data) != hashlib.sha256(LOCAL.read_bytes()).hexdigest():
                self.errors.add("unexpected audio backend")
            self.audio_backend = name
        elif name.startswith(HARDWARE):
            self.errors.add('hardware component: ' + '/'.join(name.split('/')[:2]))
        elif name in self.expected:
            kind = 'models' if name == 'offline.zip' or name.startswith('weights/') else 'app'
            require(kind == role, 'unexpected image for ' + name)
            if name == 'offline.zip':
                require(size <= 256 * CHUNK, 'oversized runtime archive')
                with zipfile.ZipFile(io.BytesIO(data.read())) as archive:
                    runtime, = archive.infolist()
                    expected = self.manifest['llama_cpp']['url'].split('/')[-1]
                    require(runtime.filename == expected and runtime.file_size <= 256 * CHUNK, 'bad runtime archive')
                    with archive.open(runtime) as asset:
                        digest = _sha(asset)
            else:
                digest = _sha(data)
            if self.expected[name] != digest:
                self.errors.add('digest mismatch: ' + name)
            else:
                self.verified.add(name)
        elif name.startswith(('weights/', 'speech/', DEST)) or name.lower().endswith(MODEL_EXTENSIONS):
            self.errors.add('unlisted artifact: ' + name)
        elif name in SOURCE_ARCHIVES:
            require(size > 0 and role == 'app', 'bad corresponding source file')
            self.sources[name] = _sha(data)
            if self.sources[name] != SOURCE_ARCHIVES[name]:
                self.errors.add('source digest mismatch: ' + name)
        elif name == 'var/lib/dpkg/status':
            require(size <= 16 * CHUNK, 'oversized dpkg metadata')
            self.packages[role] = _packages(data.read(), role == 'models')
        elif name.endswith('.dist-info/METADATA'):
            require(size <= 8 * CHUNK, 'oversized wheel metadata')
            card = BytesHeaderParser().parsebytes(data.read())
            self.wheels[role + '/' + name] = dict(name=card['Name'], version=card['Version'],
                                                   license_expression=card.get('License-Expression'))

    def image(self, role, stream):
        blobs, seen = set(), set()
        config = None
        for parts, record, size in members(stream):
            path = '/'.join(parts)
            if path == 'manifest.json':
                require(not blobs, 'duplicate manifest')
                meta, = json.loads(small(record))
                blobs.update(meta['Layers'])
                config = meta['Config']
            elif path == config:
                info = json.loads(small(record))
                require(info['architecture'] == self.arch, 'wrong image architecture')
                if role == 'vectors':
                    require(info['config']['Labels']['org.opencontainers.image.version'] == 'v1.18.2',
                            'unexpected Qdrant version')
                config = None
            elif path in blobs:
                require(path not in seen, 'duplicate layer')
                seen.add(path)
                with tarfile.open(fileobj=record, mode='r|*', tarinfo=CheckedInfo, bufsize=CHUNK) as layer:
                    for index, item in enumerate(layer):
                        require(index < 250000 and 0 <= item.size <= LIMIT, 'layer member limit')
                        name = '/'.join(path_parts(item.name))
                        if item.isfile():
                            with layer.extractfile(item) as data:
                                self.entry(role, name, data, item.size)
                        elif name in self.expected or name in SOURCE_ARCHIVES:
                            self.errors.add('expected regular file: ' + name)
                        elif Path(name).name.startswith('.wh.'):
                            removed = str(Path(name).with_name(Path(name).name[4:] or '.wh.'))
                            if removed in self.expected or removed in SOURCE_ARCHIVES:
                                self.errors.add('removed artifact: ' + removed)
        require(seen and seen == blobs and config is None, 'missing layers or config')

    def result(self, summary=False):
        issues = self.errors | {'missing: ' + x for x in (self.expected.keys() - self.verified)}
        issues |= {'missing: ' + x for x in (SOURCE_ARCHIVES.keys() - self.sources.keys())}
        if self.audio_backend != MODULE:
            issues.add("missing system FFmpeg audio adapter")
        inventory = dict(architecture=self.arch, audio_backend=self.audio_backend, verified_files=len(self.verified),
                         expected_files=len(self.expected), sources=self.sources,
                         system_package_counts={k: len(v) for k, v in self.packages.items()},
                         python_distribution_count=len(self.wheels), errors=sorted(issues),
                         pending_reviews=self.manifest['pending_reviews'])
        if not summary:
            inventory.update(manifest=self.manifest, system_packages=self.packages,
                             python_distributions=self.wheels)
        return inventory


def audit(path, arch, *, summary=False):
    inventory = Inventory(arch)
    if path.is_dir():
        for name in IMAGES:
            with (path / name).open('rb') as f:
                inventory.image(name[:-4], Reader(f))
    else:
        seen = set()
        length = path.stat().st_size
        with path.open('rb') as f:
            raw = Reader(f)
            section = read_header(raw, length)
            with gzip.GzipFile(fileobj=section) as gz:
                for name, image in unpack(Reader(gz)):
                    if name in IMAGES:
                        require(name not in seen, 'duplicate image archive')
                        seen.add(name)
                        inventory.image(name[:-4], Reader(image))
            require(seen == set(IMAGES) and not section.remaining, 'incomplete archive')
            read_footer(raw, length)
    return inventory.result(summary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='UPK file or directory of app.tar, models.tar and vectors.tar')
    parser.add_argument('--arch', choices=ARCHES, required=True)
    parser.add_argument('--summary', action='store_true')
    args = parser.parse_args()
    result = audit(args.input, args.arch, summary=args.summary)
    print(json.dumps(result, indent=2, sort_keys=True))
    sys.exit(1 if result['errors'] else 0)
