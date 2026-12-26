"""Host-side ARM Compose generation with synthetic sysfs and device metadata."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/arm-profile.py"
spec = importlib.util.spec_from_file_location("arm_profile", SCRIPT)
profile = importlib.util.module_from_spec(spec)
spec.loader.exec_module(profile)


class ArmProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runtime = self.root / "staged/runtime"
        self.options = dict.fromkeys(profile.SWITCHES, "auto")
        self.uname = SimpleNamespace(system="Linux", machine="aarch64")
        host = patch.object(profile.platform, "uname", return_value=self.uname)
        host.start()
        self.addCleanup(host.stop)
        self.gids = {"/dev/dma_heap/system": 91, "/dev/dma_heap/cma": 91, "/dev/mpp_service": 73}
        original = Path.lstat

        def metadata(path):
            if self.root in path.parents:
                name = "/" + str(path.relative_to(self.root))
                if name in self.gids:
                    return SimpleNamespace(st_mode=stat.S_IFCHR | 0o660, st_gid=self.gids[name])
            return original(path)

        devices = patch.object(Path, "lstat", metadata)
        devices.start()
        self.addCleanup(devices.stop)

    def put(self, relative, data="fixture", executable=False):
        path = self.root / relative
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(data)
        if executable:
            path.chmod(0o755)
        return path

    def drm(self, device="npu", driver="RKNPU", names=("card1", "renderD129")):
        platform_dir = self.root / "sys/devices" / device
        platform_dir.mkdir(parents=True)
        (platform_dir / "driver").symlink_to("/sys/bus/platform/drivers/" + driver)
        for name in names:
            node = self.root / "sys/class/drm" / name
            node.mkdir(parents=True)
            (node / "device").symlink_to(platform_dir)
            self.gids["/dev/dri/" + name] = 73 if name.startswith("card") else 95

    def assets(self):
        self.put("usr/lib/librknnrt.so")
        for name in ("mobilenet_v1.rknn", "labels.txt"):
            self.put("staged/runtime/rknn/" + name)
        for name in ("ld.so", "ffmpeg"):
            self.put("staged/runtime/rkmpp/" + name, executable=True)
        (self.runtime / "rkmpp/lib").mkdir()

    def services(self):
        return profile.overlay(self.runtime, self.options, self.root)["services"]

    def test_exact_light_boundary_workers_and_small_swap(self):
        self.put("proc/meminfo", "MemTotal: 8388608 kB\nSwapTotal: 262144 kB\n")
        services = self.services()
        self.assertEqual(set(services), {"app", "indexer"})
        self.assertEqual(services["app"], services["indexer"])
        app = services["app"]
        self.assertEqual(set(app), {"environment"})
        env = app["environment"]
        self.assertEqual(env["NAS_AI_ARM_PROFILE"], "light")
        for name in ("TASK_WORKERS", "INDEX_WORKERS", "FACE_WORKERS", "CAPTION_UPGRADE_WORKERS",
                     "VISION_CONCURRENCY"):
            key = "NAS_AI_" + name
            self.assertEqual(env[key], f"${{{key}:-1}}")
        self.assertTrue(env["NAS_AI_MIN_FREE_SWAP_MB"].endswith(":-64}"))
        self.assertTrue(env["NAS_AI_INDEX_BATCH_SIZE"].endswith(":-40}"))
        self.assertTrue(env["NAS_AI_AUTO_INDEX_BATCH_SIZE"].endswith(":-25}"))

    def test_unknown_memory_is_light_and_large_memory_is_standard(self):
        env = self.services()["app"]["environment"]
        self.assertEqual(env["NAS_AI_ARM_PROFILE"], "light")
        self.assertTrue(env["NAS_AI_MIN_FREE_SWAP_MB"].endswith(":-0}"))
        self.put("proc/meminfo", "MemTotal: 16500000 kB\nSwapTotal: 4096000 kB\n")
        env = self.services()["app"]["environment"]
        self.assertEqual(env["NAS_AI_ARM_PROFILE"], "standard")
        self.assertTrue(env["NAS_AI_INDEX_WORKERS"].endswith(":-2}"))
        self.assertTrue(env["NAS_AI_MIN_FREE_SWAP_MB"].endswith(":-512}"))
        self.options["NAS_AI_ARM_PROFILE"] = "light"
        self.assertEqual(self.services()["app"]["environment"]["NAS_AI_ARM_PROFILE"], "light")

    def test_3588c_mixed_gpu_and_npu_hardware_only_on_app(self):
        self.put("proc/device-tree/compatible", "vendor,nas\0rockchip,rk3588c\0")
        self.assets()
        self.drm()
        self.drm("gpu", "panthor", ("card0", "renderD128"))
        services = self.services()
        app = services["app"]
        self.assertEqual(app["group_add"], ["73", "91", "95"])
        allowed = ["/dev/dri/card1", "/dev/dri/renderD129", "/dev/dma_heap/system",
                   "/dev/dma_heap/cma", "/dev/mpp_service"]
        self.assertCountEqual(app["devices"], [f"{d}:{d}:rw" for d in allowed])
        self.assertCountEqual(app["volumes"], ["/usr/lib/librknnrt.so:/opt/lib/librknnrt.so:ro",
                                               "./runtime/rknn:/opt/rknn:ro",
                                               "./runtime/rkmpp:/opt/rkmpp:ro"])
        self.assertNotIn(str(self.root), json.dumps(services))
        self.assertEqual(set(services["indexer"]), {"environment"})
        for key in ("NAS_AI_RKMPP", "NAS_AI_RKNN"):
            self.assertEqual(app["environment"][key], "auto")
            self.assertEqual(services["indexer"]["environment"][key], "off")

    def test_uevent_alone_and_device_numbers_follow_actual_driver(self):
        self.assets()
        self.drm(names=("card2", "renderD132"))
        self.drm("gpu", "mali", ("card1", "renderD129"))
        self.put("sys/devices/npu/uevent", "OF_COMPATIBLE_0=rockchip,rk3588-rknpu\n")
        self.options["NAS_AI_RKMPP"] = "off"
        app = self.services()["app"]
        self.assertEqual(len(app["devices"]), 3)
        self.assertIn("/dev/dri/renderD132:/dev/dri/renderD132:rw", app["devices"])
        self.assertIn("/dev/dri/card2:/dev/dri/card2:rw", app["devices"])
        self.assertNotIn("/dev/dri/card1", str(app))
        self.assertNotIn("/dev/mpp_service", str(app))

    def test_no_device_access_without_matching_platform_driver_and_assets(self):
        tree = self.put("proc/device-tree/compatible", "rockchip,rk3568\0")
        self.assets()
        self.drm()
        self.assertNotIn("devices", self.services()["app"])
        tree.write_text("rockchip,rk3588\0")
        self.uname.machine = "x86_64"
        self.assertNotIn("devices", self.services()["app"])
        self.uname.machine = "arm64"
        self.options["NAS_AI_RKNN"] = "off"
        self.options["NAS_AI_RKMPP"] = "off"
        self.assertNotIn("devices", self.services()["app"])
        self.options["NAS_AI_RKNN"] = "auto"
        (self.runtime / "rknn/labels.txt").unlink()
        self.assertNotIn("devices", self.services()["app"])
        self.put("staged/runtime/rknn/labels.txt")
        (self.root / "sys/devices/npu/driver").unlink()
        self.assertNotIn("devices", self.services()["app"])

    def test_each_accelerator_is_independent_and_rejects_non_devices(self):
        self.put("proc/device-tree/compatible", "rockchip,rk3588\0")
        self.assets()
        self.drm()
        self.gids.pop("/dev/dma_heap/cma")
        self.put("dev/dma_heap/cma")
        app = self.services()["app"]
        self.assertEqual(app["environment"]["NAS_AI_RKMPP"], "off")
        self.assertEqual(app["environment"]["NAS_AI_RKNN"], "auto")
        self.assertNotIn("/dev/mpp_service", str(app))
        self.gids["/dev/dma_heap/cma"] = 91
        self.gids.pop("/dev/dri/card1")
        app = self.services()["app"]
        self.assertNotIn("/dev/dri", str(app))
        self.assertEqual(app["environment"]["NAS_AI_RKMPP"], "auto")
        self.assertEqual(app["environment"]["NAS_AI_RKNN"], "off")
        (self.runtime / "rkmpp/ld.so").chmod(0o644)
        self.assertNotIn("devices", self.services()["app"])

    def test_partial_drm_pairs_and_untrusted_model_links_are_ignored(self):
        self.put("proc/device-tree/compatible", "rockchip,rk3588\0")
        self.assets()
        self.drm(names=("card1",))
        self.drm("other", names=("renderD129",))
        self.options["NAS_AI_RKMPP"] = "off"
        self.assertNotIn("devices", self.services()["app"])
        # Now one driver has both ends. A symlinked label must not activate
        # the mount because its external target is absent inside the container.
        render = self.root / "sys/class/drm/renderD129/device"
        render.unlink()
        render.symlink_to(self.root / "sys/devices/npu")
        self.assertIn("devices", self.services()["app"])
        labels = self.runtime / "rknn/labels.txt"
        labels.unlink()
        labels.symlink_to(self.put("outside.txt"))
        self.assertNotIn("devices", self.services()["app"])

    def test_cli_reads_only_switches_and_invalid_input_preserves_last_good_file(self):
        self.put(".env", 'NAS_AI_API_TOKEN=private-canary\nexport NAS_AI_RKNN="off" # inactive\n'
                         "NAS_AI_ARM_PROFILE=light\nNAS_AI_RKMPP=off\nNAS_AI_INDEX_WORKERS=7\n")
        cmd = [sys.executable, str(SCRIPT), "--runtime", "runtime", "--output", "runtime/arm-profile.json"]
        env = dict(os.environ, NAS_AI_ARM_PROFILE="standard", NAS_AI_RKNN="off", NAS_AI_RKMPP="off")
        result = subprocess.run(cmd, check=True, text=True, capture_output=True, cwd=self.root, env=env)
        output = self.root / "runtime/arm-profile.json"
        data = output.read_text()
        self.assertEqual(json.loads(result.stdout)["profile"], "standard")
        self.assertNotIn("private-canary", data + result.stdout + result.stderr)
        self.assertIn("NAS_AI_INDEX_WORKERS:-2", data)
        env["NAS_AI_ARM_PROFILE"] = "invalid"
        failed = subprocess.run(cmd, text=True, capture_output=True, cwd=self.root, env=env)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(output.read_text(), data)
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(profile.switches(self.root / ".env"),
                             {"NAS_AI_ARM_PROFILE": "light", "NAS_AI_RKNN": "off", "NAS_AI_RKMPP": "off"})


if __name__ == "__main__":
    unittest.main()
