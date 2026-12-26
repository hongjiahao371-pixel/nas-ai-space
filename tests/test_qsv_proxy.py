"""Test QSV host frames, Intel encoding modes and software recovery."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class IntelVideoTests(unittest.TestCase):
    def setUp(self):
        from app.services import hardware, proxy
        self.proxy = proxy
        self.source = Path("input.mp4")
        self.output = Path("output.mp4")
        inventory = SimpleNamespace(plan=SimpleNamespace(media_backend="qsv"))
        for obj, attr, result in ((hardware, "detect_hardware", inventory),
                                  (proxy, "detect_hardware", inventory),
                                  (proxy.rockchip, "available", False)):
            mock = patch.object(obj, attr, return_value=result)
            self.addCleanup(mock.stop)
            mock.start()

    def test_qsv_downloads_host_frames_and_selects_vdenc(self):
        with patch.object(self.proxy, "_run") as run:
            self.proxy._encode_video(self.source, self.output, True)
        run.assert_called_once()
        cmd = run.call_args.args[0]
        i = cmd.index("-hwaccel_output_format")
        self.assertLess(i, cmd.index("-i"))
        self.assertEqual(cmd[i + 1], "nv12")
        for flag, value in (("-c:v", "h264_qsv"), ("-pix_fmt", "nv12"),
                            ("-low_power", "1"), ("-b:v", "4400k"), ("-c:a", "aac")):
            self.assertEqual(cmd[cmd.index(flag) + 1], value)
        self.assertNotIn("-global_quality", cmd)

    def test_older_intel_can_retry_classic_qsv(self):
        with patch.object(self.proxy, "_run", side_effect=[RuntimeError("no VDEnc"), None]) as run:
            self.proxy._encode_video(self.source, self.output, True)
        self.assertEqual(run.call_count, 2)
        cmd = run.call_args.args[0]
        self.assertIn("h264_qsv", cmd)
        self.assertIn("-global_quality", cmd)
        self.assertNotIn("-low_power", cmd)

    def test_software_retry_has_no_device_flags(self):
        with patch.object(self.proxy, "_run", side_effect=[RuntimeError(), RuntimeError(), None]) as run:
            self.proxy._render_video_proxy(None, self.source, self.output, lambda: False)
        self.assertEqual(run.call_count, 3)
        cmd = run.call_args.args[0]
        self.assertIn("libx264", cmd)
        self.assertIn("yuv420p", cmd)
        self.assertNotIn("-hwaccel", cmd)
        self.assertNotIn("-low_power", cmd)
        self.assertIn(str(self.source), cmd)
