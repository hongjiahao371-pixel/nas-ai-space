#!/usr/bin/env python3
"""Stream a NAS AI Space UPK once. This checks contents, not UGOS signature trust.

python3 upk/verify_package.py FILE.upk --arch arm64 [--images rootfs_arm64/images]
    [--sha256sum SHA256SUMS] [--extract NEW_DIR] [--version 1.25.0.0009]
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import gzip
import hashlib
import io
import json
import lzma
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tarfile
import zlib


MAGIC = b"UGREEN-PKG-FORMAT"
XZ = b"\xfd7zXZ\x00"
APP_ID = "com.jvsheng.nasaispace"
VERSION = "1.25.0.0009"
PORT = 18766
ARCHES = ("amd64", "arm64")
IMAGES = ("app.tar", "models.tar", "vectors.tar")
CONFIG = ("config.json", "docker-compose.tmpl")
STORE_ICON = "dbbe85b310be6b0d4ed2d59f0d846d4dacb74f27e504ed93061230b07b0663a1"
CHUNK = 1024 * 1024
LIMIT = 16 * 1024**3


def require(valid, message):
    if not valid:
        raise ValueError(message)


class Reader:
    """Forward-only byte counter with optional digest and copy."""
    def __init__(self, source, limit=LIMIT, *, digest=None, copy=None):
        self.source, self.limit, self.digest, self.copy = source, limit, digest, copy
        self.size = 0

    def read(self, n):
        require(n >= 0, "unbounded read")
        data = self.source.read(min(n, CHUNK, self.limit - self.size + 1))
        self.size += len(data)
        require(self.size <= self.limit, "archive exceeds size limit")
        if self.digest is not None:
            self.digest.update(data)
        if self.copy is not None:
            self.copy.write(data)
        return data


def drain(stream):
    while stream.read(CHUNK):
        pass


def file_hash(path):
    h = hashlib.sha256()
    require(path.is_file() and not path.is_symlink(), f"missing reference image {path.name}")
    with path.open("rb") as f:
        drain(Reader(f, digest=h))
    return h.hexdigest()


def field(stream):
    value = bytearray()
    for _ in range(32):
        c = stream.read(1)
        if c == b":":
            return bytes(value)
        require(c, "truncated UPK header")
        value.extend(c)
    raise ValueError("invalid UPK header")


class Section:
    """Keep gzip's read-ahead inside the declared UGB byte range."""
    def __init__(self, stream, length):
        self.stream = stream
        self.remaining = length

    def read(self, n=-1):
        if not self.remaining or not n:
            return b""
        data = self.stream.read(self.remaining if n < 0 else min(n, self.remaining))
        require(data, "truncated UGB")
        self.remaining -= len(data)
        return data


def read_header(stream, size, *, icon_sha256=None):
    require(stream.read(len(MAGIC)) == MAGIC, "invalid UPK magic")
    sections = {}
    while True:
        name, length = field(stream), field(stream)
        require(name in (b"sig", b"pub", b"ico", b"ugb") and name not in sections,
                "unknown or repeated UPK section")
        require(length.isdigit() and 0 < int(length) <= size - stream.size, "invalid section length")
        sections[name] = int(length)
        if name == b"ugb":
            require(len(sections) == 4, "missing UPK section")
            return Section(stream, int(length))
        require(int(length) <= 4 * CHUNK, "unexpectedly large header field")
        data = stream.read(int(length))
        require(len(data) == int(length), "truncated header field")
        if name == b"ico" and icon_sha256:
            require(hashlib.sha256(data).hexdigest() == icon_sha256, "incorrect UPK icon")


def read_footer(stream, size):
    # ugcli 1.1.0.25 appends a length-delimited hex object after the gzip.
    # UGOS handles signature verification. Never ignore arbitrary trailing data.
    if stream.size == size:
        return
    require(field(stream) == b"obj", "unexpected UPK footer")
    length = field(stream)
    require(length.isdigit() and 0 < int(length) <= CHUNK and
            int(length) % 2 == 0 and stream.size + int(length) == size,
            "invalid UPK footer length")
    value = stream.read(int(length))
    require(len(value) == int(length) and re.fullmatch(rb"[a-fA-F0-9]+", value),
            "invalid UPK footer object")


