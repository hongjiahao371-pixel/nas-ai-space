"""Small, generated UPK fixtures only. Run python3 -B -m unittest discover -s upk."""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import lzma
from pathlib import Path
from tempfile import TemporaryDirectory
import tarfile
import unittest
from unittest.mock import patch

if __package__:
    from . import verify_package as v
else:
    import verify_package as v


def archive(items):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        for name, data in items:
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.SYMTYPE
                info.linkname = "../outside"
            else:
                info.size = len(data)
            tar.addfile(info, io.BytesIO(data) if data else None)
    return stream.getvalue()


def section(name, data):
    return name + b":" + str(len(data)).encode() + b":" + data


def xz(data):
    return lzma.compress(data, preset=0)


def docker(role, arch):
    config = json.dumps(dict(architecture=arch, os="linux")).encode()
    filename = "blobs/sha256/" + hashlib.sha256(config).hexdigest()
    manifest = [{"Config": filename, "RepoTags": ["nasaispace/" + role + ":ugos-1.25.0-r9"]}]
    return archive([("index.json", b"{}"), ("manifest.json", json.dumps(manifest).encode()),
                    (filename, config), ("blob", b"A" * 20000)])


def package(payload, compressed=True):
    inner = archive(payload)
    outer = archive([("meta.json", b"{}"), ("rootfs.ugb", xz(inner) if compressed else inner)])
    return (v.MAGIC + section(b"sig", b"s") + section(b"pub", b"p") + section(b"ico", b"i")
            + section(b"ugb", gzip.compress(outer)))


class PackageTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "trial.upk"
        self.sums = self.root / "SHA256SUMS"
        self.out = self.root / "contents"
        self.images = self.root / "originals"
        self.images.mkdir()
        self.config = dict(appId=v.APP_ID, arch="arm64", version=dict(version=v.VERSION),
                           baseAccessInfo=dict(portInfo=dict(port="18766")))
        self.compose = (Path(__file__).parent / "ugos/rootfs_common/docker-compose.yaml").read_bytes()
        self.data = {n: docker(n[:-4], "arm64") for n in v.IMAGES}
        lines = []
        for n, data in self.data.items():
            (self.images / n).write_bytes(data)
            lines.append(f"{hashlib.sha256(data).hexdigest()}  ./rootfs_arm64/images/{n}\n")
        self.sums.write_text("".join(lines))

    def payload(self):
        return [("./config.json", json.dumps(self.config).encode()),
                ("./docker-compose.tmpl", xz(self.compose)), ("./icon.png", b"unused"),
                *[("./images/" + name, xz(data) if name == "models.tar" else data)
                  for name, data in self.data.items()]]

    def test_metadata_hashes_and_only_allowlisted_extracts(self):
        raw = package(self.payload())
        self.path.write_bytes(raw)
        report = v.verify(self.path, "arm64", images=self.images, sha256sum=self.sums, extract=self.out)
        self.assertEqual(report["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertTrue(report["compared_with_originals"])
        self.assertEqual(set(p.relative_to(self.out).as_posix() for p in self.out.rglob("*") if p.is_file()),
                         {*v.CONFIG, *("images/" + n for n in self.data)})
        for n, data in self.data.items():
            self.assertEqual(report["images"][n]["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual((self.out / "images" / n).read_bytes(), data)
        self.assertEqual((self.out / "docker-compose.tmpl").read_bytes(), self.compose)
        with self.assertRaises(FileExistsError):
            v.verify(self.path, "arm64", extract=self.out)
        self.assertTrue((self.out / "config.json").is_file())

    def test_agent_is_private_and_legacy_templates_still_verify(self):
        for damaged in (self.compose.replace(b"network_mode: none", b"network_mode: bridge"),
                        self.compose.replace(b"ops-bridge:/run/nas-ai-space-upk:ro", b"/run/docker.sock:/run/docker.sock:ro"),
                        self.compose.replace(b"/var/run/docker.sock:/run/docker.sock:ro", b"/other:/other"),
                        self.compose.replace(b"read_only: true", b"read_only: false")):
            with self.assertRaises(ValueError):
                v.check_template(damaged, v.VERSION)
        old = self.compose.split(b"\n  ops:\n")[0].replace(b"-r9", b"-r8")
        v.check_template(old, "1.25.0.0008")

    def test_plain_nested_and_x86(self):
        self.config["arch"] = "amd64"
        self.data = {n: docker(n[:-4], "amd64") for n in v.IMAGES}
        self.path.write_bytes(package(self.payload(), False))
        self.assertEqual(v.verify(self.path, "amd64")["arch"], "amd64")
        self.assertFalse(self.out.exists())

    def test_mismatched_hash_or_missing_reference(self):
        self.path.write_bytes(package(self.payload()))
        (self.images / "models.tar").write_bytes(b"not the same")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            v.verify(self.path, "arm64", images=self.images, extract=self.out)
        self.assertFalse(self.out.exists())
        self.sums.write_text(self.sums.read_text().splitlines()[0])
        with self.assertRaisesRegex(ValueError, "missing image"):
            v.verify(self.path, "arm64", sha256sum=self.sums)

    def test_identity(self):
        self.path.write_bytes(package(self.payload()))
        with self.assertRaisesRegex(ValueError, "architecture"):
            v.verify(self.path, "amd64")
        with self.assertRaisesRegex(ValueError, "version"):
            v.verify(self.path, "arm64", version="1.25.0.0003")
        for k, value in [("appId", "different"), ("baseAccessInfo", dict(portInfo=dict(port="8766")))]:
            with patch.dict(self.config, {k: value}):
                self.path.write_bytes(package(self.payload()))
                with self.assertRaises(ValueError):
                    v.verify(self.path, "arm64")
        self.compose = self.compose.replace(b"18766:", b"8766:")
        self.path.write_bytes(package(self.payload()))
        with self.assertRaisesRegex(ValueError, "compose port"):
            v.verify(self.path, "arm64")

    def test_arch_and_tag_inside_docker_image(self):
        for role, arch in [("models","amd64"), ("wrong","arm64")]:
            self.data["models.tar"] = docker(role, arch)
            self.path.write_bytes(package(self.payload()))
            with self.assertRaisesRegex(ValueError, "Docker"):
                v.verify(self.path, "arm64")

    def test_path_traversal_links_duplicates_and_omissions(self):
        good = self.payload()
        for extra in [("../evil", b""), ("/config.json", b"{}"), ("symlink", None),
                      ("root/config.json", b"{}"), ("images/extra.tar", b"")]:
            self.path.write_bytes(package(good + [extra]))
            with self.assertRaises(ValueError):
                v.verify(self.path, "arm64", extract=self.out)
            self.assertFalse(self.out.exists())
        self.path.write_bytes(package(good[:-1]))
        with self.assertRaisesRegex(ValueError, "missing UPK"):
            v.verify(self.path, "arm64")

    def test_ugcli_footer_is_bounded_and_hashed(self):
        raw = package(self.payload())
        footer = section(b"obj", b"fa" * 3788)
        self.path.write_bytes(raw + footer)
        report = v.verify(self.path, "arm64", images=self.images)
        self.assertEqual(report["sha256"], hashlib.sha256(raw + footer).hexdigest())
        for bad in (footer[:-1], footer + b"x", footer + footer, b"obj:4:zz11",
                    b"obj:1:a", b"foo:2:ab", b"obj:0:"):
            self.path.write_bytes(raw + bad)
            with self.assertRaises(ValueError):
                v.verify(self.path, "arm64")

    def test_truncated_and_corrupt_stream(self):
        ok = package(self.payload())
        for damaged in (ok[1:], ok[:-3], ok+b"extra", ok[:-8]+bytes([ok[-8]^2])+ok[-7:]):
            self.path.write_bytes(damaged)
            with self.assertRaises((ValueError, OSError, EOFError)):
                v.verify(self.path, "arm64", extract=self.out)
            self.assertFalse(self.out.exists())

    def test_stream_larger_than_buffers(self):
        self.data["models.tar"] += bytes(v.CHUNK*3)
        self.path.write_bytes(package(self.payload()))
        report = v.verify(self.path, "arm64")
        self.assertEqual(report["images"]["models.tar"]["bytes"],len(self.data["models.tar"]))


if __name__ == "__main__":
    unittest.main()
