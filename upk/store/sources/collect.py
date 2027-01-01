"""Rebuild the distribution source lock from notices_audit.py reports.

Only public index metadata is fetched. Keys come from local distribution
keyrings, not from an unauthenticated keyserver lookup by short key ID.
"""
import argparse
from collections import defaultdict
import hashlib
import json
import lzma
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.parse import unquote
from urllib.request import urlopen


# Historical pockets reproduce the binary versions captured by this build.
# These are evidence archives, never a source of system security updates.
SUITES = {
    'app': ('bookworm.20261220', 'bookworm-security.20261220'),
    'vectors': ('trixie.20261220', 'trixie.20260615'),
    'models': ('noble.20261220', 'noble-updates.20261220', 'noble-security.20261216',
               'noble-updates.20261216'),
}
# PyPI publishes wheels only for these versions. Git trees are references,
# not substitutes for their wheels' exact source, submodules and build steps.
TREES = {
    ('faster-whisper', '1.2.1'): ('SYSTRAN/faster-whisper', '65882eee9f5cdbeeb2d877f1131d48cf241b327d'),
    ('ctranslate2', '4.8.1'): ('OpenNMT/CTranslate2', '0d8bcd362ac75ef860ef161d6f0efad0ae439ff0'),
    ('onnxruntime', '1.27.0'): ('microsoft/onnxruntime', '8f0278c77bf44b0cc83c098c6c722b92a36ac4b5'),
    ('psd-tools', '1.17.4'): ('psd-tools/psd-tools', 'ee32bce3bc2ff1f190a815ed55b518adb791de89'),
}
OCR = {
    'leptonlib': '1.82.0-3', 'tesseract-lang': '1:4.1.0-2', 'tesseract': '5.3.0-2',
    'libarchive': '3.6.2-1+deb12u5',
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def normalized(name):
    return re.sub('[-_.]+', '-', name).lower()


def inventory(reports):
    used = defaultdict(lambda: defaultdict(set))
    for arch in ('amd64', 'arm64'):
        paths = [p for p in (reports / f'{arch}-notices.json', reports / f'notices-{arch}.json') if p.is_file()]
        require(len(paths) == 1, 'expect one complete notices report per architecture: ' + arch)
        report = json.loads(paths[0].read_bytes())
        require(report['architecture'] == arch and not report['errors'], 'check candidate notices first')
        for role in SUITES:
            for pkg in report['system_packages'][role]:
                used[role, pkg['source'], pkg['source_version']][arch].add(pkg['name']+'='+pkg['version'])
        for name, entry in report['manifest']['overlay_packages'].items():
            source, file = unquote(entry['url']).rsplit('/', 2)[-2:]
            version = file.split('_')[1]
            require(re.sub(r'\+b\d+$', '', version) == OCR[source].split(':')[-1], 'unknown OCR override')
            used['app', source, OCR[source]][arch].add('overlay/'+name+'='+version)
        for path, pkg in report['python_distributions'].items():
            group = 'speech' if '/speechlibs/' in path else 'app'
            used['python', normalized(pkg['name']), pkg['version']][arch].add(group)
    records = {}
    for key, arches in sorted(used.items()):
        role, name, version = key
        require(re.fullmatch('[a-z0-9][a-z0-9.+-]*', name) and
                re.fullmatch('[A-Za-z0-9:~+.-]+', version), 'invalid component name')
        refs = {a: sorted(values) for a, values in sorted(arches.items())}
        if refs.get('amd64') == refs.get('arm64'):
            refs = {'both': refs['amd64']}
        records[key] = dict(role=role, name=name, version=version, used_by=refs)
    return records


def metadata(path, url, limit, offline):
    if path.is_file():
        require(path.stat().st_size <= limit, 'large index')
        return path.read_bytes()
    require(not offline, 'missing cached index ' + path.name)
    with urlopen(url, timeout=75) as response:
        data = response.read(limit + 1)
    require(len(data) <= limit, 'unexpected length for ' + url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def origin(label):
    suite, _, day = label.partition('.')
    ubuntu = suite.startswith('noble')
    if ubuntu:
        live, archive = 'https://archive.ubuntu.com/ubuntu/', 'https://snapshot.ubuntu.com/ubuntu/'
    else:
        repo = 'debian-security/' if suite.endswith('-security') else 'debian/'
        live, archive = 'https://deb.debian.org/' + repo, 'https://snapshot.debian.org/archive/' + repo
    base = archive + day + 'T000000Z/' if day else live
    return suite, ubuntu, base, live


def index(options, label):
    suite, ubuntu, base, _ = origin(label)
    prefix = base + 'dists/' + suite + '/'
    path = options.cache / (label + '.InRelease')
    release = metadata(path, prefix + 'InRelease', 512000, options.offline)
    keyring = options.ubuntu if ubuntu else options.debian
    with tempfile.TemporaryDirectory() as d:
        verified = subprocess.run(['gpgv', '--homedir', d, '--keyring', str(keyring.resolve()),
                                   '--status-fd', '1', '-'], input=release, capture_output=True, check=True)
    signers = [line.split()[-1] for line in verified.stdout.decode().splitlines()
               if line.startswith('[GNUPG:] VALIDSIG ')]
    require(signers, 'no valid archive signature')
    text = release.decode()
    identity = 'Suite' if ubuntu else 'Codename'
    require(f'\n{identity}: {suite}\n' in text, 'wrong release')
    file = 'main/source/Sources.xz'
    digest, length = re.findall(r'^ ([a-f0-9]{64}) +(\d+) +main/source/Sources\.xz$', text, re.M)[0]
    require(0 < int(length) < 24000000, 'unexpected archive size')
    blob = options.cache / (label + '.Sources.xz')
    data = metadata(blob, prefix + file, int(length), options.offline)
    require(sha(data) == digest and len(data) == int(length), 'source index digest mismatch')
    evidence = dict(release=prefix+'InRelease', signers=sorted(signers), release_sha256=sha(release),
                    date=re.search('^Date: (.+)$', text, re.M)[1], index_sha256=digest)
    return evidence, lzma.decompress(data).decode(errors='replace')


def fill_distro(options, entries):
    receipts = {}
    for role, suites in SUITES.items():
        missing = {key for key in entries if key[0] == role}
        for label in suites:
            if not missing:
                break
            evidence, text = index(options, label)
            _, _, base, live = origin(label)
            before = len(missing)
            for block in text.split('\n\n'):
                if not block:
                    continue
                name = block.split('\n', 1)[0].removeprefix('Package: ')
                version = re.search('^Version: (.+)$', block, re.M)[1]
                key = role, name, version
                if key not in missing:
                    continue
                folder = re.search('^Directory: (pool/[A-Za-z0-9/_.+-]+)$', block, re.M)[1]
                files = re.findall(r'^ ([a-f0-9]{64}) +(\d+) +([^\s/]+)$', block, re.M)
                require(len(files) >= 2 and sum(n.endswith('.dsc') for _, _, n in files) == 1, 'source files missing')
                entries[key].update(index=label, base=live + folder + '/', archive=base + folder + '/',
                                    files={n: [int(size), h] for h, size, n in files})
                missing.remove(key)
            if len(missing) != before:
                receipts[label] = evidence
        require(not missing, 'missing exact source versions: ' + str(sorted(missing)))
    return receipts


def fill_python(options, entries):
    for (role, name, revision), entry in entries.items():
        if role != 'python':
            continue
        url = f'https://pypi.org/pypi/{name}/{revision}/json'
        path = options.cache / 'pypi' / f'{name}-{revision}.json'
        if not path.exists() and not options.offline:
            time.sleep(.2)
        info = json.loads(metadata(path, url, 3000000, options.offline))
        require(normalized(info['info']['name']) == name and info['info']['version'] == revision, 'PyPI mismatch')
        dist = [x for x in info['urls'] if x['packagetype'] == 'sdist' and not x['yanked']]
        if not dist and (name, revision) in TREES:
            repo, commit = TREES[name, revision]
            entry.update(index=url, reference=f'https://github.com/{repo}/tree/{commit}')
            continue
        item, = dist
        base, file = item['url'].rsplit('/', 1)
        require(file == item['filename'] and base.startswith('https://files.pythonhosted.org/'), 'invalid sdist')
        entry.update(index=url, base=base+'/', files={file: [item['size'], item['digests']['sha256']]})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('reports', type=Path)
    p.add_argument('cache', type=Path)
    p.add_argument('--debian', type=Path, default=Path('/usr/share/keyrings/debian-archive-keyring.gpg'))
    p.add_argument('--ubuntu', type=Path, default=Path('/usr/share/keyrings/ubuntu-archive-keyring.gpg'))
    p.add_argument('--offline', action='store_true', help='use already downloaded public indices')
    options = p.parse_args()
    items = inventory(options.reports)
    archives = fill_distro(options, items)
    fill_python(options, items)
    print(json.dumps({'archives': archives}, sort_keys=True))
    for entry in items.values():
        print(json.dumps(entry, sort_keys=True, separators=(',', ':')))


if __name__ == '__main__':
    main()