def path_parts(name):
    path = PurePosixPath(name)
    require(not path.is_absolute() and ".." not in path.parts and "\\" not in name,
            "unsafe archive path")
    return path.parts


class CheckedInfo(tarfile.TarInfo):
    def _proc_member(self, archive):
        # Reject extensions that could force tarfile to buffer arbitrary metadata.
        if self.type in (tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.GNUTYPE_LONGNAME,
                         tarfile.GNUTYPE_LONGLINK, tarfile.SOLARIS_XHDTYPE):
            require(0 <= self.size <= CHUNK, "oversized tar extension")
        require(self.type != tarfile.GNUTYPE_SPARSE, "sparse member")
        return super()._proc_member(archive)


def members(stream):
    with tarfile.open(fileobj=stream, mode="r|", bufsize=CHUNK, tarinfo=CheckedInfo) as tar:
        for i, member in enumerate(tar):
            require(i < 2048 and 0 <= member.size <= LIMIT, "unexpected tar member count or size")
            parts = path_parts(member.name)
            if member.isdir():
                continue
            require(parts and member.isfile() and not member.issparse(), "non-regular archive member")
            with tar.extractfile(member) as src:
                yield parts, src, member.size
    # Consume padding, verify compression footers and account for all bytes.
    drain(stream)


def unpack(stream, depth=0):
    require(depth <= 2, "too many nested archives")
    for parts, src, _ in members(stream):
        name = parts[-1]
        if name not in CONFIG and not name.endswith((".ugb", ".tar")):
            continue
        with ExitStack() as stack:
            data = src
            if src.peek(6).startswith(XZ):
                data = stack.enter_context(lzma.LZMAFile(src, "rb"))
            if name.endswith(".ugb"):
                yield from unpack(Reader(data), depth+1)
            else:
                if name.endswith(".tar"):
                    require(name in IMAGES and parts[-2:] == ("images", name), "unexpected image archive")
                yield name, data


def small(stream):
    data = stream.read(CHUNK + 1)
    require(len(data) <= CHUNK and data, "empty or oversized metadata")
    return data


def check_config(data, arch, version):
    cfg = json.loads(data)
    require(cfg["appId"] == APP_ID, "incorrect appId")
    require(cfg["version"]["version"] == version, "incorrect version")
    require(cfg["arch"] == arch, "incorrect architecture")
    require(str(cfg["baseAccessInfo"]["portInfo"]["port"]) == str(PORT), "incorrect UPK port")
    if version == "1.25.0.0010":
        site = "https://hongjiahao371-pixel.github.io/nas-ai-space/"
        links = cfg.get("licenceAgreementLink") or cfg.get("licenseAgreementLink", [])
        require(cfg.get("privacyPolicyLink") == [site+"privacy.html"] and site+"terms.html" in links
                and cfg.get("sourceCodeLink") and cfg.get("technicalSupportLink"), "missing store links")
        require(cfg.get("productSeries") == "nasync" and not cfg.get("allowAddAccessPath")
                and cfg["version"]["lowVersion"] == "1.20.0.0000"
                and any(x.get("name") == "com.ugreen.docker" and x.get("version") == "1.20.0.0000"
                        and x.get("dependType") == 1 for x in cfg.get("dependList", [])), "incorrect store dependency")
        params = cfg["installParameters"]
        items = {x["key"]: x for x in params["list"]}
        require(params.get("risk") is True and len(params["riskMsg"]) >= 2 and set(items) == {"SETUP_PASSWORD", "MEDIA_DIR"}
                and all(x["isRequired"] for x in items.values())
                and items["SETUP_PASSWORD"]["miniLength"] == 8
                and items["SETUP_PASSWORD"]["maxLength"] == 512, "missing store install safeguards")


