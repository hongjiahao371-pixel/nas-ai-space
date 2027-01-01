"""Keep the portable review target separate from the hardware-specific UPKs."""
import io
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]):
    import overlay
    from verify_package import check_template, Reader, read_header, MAGIC, STORE_ICON


class StoreProfileTest(unittest.TestCase):
    version = "1.25.0.0010"

    def test_packaged_icon_must_equal_listing(self):
        artwork = (overlay.PKG / "store/listing/icon.png").read_bytes()
        header = MAGIC + b"sig:1:s" + b"pub:1:p" + b"ico:" + str(len(artwork)).encode() + b":"
        data = header + artwork + b"ugb:1:x"
        read_header(Reader(io.BytesIO(data)), len(data), icon_sha256=STORE_ICON)
        damaged = header + b"?" + artwork[1:] + b"ugb:1:x"
        with self.assertRaisesRegex(ValueError, "incorrect UPK icon"):
            read_header(Reader(io.BytesIO(damaged)), len(data), icon_sha256=STORE_ICON)

    def test_dual_arch_manifest_and_permissions(self):
        for arch in ("amd64", "arm64"):
            with self.subTest(arch=arch), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp)
                overlay.render(out, arch, store=True)
                config = yaml.safe_load((out / "project.yaml").read_bytes())
                self.assertEqual(config["support_arch"], [arch])
                self.assertEqual(config["app_id"], "com.jvsheng.nasaispace")
                self.assertEqual(config["port"], 18766)
                self.assertFalse(config["allow_add_access_path"])
                for key in ("privacy_policy_link", "license_agreement_link",
                            "source_code_link", "technical_support_link"):
                    self.assertTrue(config[key][0].startswith("https://"))
                params = {p["key"]: p for p in config["parameters"]}
                self.assertTrue(params["MEDIA_DIR"]["required"])
                pw = params["SETUP_PASSWORD"]
                self.assertEqual((pw["type"], pw["min_length"], pw["max_length"], pw["required"]),
                                 ("password", 8, 512, True))
                self.assertNotIn("default", pw)
                root = out / "rootfs_common"
                self.assertEqual((root / "icon.png").read_bytes(), (overlay.PKG / "store/listing/icon.png").read_bytes())
                text = (root / "docker-compose.yaml").read_text()
                check_template(text.encode(), self.version)
                check_template(text.replace("\n", "\r\n").encode(), self.version)
                services = yaml.safe_load(text)["services"]
                self.assertEqual(set(services), {"app", "indexer", "models", "speech", "qdrant"})
                self.assertEqual(services["models"]["mem_limit"], "3300m" if arch == "arm64" else "4608m")
                self.assertEqual("NAS_AI_ARM_PROFILE=ugos-rk3588" in text, arch == "arm64")
                for name, cfg in services.items():
                    self.assertIn("no-new-privileges:true", cfg["security_opt"])
                    self.assertEqual("ports" in cfg, name == "app")
                    if name in ("app", "indexer"):
                        self.assertIn("${MEDIA_DIR}:/library:ro", cfg["volumes"])

    def test_dangerous_or_stale_template_fails_packaging(self):
        original = (overlay.PKG / "store/docker-compose.yaml").read_text()
        check_template(original.encode(), self.version)
        bad = ["    cap_add: [CHOWN]", "    devices: []", "    pid: host", "    privileged: true",
               "    volumes: [/var/run/docker.sock:/tmp/docker.sock:ro]", "    network_mode: host"]
        variants = [original + "\n" + row for row in bad] + [
            original.replace("ugos-1.25.0-r10", "ugos-1.25.0-r9", 1),
            original.replace(":/library:ro", ":/library:rw", 1),
            original.replace("NAS_AI_OPS_URL=", "NAS_AI_OPS_URL=http://ops:1234"),
            original.replace("no-new-privileges:true", "no-new-privileges:false", 1),
        ]
        for i, text in enumerate(variants):
            with self.subTest(case=i), self.assertRaises(ValueError):
                check_template(text.encode(), self.version)

    def test_only_seven_locked_ocr_dependencies_are_unpacked(self):
        for arch in ("amd64", "arm64"):
            with self.subTest(arch=arch), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                lock = overlay.LOCK / (arch + ".lock")
                rows = [shlex.split(line) for line in lock.read_text().splitlines()]
                target = root / "deps" / arch
                target.mkdir(parents=True)
                checksums = {}
                for _, filename, size, digest in rows:
                    file = target / filename
                    with file.open("wb") as f:
                        f.truncate(int(size))
                    checksums[file] = digest.removeprefix("SHA256:")
                for item in ("usr/bin/tesseract", "usr/share/tesseract-ocr/5/tessdata/eng.traineddata",
                             "usr/share/tesseract-ocr/5/tessdata/chi_sim.traineddata"):
                    stub = root / "result" / item
                    stub.parent.mkdir(parents=True, exist_ok=True)
                    stub.touch()
                with patch.object(overlay, "sha", side_effect=checksums.get), patch.object(overlay.subprocess, "run") as run:
                    overlay.stage(root, arch, root / "result", store=True)
                names = {call.args[0][2].name.split("_")[0] for call in run.call_args_list}
                self.assertEqual(run.call_count, 7)
                self.assertEqual(names, overlay.OCR_PACKAGES)
                self.assertFalse((root / "result/opt").exists())
