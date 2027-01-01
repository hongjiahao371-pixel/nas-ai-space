"""Download pinned upstream source snapshots for PyPI releases without sdists.

No checkout, submodule update, LFS operation, build or source extraction is performed.
PAX comments bind archives to the observed release tags. This does not attest
the builds used to make the distributed binary wheels.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
from urllib.request import urlopen

if __package__:
    from .collect import TREES, require
else:
    from collect import TREES, require


LOCK = Path(__file__).with_name('trees.lock.json')
CHUNK = 1024 * 1024


def check_tag(repo, version, revision):
    tag = 'refs/tags/v' + version
    result = subprocess.run(['git', '-c', 'credential.helper=', 'ls-remote', 'https://github.com/'+repo+'.git',
                             tag, tag+'^{}'], capture_output=True, text=True, timeout=45, check=True)
    refs = {ref: sha for sha, ref in map(str.split, result.stdout.splitlines())}
    require(refs.get(tag+'^{}', refs.get(tag)) == revision, 'upstream tag differs for ' + repo)


def inspect(path, revision, expected=None):
    digest = hashlib.sha256()
    with path.open('rb') as src:
        for data in iter(lambda: src.read(CHUNK), b''):
            digest.update(data)
    if expected is not None:
        require(path.stat().st_size == expected['size'] and digest.hexdigest() == expected['sha256'],
                'snapshot digest mismatch')
    modules = []
    lfs_count = 0
    files = 0
    licenses = []
    with tarfile.open(path, 'r|gz', bufsize=CHUNK) as archive:
        require(archive.pax_headers.get('comment') == revision, 'unexpected archive revision')
        for entry in archive:
            parts = entry.name.split('/')
            require(parts[0].endswith('-'+revision) and '..' not in parts, 'unexpected archive path')
            if not entry.isfile():
                continue
            files += 1
            if len(parts) == 2 and parts[1].lower().startswith(('license', 'copying')):
                licenses.append(parts[1])
            if len(parts) == 2 and parts[1] == '.gitmodules':
                require(entry.size < CHUNK, 'unexpected submodule metadata')
                description = archive.extractfile(entry).read().decode()
                modules.extend(re.findall(r'^\s*path\s*=\s*([^\n]+)', description, re.M))
            elif entry.size < 512 and archive.extractfile(entry).read(42).startswith(b'version https://git-lfs.github.com/spec/'):
                lfs_count += 1
    require(files > 0 and licenses, 'expected project files and license')
    return dict(sha256=digest.hexdigest(), size=path.stat().st_size, files=files,
                licenses=sorted(licenses), gitmodules=sorted(modules), lfs_pointers=lfs_count)


def get(directory, name, version, repo, revision, limit, expected=None, offline=False):
    filename = name + '-' + (version + '-' if version else '') + revision + '.tar.gz'
    dest = directory / filename
    url = 'https://codeload.github.com/' + repo + '/tar.gz/' + revision
    def verify(path):
        require(not path.is_symlink() and path.is_file(), 'require a regular file')
        record = dict(filename=filename, url=url, tag='v'+version if version else None, commit=revision, **inspect(path, revision, expected))
        require(expected is None or record == expected, 'source snapshot changed for ' + name)
        return record
    if dest.exists():
        return verify(dest)
    require(not offline, 'missing source snapshot: ' + filename)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        target = Path(tmp) / 'archive'
        with urlopen(url, timeout=150) as response, target.open('xb') as out:
            require(response.geturl() == url and response.status == 200, 'unexpected source response')
            while data := response.read(CHUNK):
                require(out.tell() + len(data) <= limit, 'source archive budget exceeded')
                out.write(data)
        record = verify(target)
        target.replace(dest)
        return record


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', type=Path)
    p.add_argument('--max-mib', type=int, default=1024)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--verify-only', action='store_true')
    mode.add_argument('--review', action='store_true', help='check live tags and print a candidate lock for review')
    args = p.parse_args()
    known = {} if args.review else json.loads(LOCK.read_bytes())
    if not args.review:
        require(set(known) == {k[0] for k in TREES}, 'snapshot lock differs from release list')
    results = {}
    remaining = args.max_mib * CHUNK
    for (name, version), (repo, revision) in sorted(TREES.items()):
        if args.review:
            check_tag(repo, version, revision)
        else:
            require(name in known, 'missing snapshot lock')
        record = get(args.directory, name, version, repo, revision, remaining, known.get(name), args.verify_only)
        remaining -= record['size']
        results[name] = record
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