def image_revision(version):
    """Do not reuse cached image tags from the initial 1.25.0 trial build."""
    release, build = version.rsplit(".", 1)
    return release + (f"-r{int(build)}" if release == "1.25.0" and int(build) >= 4 else "")


def check_template(data, version):
    text = data.decode().replace("\r\n", "\n")
    tags = re.findall(r'''(?m)^\s*image:\s*["']?([^\s'"]+)''', text)
    expected = ["nasaispace/" + role + ":ugos-" + image_revision(version)
                for role in ("app", "app", "app", "models", "vectors")]
    if version == "1.25.0.0010":
        require(not re.search(r"(?m)^\s*(privileged|cap_add|devices|network_mode|pid|ipc|group_add|build|external_links)\s*:", text)
                and "/dev/" not in text.replace("exec 3<>/dev/tcp/127.0.0.1/6333", "")
                and not any(x in text for x in ("docker.sock", "ops-bridge", "librknnrt", ":latest",
                                                 "/opt/space_ops.py", "/opt/agent.py")), "unsafe store service")
        require(text.count("no-new-privileges:true") == 5 and text.count(":/library:ro") == 2
                and text.count("ports:") == 1 and "/opt/store_boot.py" in text and "NAS_AI_STORE_BUILD=1" in text
                and text.count("NAS_AI_OPS_URL=") == 1 and "NAS_AI_OPS_URL=\n" in text, "unsafe store settings")
    elif version.startswith("1.25.0.") and int(version.rsplit(".", 1)[-1]) >= 9:
        expected.append("nasaispace/app:ugos-" + image_revision(version))
        body = text.replace("\r\n", "\n")
        services, marker, volumes = body.partition("\nvolumes:\n")
        app, sep, ops = services.partition("\n  ops:\n")
        require(sep and marker and "ops-bridge:" in volumes, "missing resource service")
        require("docker.sock" not in app and "docker.sock" not in volumes
                and ops.count("docker.sock") == 2 and "/var/run/docker.sock:/run/docker.sock:ro" in ops,
                "incorrect Docker socket scope")
        require("ops-bridge:/run/nas-ai-space-upk:ro" in app.split("\n  indexer:")[0]
                and app.count("ops-bridge:") == 1 and "ops-bridge:/run/nas-ai-space-upk" in ops,
                "incorrect private bridge")
        require(all(field in ops for field in ("network_mode: none", "read_only: true", "cap_drop: [ALL]",
                                             "no-new-privileges:true", "/opt/space_ops.py"))
                and not any(field in ops for field in ("ports:", "cap_add:", "privileged:", "/library", "/app/data")),
                "unsafe resource service")
    require(Counter(tags) == Counter(expected), "incorrect compose images")
    require(re.search(r'''(?m)^\s*-\s*["']?18766:8000["']?\s*$''', text), "incorrect compose port")


def check_image(stream, name, arch, version):
    """Read only Docker metadata. Skip each layer in bounded blocks."""
    tag = "nasaispace/" + name[:-4] + ":ugos-" + image_revision(version)
    target = config_id = None
    for parts, src, size in members(stream):
        path = "/".join(parts)
        if path == "manifest.json":
            require(target is None and size <= CHUNK, "invalid Docker manifest")
            manifest = json.loads(small(src))
            require(len(manifest) == 1 and manifest[0]["RepoTags"] == [tag], "incorrect Docker tag")
            target = manifest[0]["Config"]
            require(re.fullmatch("blobs/sha256/[a-f0-9]{64}", target), "invalid image config path")
        elif path == target:
            require(config_id is None and size <= CHUNK, "invalid Docker config")
            raw = small(src)
            config_id = hashlib.sha256(raw).hexdigest()
            require(target == "blobs/sha256/" + config_id, "incorrect Docker config SHA-256")
            cfg = json.loads(raw)
            require(cfg["architecture"] == arch and cfg["os"] == "linux", "incorrect Docker architecture")
    require(config_id is not None, "image config missing")
    return "sha256:" + config_id


