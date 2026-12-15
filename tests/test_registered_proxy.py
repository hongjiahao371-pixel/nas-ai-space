import shutil
from pathlib import Path
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class RegisteredPreviewTests(unittest.TestCase):
    def test_explicit_registration_timing_and_digest(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tool = root / "decode"
            shutil.copy(Path(__file__).parents[1] / "integrations/review-proxy/decode", tool)
            tool.chmod(0o700)
            raw, mov, output = root / "demo.R3D", root / "review.mp4", root / "out.mov"
            raw.write_bytes(b"sample original")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=128x96:r=25",
                            "-frames:v", "12", "-c:v", "libx264", str(mov)], check=True)

            def run(*args):
                return subprocess.run([str(tool), *map(str, args)], capture_output=True, timeout=30).returncode
            self.assertNotEqual(run(raw, output), 0)
            self.assertNotEqual(run("--register","--fps",24,"--frames",12,raw,mov),0)
            self.assertNotEqual(run("--register","--fps",25,"--frames",11,raw,mov),0)
            self.assertEqual(run("--register","--fps",25,"--frames",12,raw,mov),0)
            self.assertNotEqual(run("--register","--fps",25,"--frames",12,raw,mov),0)
            self.assertEqual(run(raw,output),0)
            self.assertNotEqual(run(raw,output),0)
            raw.write_bytes(b"unrelated")
            self.assertNotEqual(run(raw,root/"other.mov"),0)
            raw.write_bytes(b"sample original")
            stored = next((root/"registered").glob("*/review.mov"))
            stored.write_bytes(b"corrupt")
            self.assertNotEqual(run(raw,root/"other.mov"),0)
            self.assertFalse((root/"other.mov").exists())
