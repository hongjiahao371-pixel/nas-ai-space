#!/usr/bin/env python3
"""Stage the trusted NAS FFmpeg, ELF loader and libraries for /opt/rkmpp:ro."""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


def libraries(output: str) -> dict[str, Path]:
    files = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 3 or fields[1] != "=>":
            continue
        name, path = fields[0], Path(fields[2])
        if Path(name).name != name or name in (".", "..") or not path.is_absolute():
            raise ValueError(f"无法解析依赖 {name}")
        if name in files and path != files[name]:
            raise ValueError(f"依赖冲突 {name}")
        files[name] = path
    if not files:
        raise ValueError("ldd 未列出动态库")
    return files


def run(command: list[str]) -> str:
    return subprocess.check_output(command, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                                   stderr=subprocess.STDOUT, timeout=30, text=True)


def prepare(binary: Path, output: Path, loader: Path = Path("/lib/ld-linux-aarch64.so.1")) -> None:
    if platform.system() != "Linux" or platform.machine().lower() not in {"aarch64", "arm64"}:
        raise ValueError("仅适用于 ARM64 Linux NAS")
    if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        raise ValueError("目标必须为空目录。更新时请另选 --output 新目录，验证通过后切换挂载")
    if not binary.is_absolute() or not binary.is_file() or not loader.is_file():
        raise ValueError("请提供可信的系统 FFmpeg 绝对路径和 ARM64 动态加载器")
    libs = libraries(run(["ldd", str(binary)]))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".prepare-rkmpp-", dir=output.parent) as work:
        root = Path(work) / "runtime"
        libdir = root / "lib"
        libdir.mkdir(parents=True)
        for name, src in libs.items():
            shutil.copyfile(src, libdir / name)
            (libdir / name).chmod(0o644)
        for name, src in (("ffmpeg", binary), ("ld.so", loader)):
            shutil.copyfile(src, root / name)
            (root / name).chmod(0o755)
        libdir.chmod(0o755)
        root.chmod(0o755)
        check = [str(root / "ld.so"), "--library-path", str(libdir), str(root / "ffmpeg"), "-hide_banner", "-encoders"]
        if not re.search(r"(?m)^\s*V\S*\s+h264_rkmpp\s", run(check)):
            raise ValueError("宿主机 FFmpeg 不含 h264_rkmpp 编码器")
        root.rename(output)
    print(json.dumps({"ok": True, "runtime": str(output), "libraries": len(libs), "encoder": "h264_rkmpp"}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", type=Path, default=Path("/usr/bin/ffmpeg"), help="Trusted NAS system FFmpeg")
    parser.add_argument("--output", type=Path, default=Path("runtime/rkmpp"))
    args = parser.parse_args()
    try:
        prepare(args.ffmpeg, args.output)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"RKMPP 运行环境准备失败，原目录未替换：{exc}\n")


if __name__ == "__main__":
    main()
