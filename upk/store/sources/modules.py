"""Fetch and check the four upstream snapshots' nested Git dependencies.

Use --review to regenerate the lock from Git objects. The normal and offline
modes require the reviewed pins, including the parent path of every gitlink.
"""
import argparse
import configparser
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

if __package__:
    from . import trees
    from .collect import require, TREES
else:
    import trees
    from collect import require, TREES


LOCK = Path(__file__).with_name('modules.lock.json')


def declarations(path, expected):
    with tarfile.open(path, 'r|gz', bufsize=trees.CHUNK) as archive:
        for entry in archive:
            if entry.name.split('/')[1:] == ['.gitmodules']:
                require(entry.isfile() and entry.size < trees.CHUNK, 'invalid .gitmodules')
                cfg = configparser.ConfigParser(interpolation=None)
                cfg.read_string(archive.extractfile(entry).read().decode())
                break
        else:
            raise ValueError('missing .gitmodules')
    repos = {}
    for section in cfg.sections():
        name, url = cfg[section]['path'], cfg[section]['url']
        require(re.fullmatch(r'https://github.com/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', url), 'unexpected submodule URL')
        require(name not in repos and '..' not in name.split('/'), 'invalid module path')
        repos[name] = url.removeprefix('https://github.com/').removesuffix('.git')
    require(sorted(repos) == expected, 'unexpected submodules')
    return repos


def gitlinks(repo, commit):
    # The archive contains empty directories at gitlinks. Fetch only Git
    # metadata to read the pinned revisions without executing a checkout.
    with tempfile.TemporaryDirectory() as tmp:
        def git(*args):
            return subprocess.check_output(
                ['git', '-C', tmp, '-c', 'credential.helper=', '-c', 'core.hooksPath=/dev/null', *args],
                env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'}, timeout=90, text=True)
        git('init', '--bare', '-q')
        git('fetch', '-q', '--no-recurse-submodules', '--no-tags', '--depth=1', '--filter=blob:none',
            'https://github.com/' + repo + '.git', commit)
        require(git('rev-parse', 'FETCH_HEAD').strip() == commit, 'incorrect parent commit')
        return {line.split('\t')[1]: line.split()[2] for line in git('ls-tree', '-r', commit).splitlines()
                if line.startswith('160000 commit ')}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', type=Path, help='trees directory containing the four checked snapshots')
    p.add_argument('--max-mib', type=int, default=256)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--verify-only', action='store_true')
    mode.add_argument('--review', action='store_true')
    args = p.parse_args()
    directory = args.directory.resolve()
    dest = directory / 'submodules'
    require(dest.resolve() == dest, 'refuse symlink')
    known = {} if args.review else json.loads(LOCK.read_bytes())
    parents = json.loads(trees.LOCK.read_bytes())
    remaining = args.max_mib * trees.CHUNK
    modules = {}

    def walk(key, repo, record, folder):
        nonlocal remaining
        if not record['gitmodules']:
            return
        repos = declarations(folder / record['filename'], record['gitmodules'])
        if args.review:
            pins = gitlinks(repo, record['commit'])
            require(pins.keys() == repos.keys(), 'gitlinks differ from .gitmodules')
        for path, child_repo in sorted(repos.items()):
            child = key + '/' + path
            require(child not in modules and len(modules) < 64, 'duplicate or excessive submodules')
            commit = pins[path] if args.review else known[child]['commit']
            require(re.fullmatch('[a-f0-9]{40}', commit), 'invalid commit')
            item = trees.get(dest, child_repo.replace('/', '-'), None, child_repo, commit,
                             remaining, known.get(child), args.verify_only)
            remaining -= item['size']
            modules[child] = item
            walk(child, child_repo, item, dest)

    for (name, version), (repo, commit) in TREES.items():
        record = trees.get(directory, name, version, repo, commit, 0, parents[name], True)
        walk(name, repo, record, directory)
    require(args.review or modules == known, 'module inventory mismatch')
    print(json.dumps(modules, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
