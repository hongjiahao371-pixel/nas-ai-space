import importlib.machinery
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / "integrations/canon-raw-preview/decode"
loader = importlib.machinery.SourceFileLoader("canon_raw_preview", str(path))
spec = importlib.util.spec_from_loader(loader.name, loader)
canon = importlib.util.module_from_spec(spec)
loader.exec_module(canon)


class CanonRawPreviewTests(unittest.TestCase):
    def setUp(self):
        self.tags = {"major_brand": "crx ", "timecode": "00:02:05:19"}
        self.video = {"codec_tag_string": "CRAW", "width": 4096, "height": 2160,
                      "nb_frames": "852", "r_frame_rate": "25/1", "duration": "34.080000"}

    def test_recording_checks_format_timing_and_geometry(self):
        self.assertEqual(canon.recording(self.tags, self.video), (25, 852, (4096, 2160)))
        for update in ({"codec_tag_string": "jpeg"}, {"duration": "34.12"}, {"width": 0},
                       {"height": 33}, {"side_data_list": [{"rotation": 90}]}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                canon.recording(self.tags, dict(self.video, **update))

    def test_preserves_every_pixel_byte_including_whitespace(self):
        pixels = bytes((0, 32, 35, 10, 255, 0)) * 8
        with patch.object(canon.subprocess, "check_output", return_value=b"P6\n4 4\n255\n" + pixels):
            frame, size = canon.read_frame(Path("camera.CRM"), 3, (4, 4))
        self.assertEqual(bytes(frame), pixels)
        self.assertEqual(size, (4, 4))

    def test_rejects_missing_frame_overscan_or_truncated_data(self):
        for ppm in (b"", b"P6\n2 2\n255\n" + bytes(12), b"P6\n4 4\n255\n" + bytes(47)):
            with self.subTest(bytes=len(ppm)), patch.object(canon.subprocess, "check_output",
                                                            return_value=ppm), self.assertRaises(ValueError):
                canon.read_frame(Path("camera.CRM"), 4, (4, 4))

    def test_decoder_must_recognize_every_raw_frame(self):
        with TemporaryDirectory() as directory:
            raw = Path(directory) / "x.CRM"
            output = Path(directory) / "preview.mov"
            raw.write_bytes(b"test")
            with patch.object(canon, "probe", return_value=(self.tags, self.video, [])), \
                    patch.object(canon.subprocess, "check_output", return_value="Number of raw images: 1\n"), \
                    self.assertRaisesRegex(ValueError, "RAW 帧数"):
                canon.decode(raw, output)
            self.assertFalse(output.exists())
