#!/usr/bin/env python3
"""Install only the two verified RK3588 classifier assets. No vendor libraries copied."""
import argparse
import hashlib
import os
from pathlib import Path
import tempfile
import urllib.request

ROOT = "https://raw.githubusercontent.com/airockchip/rknn-toolkit2/2c723177a94fac65cbc036d722907ddbc91980cf/"
FILES = {
    "mobilenet_v1.rknn": ("rknpu2/examples/rknn_api_demo/model/RK3588/mobilenet_v1.rknn",
                          "381dae3b7038a98b10f6ec9dcdbb094a49247341856fb294e692ef518218fcfb"),
    "labels.txt": ("rknn-toolkit2/examples/tflite/mobilenet_v1/labels.txt",
                   "1e3ce2539ea02a81eac8ddc06bb7bfbbc7dfbd1e4e092672284410e8fd73ae57"),
}


def prepare(folder, download=False):
    if folder.is_symlink():
        raise ValueError("不支持符号链接目录")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for name, (source, expected) in FILES.items():
            path = folder / name
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError(name)
            if path.is_file():
                if path.stat().st_size > 6_000_000 or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                    raise ValueError(f"已有 {name} 校验不符，未覆盖")
            else:
                if not download:
                    raise ValueError(f"缺少 {name}，可指定 --download 从瑞芯微官方仓库下载")
                with urllib.request.urlopen(ROOT + source, timeout=60) as src:
                    data = src.read(6_000_001)
                if hashlib.sha256(data).hexdigest() != expected:
                    raise ValueError(f"{name} 下载校验失败")
                staged = Path(tmp) / name
                staged.write_bytes(data)
                staged.chmod(0o644)
        for staged in Path(tmp).iterdir():
            os.link(staged, folder / staged.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("runtime/rknn"))
    args = parser.parse_args()
    try:
        prepare(args.output, args.download)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"RKNN 资源准备失败，{exc}\n")
    print("RKNN assets verified")
