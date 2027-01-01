"""Fetch or verify selected complete source-package file sets, without unpacking them."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit, unquote
from urllib.request import HTTPRedirectHandler, build_opener

if __package__:
    from .collect import inventory, require
else:
    from collect import inventory, require


LOCK = Path(__file__).with_name('sources.lock.jsonl')
HOSTS = {'deb.debian.org', 'snapshot.debian.org', 'archive.ubuntu.com',
         'snapshot.ubuntu.com', 'files.pythonhosted.org'}
CHUNK = 1024 * 1024


def validate_url(url):
    loc = urlsplit(url)
    require(loc.scheme == 'https' and loc.netloc in HOSTS and not loc.query and not loc.fragment and
            re.fullmatch(r'/[A-Za-z0-9/+._~-]+', unquote(loc.path)) and '..' not in unquote(loc.path).split('/'), 'unknown source URL')


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def load(lock, reports=None):
    with lock.open() as f:
        archives = json.loads(next(f))['archives']
        entries = {}
        for line in f:
            row = json.loads(line)
            role, name, version = (row[k] for k in ('role', 'name', 'version'))
            require(role in ('app', 'models', 'vectors', 'python') and
                    re.fullmatch('[a-z0-9][a-z0-9.+-]*', name) and re.fullmatch('[a-zA-Z0-9:~+.-]+', version),
                    'unsafe key')
            key = role + '/' + name + '=' + version
            require(key not in entries, 'duplicate component')
            if role != 'python':
                require(row['index'] in archives, 'missing signed index evidence')
            if 'files' not in row:
                require(role == 'python' and row.get('reference'), 'missing source archive')
            else:
                require(row['files'], 'empty file list')
                for file, (size, digest) in row['files'].items():
                    require(re.fullmatch('[A-Za-z0-9][-a-zA-Z0-9+~_.]*', file) and
                            type(size) is int and size > 0 and re.fullmatch('[a-f0-9]{64}', digest), 'invalid file')
                    validate_url(row['base'] + file)
                    if 'archive' in row:
                        validate_url(row['archive'] + file)
            entries[key] = row
    if reports:
        expected = inventory(reports)
        actual = {(r['role'], r['name'], r['version']): r['used_by'] for r in entries.values()}
        require(actual == {k: v['used_by'] for k, v in expected.items()}, 'candidate differs from source lock')
    return entries


def digest(stream, size, output=None):
    sha = hashlib.sha256()
    remaining = size
    while remaining > 0:
        data = stream.read(min(remaining, CHUNK))
        require(data, 'incomplete download')
        sha.update(data)
        if output:
            output.write(data)
        remaining -= len(data)
    require(not stream.read(1), 'oversized download')
    return sha.hexdigest()


def verify(path, size, checksum):
    require(not path.is_symlink() and path.is_file() and path.stat().st_size == size, 'missing or wrong size')
    with path.open('rb') as stream:
        require(digest(stream, size) == checksum, 'SHA-256 mismatch')


def retrieve(url, dest, size, checksum):
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as out:
            temp = Path(out.name)
            with build_opener(Redirect()).open(url, timeout=95) as stream:
                require(stream.status == 200 and digest(stream, size, out) == checksum, 'incorrect source hash')
        temp.replace(dest)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def check_dsc(path, row):
    # Also require the source control file's list to agree with the signed index.
    text = path.read_text()
    require(f"\nSource: {row['name']}\n" in '\n' + text and f"\nVersion: {row['version']}\n" in text,
            'incorrect .dsc source/version')
    records = re.findall(r'^ ([0-9a-f]{64}) +(\d+) +([^\s/]+)$', text, re.M)
    require({f: [int(s), sha] for sha, s, f in records} ==
            {k: v for k, v in row['files'].items() if k != path.name}, 'incomplete .dsc file set')


def select(entries, names):
    selected = {}
    for name in names:
        matched = {k: v for k, v in entries.items() if k == name or k.split('=')[0] == name}
        require(matched, 'unknown source selector: ' + name)
        selected.update(matched)
    return selected


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', type=Path)
    p.add_argument('components', nargs='*', help='e.g. app/ffmpeg app/poppler or python/python-docx')
    p.add_argument('--archives', action='store_true', help='select packages with an indexed source bundle')
    p.add_argument('--workers', type=int, choices=range(1, 9), default=3)
    p.add_argument('--all', action='store_true', help='include every component including references without files')
    p.add_argument('--reports', type=Path, help='verify amd64 and arm64 audit inputs against the lock')
    p.add_argument('--lock', type=Path, default=LOCK)
    p.add_argument('--max-mib', type=int, default=256, help='hard preflight limit on new files')
    p.add_argument('--verify-only', action='store_true', help='offline, verify all selected source files')
    p.add_argument('--plan', action='store_true', help='print counts and sizes without fetching')
    args = p.parse_args()
    require(sum([bool(args.components), args.all, args.archives]) == 1, 'choose names, --archives or --all')
    rows = load(args.lock, args.reports)
    if args.archives:
        rows = {k: v for k, v in rows.items() if 'files' in v}
    elif not args.all:
        rows = select(rows, args.components)
    root = args.directory.resolve()
    def folder(k):
        path = root / k.replace(':', '_')
        require(path.resolve() == path, 'refuse symlink in source directory')
        return path
    n = sum(size for key, row in rows.items() for file, (size, _) in row.get('files', {}).items()
            if not (folder(key)/file).exists())
    references = [key for key, row in rows.items() if 'files' not in row]
    print(json.dumps(dict(components=len(rows), references_only=references, missing_bytes=n)), flush=True)
    if args.plan:
        return 0
    require(args.verify_only or n <= args.max_mib * CHUNK, 'selection exceeds --max-mib')
    def run(key):
        row = rows[key]
        try:
            require('files' in row, 'Git reference only, manual source delivery review required')
            count = 0
            for file, (size, checksum) in row['files'].items():
                path = folder(key) / file
                if not path.exists() and not args.verify_only:
                    try:
                        retrieve(row['base'] + file, path, size, checksum)
                    except HTTPError as exc:
                        if exc.code not in (404, 410) or 'archive' not in row:
                            raise
                        retrieve(row['archive'] + file, path, size, checksum)
                verify(path, size, checksum)
                count += size
                if file.endswith('.dsc'):
                    check_dsc(path, row)
            print('OK', key, len(row['files']), count, flush=True)
            return True
        except (OSError, ValueError) as e:
            print('INCOMPLETE', key, str(e), file=sys.stderr, flush=True)
            return False
    with ThreadPoolExecutor(max_workers=args.workers) as workers:
        results = list(workers.map(run, rows))
    return int(not all(results))


if __name__ == '__main__':
    sys.exit(main())