def checksums(path, arch):
    result = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            match = re.fullmatch(r"([a-fA-F0-9]{64}) [ *](.+)", line.rstrip("\r\n"))
            require(match, "invalid sha256sum line")
            digest, file = match.groups()
            p = PurePosixPath(file)
            if p.name not in IMAGES or any("rootfs_" + a in p.parts for a in ARCHES if a != arch):
                continue
            require(p.name not in result, "duplicate sha256sum entry")
            result[p.name] = digest.lower()
    require(set(result) == set(IMAGES), "missing image reference SHA-256")
    return result


def verify(path, arch, *, version=VERSION, images=None, sha256sum=None, extract=None):
    require(arch in ARCHES, "unsupported architecture")
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+\.[0-9]{4}", version), "invalid version")
    expected = checksums(sha256sum, arch) if sha256sum else {}
    if images:
        for name in IMAGES:
            value = file_hash(images / name)
            require(expected.get(name, value) == value, "image references disagree")
            expected[name] = value

    result = dict(appId=APP_ID, version=version, arch=arch, port=PORT, images={},
                  compared_with_originals=bool(expected))
    seen = set()
    with ExitStack() as undo:
        if extract:
            extract.mkdir(mode=0o700, exist_ok=False)
            undo.callback(extract.rmdir)
            (extract / "images").mkdir(mode=0o700)
            undo.callback((extract / "images").rmdir)
        package_hash = hashlib.sha256()
        with path.open("rb") as src:
            stream = Reader(src, digest=package_hash)
            length = os.fstat(src.fileno()).st_size
            icon = STORE_ICON if version == "1.25.0.0010" else None
            section = read_header(stream, length, icon_sha256=icon)
            if icon:
                result["icon_sha256"] = icon
            with gzip.GzipFile(fileobj=section, mode="rb") as gz:
                for name, payload in unpack(Reader(gz)):
                    require(name not in seen, "duplicate payload " + name)
                    seen.add(name)
                    with ExitStack() as stack:
                        out = None
                        if extract:
                            destination = extract / ("images" if name in IMAGES else "") / name
                            out = stack.enter_context(destination.open("xb"))
                            undo.callback(destination.unlink)
                        if name in CONFIG:
                            data = small(payload)
                            if name == "config.json":
                                check_config(data, arch, version)
                            else:
                                check_template(data, version)
                            if out:
                                out.write(data)
                            continue
                        digest = hashlib.sha256()
                        image = Reader(payload, digest=digest, copy=out)
                        identity = check_image(image, name, arch, version)
                        value = digest.hexdigest()
                        require(expected.get(name, value) == value, "SHA-256 mismatch " + name)
                        result["images"][name] = dict(bytes=image.size, sha256=value, image_id=identity)
            require(not section.remaining, "UGB size mismatch")
            read_footer(stream, length)
            require(stream.size == length and not src.read(1), "UPK changed or incomplete")
        require(seen == set(IMAGES + CONFIG), "missing UPK files")
        result.update(bytes=length, sha256=package_hash.hexdigest())
        undo.pop_all()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--arch", required=True, choices=ARCHES)
    parser.add_argument("--version", default=VERSION)
    parser.add_argument("--images", type=Path)
    parser.add_argument("--sha256sum", "--checksums", type=Path)
    parser.add_argument("--extract", type=Path, help="New directory only")
    args = parser.parse_args()
    try:
        print(json.dumps(verify(**vars(args)), indent=2))
    except (ValueError, OSError, EOFError, lzma.LZMAError, tarfile.TarError, zlib.error,
            KeyError, TypeError, IndexError) as exc:
        sys.exit("UPK verification failed: " + str(exc))


if __name__ == "__main__":
    main()
