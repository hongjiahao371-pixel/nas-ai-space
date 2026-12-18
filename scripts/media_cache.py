"""Seed only the three pinned assets of a portable Compose media deployment."""
import argparse
import hashlib
import inspect
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BLOCK = 1024 * 1024


def assets(machine=None):
    manifest = json.loads((ROOT / 'deploy/embeddinggemma2-manifest.json').read_text())
    arch = {'x86_64': 'amd64', 'amd64': 'amd64', 'arm64': 'arm64', 'aarch64': 'arm64'}.get(
        (machine or platform.machine()).lower())
    if arch not in manifest['runtimes']:
        raise ValueError('请在 64 位 x86 或 ARM 设备上导入模型')
    runtime = manifest['runtimes'][arch]
    base = f"https://huggingface.co/{manifest['model_repo']}/resolve/{manifest['model_revision']}/"
    items = [dict(spec, name=name, target=name, url=base + name) for name, spec in manifest['files'].items()]
    target = f"runtime-{arch}-{runtime['sha256']}.tar.gz"
    items.append(dict(runtime, name=runtime['url'].rsplit('/', 1)[1], target=target))
    return items


def open_source(folder, item):
    path = folder / item['name']
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError('需要普通文件 ' + item['name'])
        source = os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb')
    except OSError as exc:
        raise ValueError('找不到或无法读取 ' + item['name']) from exc
    info = os.fstat(source.fileno())
    if (not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= item.get('size', 128 * BLOCK)
            or info.st_size != item.get('size', info.st_size)):
        source.close()
        raise ValueError('文件大小不符，请重新下载 ' + item['name'])
    return source


def inventory(folder):
    items = assets()
    for item in items:
        with open_source(folder, item) as source:
            item['size'] = os.fstat(source.fileno()).st_size
    return items


def receive(root, items, stream):
    # Keep the entire bundle private until the final digest has passed.
    with tempfile.TemporaryDirectory(dir=root, prefix='.import-') as work:
        for item in items:
            target = root / item['target']
            if target.is_symlink() or (target.exists() and not target.is_file()):
                raise ValueError('模型缓存目标不是普通文件')
            checksum = hashlib.sha256()
            remaining = item['size']
            with (Path(work) / target.name).open('xb') as output:
                while remaining:
                    chunk = stream.read(min(remaining, BLOCK))
                    if not chunk:
                        raise ValueError('模型传输中断')
                    checksum.update(chunk)
                    output.write(chunk)
                    remaining -= len(chunk)
                output.flush()
                os.fchmod(output.fileno(), 0o644)
                os.fsync(output.fileno())
            if checksum.hexdigest() != item['sha256']:
                raise ValueError('校验失败，请重新下载 ' + item['name'])
            print('已校验 ' + item['name'], flush=True)
        for item in items:
            (Path(work) / item['target']).replace(root / item['target'])
    print('素材检索模型已导入，启动时将再次校验。', flush=True)


def install(folder):
    items = inventory(folder)
    # Send file bytes over stdin. No host-selected path is mounted or executed.
    code = "import hashlib,json,os,sys,tempfile\nfrom pathlib import Path\nBLOCK=1048576\n"
    code += inspect.getsource(receive) + "\n"
    code += "receive(Path('/models'), json.loads(sys.argv[1]), sys.stdin.buffer)"
    command = ['bash', str(ROOT / 'scripts/nas-ai'), 'compose-exec', 'run', '--rm', '-T', '--no-deps',
               '--entrypoint', 'python3', 'multimodal', '-c', code, json.dumps(items)]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as process:
        try:
            with process.stdin as pipe:
                for item in items:
                    print('正在导入 ' + item['name'], flush=True)
                    with open_source(folder, item) as source:
                        remaining = item['size']
                        while remaining:
                            data = source.read(min(remaining, BLOCK))
                            if not data:
                                raise ValueError('文件在导入时已更改')
                            pipe.write(data)
                            remaining -= len(data)
        except BrokenPipeError:
            pass
        if process.wait():
            raise ValueError('导入失败，请检查上方文件校验、媒体镜像和存储空间提示')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    try:
        install(parser.parse_args().folder.resolve(strict=True))
    except (OSError, ValueError) as error:
        sys.exit(str(error))
