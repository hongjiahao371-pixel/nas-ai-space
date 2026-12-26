"""Host packaging, RKMPP selection and isolated software fallback. No Rockchip board required."""
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services import rockchip


class RockchipTests(unittest.TestCase):
    def setUp(self):
        from app.services import proxy
        self.proxy = proxy
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "private footage.mov"
        self.target = self.root / "out.mp4"
        self.enterContext(patch.dict(os.environ, NAS_AI_RKMPP="auto"))
        self.enterContext(patch.object(rockchip, "_next_probe", 0))
        self.enterContext(patch.object(rockchip, "_ready", False))

    def test_disabled_unmounted_wrong_platform_and_missing_devices_never_execute(self):
        with patch.object(rockchip, "RUNTIME", self.root), patch.object(rockchip.subprocess, "run") as run, \
                patch.object(rockchip.platform, "system", return_value="Linux"), \
                patch.object(rockchip.platform, "machine", return_value="x86_64") as machine:
            self.assertEqual(rockchip.health()["reason"], "not_linux_arm64")
            machine.return_value = "aarch64"
            with patch.dict(os.environ, NAS_AI_RKMPP="off"):
                self.assertEqual(rockchip.health()["reason"], "disabled")
            with patch.object(rockchip, "RUNTIME", self.root / "absent"):
                self.assertEqual(rockchip.health()["reason"], "runtime_not_mounted")
            for name in ("ffmpeg", "ld.so"):
                (self.root / name).touch(mode=0o755)
                (self.root / name).chmod(0o755)
            (self.root / "lib").mkdir()
            with patch.object(rockchip, "DEVICES", [self.root / "missing"]):
                self.assertIn("missing_or_denied", rockchip.health()["reason"])
            run.assert_not_called()

    def test_probe_is_real_bounded_and_negative_cached(self):
        with patch.object(rockchip, "_unavailable", return_value=""), \
                patch.object(rockchip.subprocess, "run", side_effect=subprocess.TimeoutExpired("ffmpeg", 12)) as run, \
                self.assertLogs(rockchip.logger, "WARNING") as log:
            self.assertFalse(rockchip.available())
            self.assertFalse(rockchip.available())
            run.assert_called_once()
            args, options = run.call_args
            self.assertEqual(args[0][:4], ["/opt/rkmpp/ld.so", "--library-path", "/opt/rkmpp/lib", "/opt/rkmpp/ffmpeg"])
            self.assertIn("h264_rkmpp", args[0])
            self.assertEqual(options["timeout"], 12)
            self.assertIn("TimeoutExpired", log.output[0])

    def test_failed_probe_uses_unmodified_software_options(self):
        with patch.object(rockchip, "_unavailable", return_value="disabled"), \
                patch.object(self.proxy, "_run") as run, patch.object(rockchip, "_encode") as hw:
            self.proxy._render_low_bitrate(self.source, self.target, "480p", "mov")
            hw.assert_not_called()
            command = run.call_args.args[0]
            self.assertIn("libx264", command)
            self.assertIn("yuv420p", command)
            self.assertEqual(command[command.index("-maxrate") + 1], "620k")
            self.assertEqual(command[command.index("-protocol_whitelist") + 1], "file")
            self.assertNotIn("/opt/rkmpp", " ".join(command))

    def test_all_profiles_select_only_vendor_h264_and_keep_original_maps(self):
        def vendor(cmd, **options):
            self.assertEqual(cmd[:4], ["/opt/rkmpp/ld.so", "--library-path", "/opt/rkmpp/lib", "/opt/rkmpp/ffmpeg"])
            self.assertEqual(cmd[cmd.index("-c:v") + 1], "h264_rkmpp")
            self.assertEqual(cmd[cmd.index("-pix_fmt") + 1], "nv12")
            self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")
            self.assertIn("+faststart", cmd)
            self.assertNotIn("-crf", cmd)
            self.assertNotIn("-preset", cmd)
            self.assertNotIn("-hwaccel", cmd)
            self.assertNotEqual(Path(cmd[-1]), self.target)
            Path(cmd[-1]).write_bytes(b"verified")

        with patch.object(rockchip, "available", return_value=True), \
                patch.object(rockchip.subprocess, "run", side_effect=vendor) as run, \
                patch.object(rockchip, "_verify") as verify, patch.object(self.proxy, "_run") as cpu, \
                self.assertLogs(rockchip.logger, "INFO") as log:
            self.proxy._encode_video(self.source, self.target, True)
            for quality in ("480p", "720p", "1080p"):
                self.proxy._render_low_bitrate(self.source, self.target, quality, "mov", fit_portrait=True)
            self.proxy._encode_look_video(self.source, self.root / "look.cube", self.target, True, "lut3d")
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual([c[c.index("-b:v") + 1] for c in commands], ["4400k", "620k", "1250k", "3000k", "3000k"])
            self.assertIn("0:a?", commands[0])
            self.assertIn("0:v:0?", commands[1])
            self.assertIn("-protocol_whitelist", commands[1])
            self.assertIn("setsar=1", commands[1][commands[1].index("-vf") + 1])
            self.assertIn("lut3d=file=", commands[-1][commands[-1].index("-vf") + 1])
            self.assertEqual(verify.call_count, 5)
            self.assertEqual(self.target.read_bytes(), b"verified")
            self.assertEqual(sum("encoder=h264_rkmpp status=ok" in s for s in log.output), 5)
            self.assertNotIn("private footage", "".join(log.output))
            cpu.assert_not_called()

    def test_failed_hardware_never_publishes_or_leaks_partial_output(self):
        for exc in (OSError("private footage"), subprocess.CalledProcessError(1, ["loader", "private footage"]),
                    subprocess.TimeoutExpired(["loader"], 7200)):
            def fail(inputs, outputs, rate, staged, timeout):
                staged.write_bytes(b"partial")
                raise exc

            self.target.write_bytes(b"previous")
            with self.subTest(error=type(exc)), patch.object(rockchip, "available", return_value=True), \
                    patch.object(rockchip, "_encode", side_effect=fail), patch.object(self.proxy, "_run") as cpu, \
                    self.assertLogs(rockchip.logger, "INFO") as log:
                self.proxy._encode_video(self.source, self.target, True)
                cpu.assert_called_once()
                self.assertIn("libx264", cpu.call_args.args[0])
                self.assertEqual(self.target.read_bytes(), b"previous")
                self.assertFalse(list(self.root.glob(".rkmpp-*")))
                self.assertNotIn("private footage", "".join(log.output))
                self.assertIn("status=fallback", log.output[0])
                self.assertIn("encoder=libx264 status=ok", log.output[1])

    def test_interrupt_never_starts_software_fallback(self):
        with patch.object(rockchip, "available", return_value=True), \
                patch.object(rockchip, "_encode", side_effect=InterruptedError), patch.object(self.proxy, "_run") as cpu:
            with self.assertRaises(InterruptedError):
                self.proxy._render_video_proxy(None, self.source, self.target, lambda: False)
            cpu.assert_not_called()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg and ffprobe required")
    def test_corrupt_zero_exit_retries_with_real_ffmpeg_and_decodes(self):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=25",
                        "-frames:v", "3", "-c:v", "libx264", str(self.source)], check=True, timeout=15)
        def corrupt(inputs, outputs, rate, staged, timeout):
            staged.write_bytes(b"broken")

        with patch.object(rockchip, "available", return_value=True), \
                patch.object(rockchip, "_encode", side_effect=corrupt), self.assertLogs(rockchip.logger, "INFO") as log:
            self.proxy._render_low_bitrate(self.source, self.target, "720p")
            rockchip._verify(self.target, probe=True)
            self.assertIn("status=fallback", log.output[0])
            self.assertIn("encoder=libx264 status=ok", log.output[1])


class HostPreparationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("prepare", Path(__file__).parents[1] / "scripts/prepare-rkmpp.py")
        cls.prepare = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.prepare)

    def test_ldd_preserves_soname_and_rejects_missing_or_escaping_paths(self):
        deps = self.prepare.libraries("linux-vdso.so.1 (0xff)\n libmpp.so.1 => /lib/libmpp.so.1.2 (0xff)\n /lib/ld-linux-aarch64.so.1 (0xff)")
        self.assertEqual(deps, {"libmpp.so.1": Path("/lib/libmpp.so.1.2")})
        for line in ("libx.so => not found", "../x => /lib/libc.so.6 (0xff)", "linux-vdso.so.1 (0xff)"):
            with self.assertRaises(ValueError):
                self.prepare.libraries(line)

    def test_never_overwrites_existing_installation(self):
        platform = self.prepare.platform
        with tempfile.TemporaryDirectory() as d, patch.object(platform, "system", return_value="Linux"), \
                patch.object(platform, "machine", return_value="aarch64"):
            keep = Path(d) / "existing"
            keep.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                self.prepare.prepare(Path("/usr/bin/ffmpeg"), Path(d))
            self.assertEqual(keep.read_bytes(), b"keep")

    def test_only_publish_complete_bundle_with_verified_encoder(self):
        platform = self.prepare.platform
        with tempfile.TemporaryDirectory() as d, patch.object(platform, "system", return_value="Linux"), \
                patch.object(platform, "machine", return_value="aarch64"):
            root = Path(d)
            for name in ("ffmpeg", "ld", "libmpp.so.1.2"):
                (root / name).write_bytes(name.encode())
            lib = root / "libmpp.so.1.2"
            deps = f"libmpp.so.1 => {lib} (0xff)"
            output = root / "runtime" / "rkmpp"
            with patch.object(self.prepare, "run", side_effect=[deps, " V..... libx264 unavailable"]):
                with self.assertRaises(ValueError):
                    self.prepare.prepare(root / "ffmpeg", output, root / "ld")
            self.assertFalse(output.exists())
            with patch.object(self.prepare, "run", side_effect=[deps, " V..... h264_rkmpp Rockchip"]), \
                    patch("builtins.print"):
                self.prepare.prepare(root / "ffmpeg", output, root / "ld")
            self.assertEqual((output / "lib/libmpp.so.1").read_bytes(), lib.read_bytes())
            self.assertEqual((output / "ld.so").read_bytes(), b"ld")
            self.assertEqual((output / "ffmpeg").read_bytes(), b"ffmpeg")
