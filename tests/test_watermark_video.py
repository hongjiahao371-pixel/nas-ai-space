import json
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from app.services.proxy import low_bitrate_path
from app.services.share_watermarks import WatermarkCopy, render_watermark


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and FFprobe required")
class WatermarkVideoTests(unittest.TestCase):
    def test_protected_portrait_and_stream_respect_480p(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=540x960:r=10:d=0.3",
                "-f", "lavfi", "-i", "sine=duration=0.3", "-threads", "2", "-c:v", "libx264", "-c:a", "aac",
                str(source),
            ], check=True)
            output = root / "protected.mp4"
            copy = WatermarkCopy(source=source, destination=output, kind="video", text="REVIEW",
                                 key="test", logo="", position="tl", scale=55, resolution="480p")
            from app.services import share_watermarks
            start = Barrier(2)

            def prepare():
                start.wait(timeout=10)
                render_watermark(copy)

            with patch.object(share_watermarks, "_render_watermark", wraps=share_watermarks._render_watermark) as render:
                with ThreadPoolExecutor(max_workers=2) as workers:
                    tasks = [workers.submit(prepare) for _ in range(2)]
                    for task in tasks:
                        task.result(timeout=60)
                render.assert_called_once()
                self.assertEqual(render.call_args.args[0], copy)
            self.assertFalse(low_bitrate_path(output, "720p").exists())
            for file in [output, low_bitrate_path(output, "480p")]:
                with self.subTest(file=file.name):
                    streams = json.loads(subprocess.check_output([
                        "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(file),
                    ]))["streams"]
                    self.assertEqual((streams[0]["width"], streams[0]["height"]), (480, 854))
                    self.assertEqual(streams[0]["sample_aspect_ratio"], "1:1")
                    self.assertEqual(streams[1]["codec_name"], "aac")
                    frame = subprocess.check_output([
                        "ffmpeg", "-v", "error", "-i", str(file), "-frames:v", "1", "-f", "rawvideo",
                        "-pix_fmt", "gray", "-",
                    ])
                    self.assertLess(frame[14 * 480 + 14], 150)
                    self.assertGreater(frame[-1], 225)
