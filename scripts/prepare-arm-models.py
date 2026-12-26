#!/usr/bin/env python3
"""校验 ARM 离线资源，仅补齐缺失的 EmbeddingGemma 权重，无需联网。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
from contextlib import nullcontext
import zlib

from media_cache import BLOCK, assets, bundle


QWEN = {
    "Qwen3-VL-2B-Instruct-Q4_K_M.gguf": "858fcf2a39dc73b26dd86592cb0a5f949b59d1edb365d1dea98e46b02e955e56",
    "Qwen3-Embedding-0.6B-Q8_0.gguf": "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439",
    "mmproj-Qwen3-VL-2B-Instruct-Q8_0.gguf": "69066c8f279ec85ff48ab4059f6ebba0d2932ca57667f2bbdac7d9805bca9e7b",
    "Qwen3-0.6B-Q8_0.gguf": "9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031",
}


def digest(source, output=None):
    checksum = hashlib.sha256()
    while chunk := source.read(BLOCK):
        checksum.update(chunk)
        if output is not None:
            output.write(chunk)
    return checksum.hexdigest()


def check_file(path, expected=None, size=None):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not info.st_size or size is not None and info.st_size != size:
        raise ValueError(f"文件类型或大小不符，已保留原文件 {path}")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        actual = digest(stream)
        if path.suffix == ".json":
            stream.seek(0)
            try:
                json.load(stream)
            except ValueError as exc:
                raise ValueError(f"无效的 JSON 文件 {path}") from exc
    if expected and actual != expected:
        raise ValueError(f"SHA-256 不符，已保留原文件 {path}")
    return actual


def prepare(runtime):
    weights, whisper = runtime / "weights", runtime / "whisper"
    for folder in (weights, whisper):
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError(f"需要普通目录 {folder}")

    # Whisper is supplied separately. Record its fingerprints without claiming
    # that an arbitrary compatible local checkpoint has an upstream checksum.
    vocabulary = sorted(whisper.glob("vocabulary*"))
    if not vocabulary:
        raise ValueError(f"缺少词表 {whisper}/vocabulary*")
    speech = [whisper / name for name in ("model.bin", "config.json", "tokenizer.json")]
    fingerprints = {path.name: check_file(path) for path in speech + vocabulary}
    for name, checksum in QWEN.items():
        check_file(weights / name, checksum)

    items = assets("arm64")
    missing = {}
    for item in items:
        if not item["name"].endswith(".gguf"):
            continue
        target = weights / item["name"]
        if target.exists() or target.is_symlink():
            check_file(target, item["sha256"], item["size"])
        else:
            missing[item["name"]] = item

    installed = []
    # Keep new weights private until every entry, including the ARM binary
    # archive, passes the pinned manifest. A repeat check needs no write access.
    stage = tempfile.TemporaryDirectory(dir=weights, prefix=".arm-") if missing else nullcontext()
    with stage as work:
        with bundle(runtime / "offline.zip", items) as archive:
            for item in items:
                name = item["name"]
                destination = (Path(work) / name).open("xb") if name in missing else nullcontext()
                with destination as output, archive.open(name) as source:
                    if digest(source, output) != item["sha256"]:
                        raise ValueError(f"离线包中 {name} 的 SHA-256 不符")
                    if output is not None:
                        output.flush()
                        os.fchmod(output.fileno(), 0o644)
                        os.fsync(output.fileno())
        for name, item in missing.items():
            # Atomic no-clobber publish, including when two installers race.
            try:
                os.link(Path(work) / name, weights / name)
                installed.append(name)
            except FileExistsError:
                check_file(weights / name, item["sha256"], item["size"])

    return {"ok": True, "runtime": str(runtime), "qwen_verified": list(QWEN),
            "zip_verified": [item["name"] for item in items], "installed": installed,
            "whisper_sha256": fingerprints}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=Path("runtime"))
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.runtime), ensure_ascii=False))
    except (OSError, ValueError, zlib.error) as exc:
        parser.exit(1, f"ARM 离线资源准备失败：{exc}\n")


if __name__ == "__main__":
    main()
