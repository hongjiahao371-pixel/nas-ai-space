import os
from pathlib import Path
import tempfile
import unittest
import zlib

from PIL import Image
from app.services.multimodal import MultimodalService
from app.services.png_prefix import search_png_prefix, _chunk


class PrefixTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / 'original.png'
        self.target = Path(tmp.name) / 'small.png'
        self.raw = b''.join(b'\0' + os.urandom(300) for _ in range(400))
        self.header = b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', b'\0\0\0d\0\0\x01\x90\x08\x02\0\0\0')
        self.data = zlib.compress(self.raw)
        self.damaged = self.header + _chunk(b'IDAT', self.data[:116000]) + _chunk(b'IDAT', self.data[116000:])[:-800]
        self.source.write_bytes(self.damaged)

    def test_exact_prefix_and_no_mutation(self):
        rows, height = search_png_prefix(self.source, self.target)
        self.assertTrue(360 <= rows < height == 400)
        with Image.open(self.target) as image:
            self.assertEqual(image.tobytes(), b''.join(self.raw[i+1:i+301] for i in range(0, rows*301, 301)))
        self.assertEqual(self.source.read_bytes(), self.damaged)
        self.assertIsNone(search_png_prefix(self.source, self.source))

    def test_index_warning_and_strict_original(self):
        service = object.__new__(MultimodalService)
        inputs = list(service.media_inputs({'kind':'image'}, self.source, self.target.parent))
        self.assertEqual(len(inputs), 2)
        self.assertIn('image_url', inputs[0][0]['content'][0])
        self.assertIsNone(inputs[1][0])
        self.assertIn('/400', inputs[1][1])
        with self.assertRaises((OSError, ValueError)):
            service.image_input(self.source)

    def test_reject_bad_crc_small_prefix_apng_and_overflow(self):
        altered = bytearray(self.damaged)
        altered[80] ^= 1
        for blob in [altered, self.header + _chunk(b'IDAT', self.data[:4000]),
                     self.header + _chunk(b'acTL', b'') + self.damaged[len(self.header):],
                     self.header + _chunk(b'IDAT', zlib.compress(self.raw + b'X')),
                     self.header + _chunk(b'IDAT', self.data) + _chunk(b'IEND', b'')]:
            self.source.write_bytes(blob)
            self.assertIsNone(search_png_prefix(self.source, self.target))
            self.assertFalse(self.target.exists())
