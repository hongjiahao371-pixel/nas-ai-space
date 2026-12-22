from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree as ET

from app.services.review_interchange import export_review_markers
from app.static.editor_link import check_timelines


class EditorPreflightTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.source = self.base / "素材 #100% & 1.mov"
        self.source.write_bytes(b"local")

    def export(self, rate=25, code="01:00:59:00", *, origin=None):
        row = dict(title="审阅", file_name=self.source.name, version_number=1, asset_id=5,
                   version_id=6, kind="video", duration=3, frame_rate=rate, audio_codec="pcm_s16le",
                   audio_streams=[dict(channels=2, layout="stereo", sample_rate=48000, offset=0.12)],
                   source_timecode=origin or code, time_start=1, time_end=2, author="甲", body="改这里")
        rows = [row, row | dict(time_end=1.5, body="乙" * 2020), row | dict(time_start=1.7, time_end=None)]
        files = []
        for fmt in ("premiere", "fcpxml", "edl"):
            data, name, _ = export_review_markers(rows, fmt, code, ";" in code)
            path = self.base / name
            path.write_bytes(data)
            files.append(path)
        return files

    def test_group_ranges_and_midnight_wrap_across_formats(self):
        for rate, code in ((25, "23:59:59:00"), (29.97, "01:00:59;00"), (59.94, "23:59:59;00")):
            with self.subTest(code=code):
                xml, fcp, edl = self.export(rate, code)
                results = check_timelines([edl, xml, fcp])
                self.assertEqual(len(results[".edl"].markers), 2)
                self.assertEqual(len(results[".xml"].markers), 3)
                self.assertEqual(len(results[".fcpxml"].markers), 3)
                self.assertEqual(check_timelines([edl], str(rate))[".edl"], results[".edl"])

    def test_explicit_original_and_encoded_paths(self):
        xml, fcp, _ = self.export()
        with self.assertRaisesRegex(ValueError, "原片不存在"):
            check_timelines([xml, fcp], media=self.source)
        for path in (xml, fcp):
            path.write_text(path.read_text().replace("file://localhost/", self.base.as_uri() + "/"))
        check_timelines([xml, fcp], media=self.source)
        self.source.unlink()
        with self.assertRaisesRegex(ValueError, "原片不存在"):
            check_timelines([xml, fcp], media=self.source)

    def test_fcp_source_and_sequence_are_separate_clocks(self):
        files = self.export(29.97, "01:00:59;00", origin="10:00:00:00")
        result = check_timelines(files)[".fcpxml"]
        self.assertNotEqual(result.start, result.source)
        self.assertEqual(result.markers[0][0], result.start + 30)

    def test_edl_requires_rate_and_rejects_dropped_frames_or_wrong_length(self):
        _, _, edl = self.export(29.97, "01:00:59;00")
        with self.assertRaisesRegex(ValueError, "--fps"):
            check_timelines([edl])
        with self.assertRaisesRegex(ValueError, "丢帧"):
            check_timelines([edl], "25")
        text = edl.read_text()
        for bad in (text.replace("01:01:00;02", "01:01:00;01"), text.replace("|D:30", "|D:29"),
                    text.replace("01:01:00;02", "01:01:00;05", 1), text.split(" |C:")[0]):
            self.assertNotEqual(text, bad)
            edl.write_text(bad)
            with self.assertRaises(ValueError):
                check_timelines([edl], "30000/1001")

    def test_invalid_references_and_positions(self):
        xml, fcp, _ = self.export()
        for path, target, key, value in (
            (xml, ".//timecode/frame", None, "1"),
            (xml, ".//marker/out", None, "101"),
            (xml, ".//linkclipref", None, "deleted"),
            (xml, ".//pathurl", None, "file://remote/scene.mov"),
            (fcp, ".//asset-clip", "ref", "r999"),
            (fcp, ".//media-rep", "src", "file://localhost/%2E%2E/scene.mov"),
            (fcp, ".//marker", "start", "1/30s"),
        ):
            with self.subTest(target=target):
                data = path.read_bytes()
                tree = ET.parse(path)
                node = tree.find(target)
                if key:
                    node.set(key, value)
                else:
                    node.text = value
                tree.write(path, encoding="utf-8")
                with self.assertRaises(ValueError):
                    check_timelines([path])
                path.write_bytes(data)

    def test_individually_valid_but_misaligned_exports_fail_together(self):
        xml, fcp, edl = self.export()
        edl.write_text(edl.read_text().replace("01:01:00:00", "01:01:00:01").replace("01:01:01:00", "01:01:01:01"))
        check_timelines([edl], "25")
        with self.assertRaisesRegex(ValueError, "标记位置"):
            check_timelines([fcp, edl])
        tree = ET.parse(xml)
        tree.find(".//marker/in").text = "26"
        tree.write(xml, encoding="utf-8")
        check_timelines([xml])
        with self.assertRaisesRegex(ValueError, "标记位置"):
            check_timelines([xml, fcp])

    def test_entity_declarations_and_ambiguous_input_rejected(self):
        xml, _, _ = self.export()
        with self.assertRaisesRegex(ValueError, "同一时间线"):
            check_timelines([xml, xml])
        xml.write_text('<!DOCTYPE xmeml [<!ENTITY a "test">]><xmeml>&a;</xmeml>')
        with self.assertRaisesRegex(ValueError, "实体声明"):
            check_timelines([xml])
