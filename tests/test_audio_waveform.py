import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app.services import audio_waveform as waveform


class WaveformTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.source = Path(tmp) / "take.wav"
        self.source.write_bytes(b"audio")
        self.addCleanup(waveform._decode.cache_clear)

    def test_cached_only_for_same_revision(self):
        with patch.object(waveform.subprocess, "check_output", side_effect=[
                b"5", b"lavfi.astats.Overall.Peak_level=-inf\nlavfi.astats.Overall.Peak_level=0",
                b"1", b"lavfi.astats.Overall.Peak_level=-40"]) as run:
            for _ in range(2):
                self.assertEqual(waveform.peaks(self.source), [0, 255])
            self.assertEqual(run.call_count, 2)
            self.source.write_bytes(b"new audio")
            self.assertEqual(waveform.peaks(self.source), [26])
            self.source.unlink()
            with self.assertRaises(HTTPException) as raised:
                waveform.peaks(self.source)
            self.assertEqual(raised.exception.status_code, 404)

    def test_reject_invalid_durations_before_decoding(self):
        with patch.object(waveform.subprocess, "check_output", side_effect=[b"nan", b"0", b"14401"]) as run:
            for _ in range(3):
                with self.assertRaises(HTTPException) as raised:
                    waveform.peaks(self.source)
                self.assertEqual(raised.exception.status_code, 415)
            self.assertEqual(run.call_count, 3)

    def test_limit_simultaneous_decodes(self):
        with waveform._SLOTS, waveform._SLOTS, self.assertRaises(HTTPException) as raised:
            waveform.peaks(self.source)
        self.assertEqual(raised.exception.status_code, 429)
