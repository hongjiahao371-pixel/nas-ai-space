import itertools
import struct
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app.services.lut_card import render_lut_card


def charts():
    # Cube/Look iterate red fastest; 3DL iterates blue fastest.
    rgb = [(r, g, b) for b, g, r in itertools.product((1, 0), repeat=3)]
    text = "\n".join(" ".join(map(str, row)) for row in rgb)
    binary = b"".join(struct.pack("<3f", *row) for row in rgb)
    rgb3dl = itertools.product(
        (round(4095 * (1 - i / 16)) for i in range(17)), repeat=3
    )
    return {
        "invert.cube": "LUT_3D_SIZE 2\n" + text + "\n",
        "invert.lut": "LUT_1D_SIZE 2\n1 1 1\n0 0 0\n",
        "invert.look": f"<look><LUT><size>2</size><data>{binary.hex()}</data></LUT></look>",
        "invert.3dl": "3DMESH\nMesh 4 12\n"
        + " ".join(str(round(1023 * i / 16)) for i in range(17))
        + "\n"
        + "\n".join(" ".join(map(str, row)) for row in rgb3dl)
        + "\n",
        "identity.cube": "LUT_1D_SIZE 2\n0 0 0\n1 1 1\n",
    }


class LutAssetPreviewTests(unittest.TestCase):
    def test_real_reference_and_output_colors_for_all_four_formats(self):
        with tempfile.TemporaryDirectory(prefix="LUT 中文 ' ") as directory:
            for name, data in charts().items():
                with self.subTest(name=name):
                    path = Path(directory) / name
                    path.write_text(data)
                    out = path.with_suffix(".jpg")
                    render_lut_card(path, out, 1600)
                    with Image.open(out) as im:
                        self.assertEqual((im.format, im.size), ("JPEG", (984, 276)))
                        left = im.getpixel((48, 224))
                        right = im.getpixel((536, 224))
                        self.assertLess(
                            max(abs(a - b) for a, b in zip(left, (209, 151, 124))), 5
                        )
                        expected = (
                            left
                            if name.startswith("identity")
                            else tuple(255 - v for v in left)
                        )
                        self.assertLess(
                            max(abs(a - b) for a, b in zip(right, expected)), 7
                        )
                    self.assertEqual(path.read_text(), data)

    def test_invalid_table_keeps_last_preview_and_never_replaces_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.cube"
            path.write_bytes(b"LUT_3D_SIZE 2\n1 0 0\n")
            out = path.with_suffix(".jpg")
            out.write_bytes(b"existing")
            with self.assertRaises(ValueError):
                render_lut_card(path, out, 800)
            self.assertEqual(out.read_bytes(), b"existing")
            with self.assertRaises(ValueError):
                render_lut_card(path, path, 800)
            self.assertEqual(list(Path(directory).glob(".lut-*")), [])
