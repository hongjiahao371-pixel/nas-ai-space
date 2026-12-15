import importlib.machinery
import importlib.util
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

adapter = Path(__file__).resolve().parents[1] / "integrations/nikon-camera-proxy/decode"
loader = importlib.machinery.SourceFileLoader("nikon_camera_proxy", str(adapter))
spec = importlib.util.spec_from_loader(loader.name, loader)
nikon = importlib.util.module_from_spec(spec)
loader.exec_module(nikon)


class NikonCameraProxyTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.raw = self.root / "original.NEV"
        self.raw.write_bytes(b"test original")
        self.camera = self.root / "camera.MP4"
        self.camera.write_bytes(b"test camera")
        self.store = self.root / "registered"
        self.tags = {"creation_time": "2023-03-22T10:33:06Z", "timecode": "05:00:00;00"}
        self.video = {"r_frame_rate": "60000/1001", "nb_frames": "279", "duration": "4.654650"}

    def test_requires_finite_rate_count_and_consistent_duration(self):
        self.assertEqual(nikon.recording(self.tags, self.video)[3], 279)
        for key, value in (("duration", "4.68"), ("duration", ""), ("nb_frames", "N/A"),
                           ("r_frame_rate", "0/0"), ("nb_frames", 0)):
            with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                nikon.recording(self.tags, dict(self.video, **{key: value}))

    def test_rejects_mismatched_recording_clocks_and_non_nikon_proxy(self):
        original = dict(self.tags, major_brand="niko"), dict(self.video, codec_tag_string="NRAW"), []
        camera = dict(self.tags, compatible_brands="mp42niko")
        picture = dict(self.video, codec_name="h264", width=1920, height=1080)
        for changed in ({"timecode": "01:00:00;00"}, {"creation_time": "different"},
                        {"creation_time": ""}, {"compatible_brands": "xniko123"}):
            with self.subTest(changed=changed), patch.object(nikon, "probe", side_effect=[
                original, (dict(camera, **changed), picture, []),
            ]), self.assertRaises(ValueError):
                nikon.register(self.raw, self.camera, self.store)
        self.assertFalse(self.store.exists())

    def test_lookup_matches_raw_bytes_after_rename_and_keeps_existing_outputs(self):
        self.store.mkdir()
        expected = self.store / (nikon.sha256(self.raw) + ".mov")
        expected.write_bytes(b"registered preview")
        renamed = self.raw.rename(self.root / "new-name.nev")
        destination = self.root / "delivery.mov"
        nikon.prepare(renamed, destination, self.store)
        self.assertEqual(destination.read_bytes(), expected.read_bytes())
        destination.write_bytes(b"existing output")
        with self.assertRaises(FileExistsError):
            nikon.prepare(renamed, destination, self.store)
        self.assertEqual(destination.read_bytes(), b"existing output")
        renamed.write_bytes(b"different clip with same name")
        with self.assertRaisesRegex(ValueError, "尚未登记"):
            nikon.prepare(renamed, self.root / "other.mov", self.store)
        self.assertFalse((self.root / "other.mov").exists())

    def test_missing_registry_and_symlink_are_rejected(self):
        dest = self.root / "out.mov"
        with self.assertRaises(ValueError):
            nikon.prepare(self.raw, dest, self.store)
        self.store.mkdir()
        (self.store / (nikon.sha256(self.raw) + ".mov")).symlink_to(self.camera)
        with self.assertRaises(ValueError):
            nikon.prepare(self.raw, dest, self.store)
        self.assertFalse(dest.exists())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_registration_keeps_original_audio_and_detects_existing_pair_conflict(self):
        # Generated MOV inputs exercise remux, decode and registry semantics.
        # Only the camera-specific identity fields are supplied by the fixture.
        def ffmpeg(*args):
            return subprocess.check_output(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *args])

        ffmpeg("-f", "lavfi", "-i", "color=blue:s=1920x1080:r=25:d=0.2",
               "-c:v", "libx264", "-preset", "ultrafast", str(self.camera))
        ffmpeg("-f", "lavfi", "-i", "sine=frequency=450:duration=0.2",
               "-f", "lavfi", "-i", "sine=frequency=1300:duration=0.2",
               "-map", "0:a", "-map", "1:a", "-c:a", "pcm_s16le", "-f", "mov", str(self.raw))
        self.tags["timecode"] = "05:00:00:00"
        camera_tags, video, _ = nikon.probe(self.camera)
        original = (dict(self.tags, major_brand="niko"), dict(video, codec_tag_string="NRAW"), [{}, {}])
        camera = (dict(camera_tags, **self.tags, compatible_brands="mp42niko"), video, [])
        with patch.object(nikon, "probe", side_effect=[original, camera] * 3):
            target = nikon.register(self.raw, self.camera, self.store)
            first = target.read_bytes()
            self.assertEqual(target, nikon.register(self.raw, self.camera, self.store))
            self.assertEqual(first, target.read_bytes())
            for track in ("0:a:0", "0:a:1"):
                def audio_hash(source):
                    return ffmpeg("-i", str(source), "-map", track, "-c:a", "copy",
                                  "-f", "hash", "-")
                self.assertEqual(audio_hash(self.raw), audio_hash(target))
            target.write_bytes(b"older entry")
            with self.assertRaisesRegex(ValueError, "已有"):
                nikon.register(self.raw, self.camera, self.store)
            self.assertEqual(target.read_bytes(), b"older entry")

    def test_native_rejects_non_nikon_and_unexpected_timing(self):
        decoder = self.root / "nikon-ffmpeg"
        decoder.touch()
        tags = dict(self.tags, major_brand="niko")
        video = dict(self.video, width=8268, height=4652, codec_tag_string="NRAW",
                     avg_frame_rate="60000/1001")
        for attrs, track in [(self.tags, video), (tags, dict(video, width=30000)),
                             (tags, dict(video, avg_frame_rate="25/1"))]:
            with patch.object(nikon, "probe", return_value=(attrs, track, [])), self.assertRaises(ValueError):
                nikon.prepare(self.raw, self.root / "out.mov", self.store)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_native_preserves_audio_and_rejects_partial_decode(self):
        # A stand-in emitting known YUV frames exercises the pipe, not TICO decoding.
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "sine=frequency=500:duration=0.2", "-c:a", "pcm_s16le", "-f", "mov",
                        str(self.raw)], check=True)
        decoder = self.root / "nikon-ffmpeg"
        tags = dict(self.tags, major_brand="niko", timecode="05:00:00:00")
        track = dict(width=256, height=180, codec_tag_string="NRAW", r_frame_rate="25/1",
                     avg_frame_rate="25/1", nb_frames="5", duration="0.2")
        probe = nikon.probe
        def inspect(path):
            return (tags, track, [{}]) if path == self.raw else probe(path)
        output = self.root / "out.mov"
        with patch.object(nikon, "probe", side_effect=inspect):
            for count in [4, 5]:
                decoder.write_text("#!/usr/bin/env python3\nimport sys\nsys.stdout.buffer.write(bytes([128])*"
                                   + str(128 * 90 * 3 // 2 * count) + ")\n")
                decoder.chmod(0o700)
                if count == 4:
                    with self.assertRaises(ValueError):
                        nikon.prepare(self.raw, output, self.store)
                    self.assertFalse(output.exists())
                else:
                    nikon.prepare(self.raw, output, self.store)
        meta, picture, tracks = probe(output)
        self.assertEqual((meta["timecode"], int(picture["nb_frames"]), len(tracks)), ("05:00:00:00",5,1))
        def audio(path):
            return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path),
                                            "-map", "0:a", "-c", "copy", "-f", "hash", "-"])
        self.assertEqual(audio(output), audio(self.raw))
