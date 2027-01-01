"""Store speech backend tests. All audio is generated locally."""
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave

import numpy as np

from upk.store import local_audio


def stereo_wav(seconds=1):
    out = io.BytesIO()
    with wave.open(out, "wb") as stream:
        stream.setnchannels(2)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        phase = np.arange(seconds * 16000, dtype=np.float64) * np.pi / 8000
        channels = np.stack([16384 * np.sin(phase * 440), 8192 * np.sin(phase * 880)], axis=1)
        stream.writeframes(channels.astype("<i2").tobytes())
    return out.getvalue()


class AudioFeatures(unittest.TestCase):
    def test_pad_trim_and_axis_handling(self):
        features = np.array([[1, 2], [3, 4]], dtype=np.float32)
        self.assertIs(local_audio.pad_or_trim(features, 2), features)
        padded = local_audio.pad_or_trim(features)
        self.assertEqual(padded.shape, (2, 3000))
        self.assertEqual(padded.dtype, features.dtype)
        np.testing.assert_array_equal(padded[:, :2], features)
        self.assertFalse(padded[:, 2:].any())
        np.testing.assert_array_equal(local_audio.pad_or_trim(features, 1, axis=0), [[1, 2]])
        np.testing.assert_array_equal(local_audio.pad_or_trim(features, 3, axis=-2), [[1, 2], [3, 4], [0, 0]])
        self.assertEqual(local_audio.pad_or_trim(features, 0).shape, (2, 0))
        with self.assertRaises(ValueError):
            local_audio.pad_or_trim(features, -1)

    def test_invalid_input_fails_before_launch(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(subprocess, "run") as run:
            root = Path(tmp)
            filename = root / "voice.wav"
            filename.write_bytes(stereo_wav())
            link = root / "alias.wav"
            link.symlink_to(filename)
            with self.assertRaises(OSError):
                local_audio.decode_audio(link)
            with self.assertRaises(ValueError):
                local_audio.decode_audio("/dev/null")
            with self.assertRaises(ValueError):
                local_audio.decode_audio(filename, sampling_rate=0)
            with patch.object(local_audio, "_INPUT_LIMIT", 100):
                for src in (filename, io.BytesIO(filename.read_bytes())):
                    with self.assertRaises(ValueError):
                        local_audio.decode_audio(src)
            run.assert_not_called()

    def test_timeout_is_explicit_and_process_uses_no_user_path(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(subprocess, "run") as run:
            path = Path(tmp) / "- 音频.wav"
            path.write_bytes(stereo_wav())
            run.side_effect = subprocess.TimeoutExpired("ffmpeg", 300)
            with self.assertRaisesRegex(ValueError, "timed out"):
                local_audio.decode_audio(path)
            command = run.call_args.args[0]
            self.assertEqual(command[0], "/usr/bin/ffmpeg")
            self.assertEqual(command[command.index("-protocol_whitelist") + 1], "pipe")
            self.assertEqual(command[command.index("-i") + 1], "pipe:0")
            self.assertNotIn(str(path), command)
            self.assertTrue(run.call_args.kwargs["stdin"].closed)
            self.assertTrue(run.call_args.kwargs["stdout"].closed)


@unittest.skipUnless(shutil.which("ffmpeg"), "requires system FFmpeg")
class DecodeAudio(unittest.TestCase):
    def setUp(self):
        self.ffmpeg = shutil.which("ffmpeg")
        self.enterContext(patch.object(local_audio, "_FFMPEG", self.ffmpeg))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.original = self.root / " 现场录音.wav"
        self.wave = stereo_wav()
        self.original.write_bytes(self.wave)

    def test_channel_order_samples_and_precision(self):
        source = io.BytesIO(self.wave)
        left, right = local_audio.decode_audio(source, split_stereo=True)
        self.assertFalse(source.closed)
        self.assertEqual((left.shape, right.shape), ((16000,), (16000,)))
        self.assertEqual(left.dtype, np.float32)
        self.assertEqual(right.dtype, np.float32)
        self.assertAlmostEqual(float(left.max()), 0.5, places=4)
        self.assertAlmostEqual(float(right.max()), 0.25, places=4)
        self.assertEqual(np.argmax(abs(np.fft.rfft(left))), 440)
        self.assertEqual(np.argmax(abs(np.fft.rfft(right))), 880)
        mono = local_audio.decode_audio(self.original, sampling_rate=8000)
        self.assertEqual(mono.shape, (8000,))
        self.assertEqual(mono.dtype, np.float32)
        self.assertEqual(np.argmax(abs(np.fft.rfft(mono))), 440)
        self.assertEqual(self.original.read_bytes(), self.wave)

    def test_indexer_mp3_from_temporary_path(self):
        from app.services.extractors import _extract_audio

        compressed = self.root / "audio.mp3"
        _extract_audio(self.original, compressed)
        samples = local_audio.decode_audio(str(compressed))
        self.assertEqual(samples.dtype, np.float32)
        self.assertAlmostEqual(len(samples) / 16000, 1.0, delta=0.08)
        hz = np.argmax(abs(np.fft.rfft(samples))) * 16000 / len(samples)
        self.assertAlmostEqual(hz, 440, delta=1)

    def test_no_partial_transcription_when_memory_limit_hit(self):
        with patch.object(local_audio, "_PCM_LIMIT", 32 * 1024):
            with self.assertRaisesRegex(ValueError, "memory budget"):
                local_audio.decode_audio(self.original)

    def test_reject_empty_invalid_and_playlist_inputs(self):
        for body in (b"", b"bad audio", b"#EXTM3U\n" + self.original.as_uri().encode(),
                     b"ffconcat version 1.0\nfile '" + str(self.original).encode() + b"'\n"):
            with self.subTest(body=body[:12]), self.assertRaises(ValueError):
                local_audio.decode_audio(io.BytesIO(body))
