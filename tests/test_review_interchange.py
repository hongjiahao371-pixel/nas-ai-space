import io
import json
import unittest
import zipfile
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree as ET

from app.services.review_interchange import export_review_markers


class ReviewInterchangeTests(unittest.TestCase):
    def test_project_relink_uses_export_local_references_and_keeps_normal_downloads(self):
        a = self.row() | dict(source_file_id=123456, source_bytes=77, file_name="scene.mov")
        b = a | dict(version_id=2, version_number=2)
        c = b | dict(source_file_id=234567, version_id=3, version_number=3)
        for format in ("premiere", "fcpxml"):
            default, _, _ = export_review_markers([a, b, c], format, "00:00:00:00", False)
            bundle, _, mime = export_review_markers([a, b, c], format, "00:00:00:00", False, media_manifest=True)
            self.assertEqual(mime, "application/zip")
            with zipfile.ZipFile(io.BytesIO(bundle)) as z, zipfile.ZipFile(io.BytesIO(default)) as original:
                rows = json.loads(z.read("media.json"))
                self.assertEqual([row["source"] for row in rows], [1, 1, 2])
                self.assertEqual([row["entry"] for row in rows], original.namelist())
                self.assertNotIn("media.json", original.namelist())
                for row in rows:
                    self.assertEqual(set(row), {"entry", "source", "name", "size", "title", "version"})
                    self.assertEqual((row["size"], row["name"]), (77, "scene.mov"))
                    self.assertEqual(z.read(row["entry"]), original.read(row["entry"]))

    def test_relink_skips_gaps_and_untimed_premiere_notes(self):
        clip = self.row()
        gap = clip | dict(version_id=None, version_number=None, kind=None, file_name=None, time_start=None)
        for format, count in (("premiere", 2), ("fcpxml", 3)):
            bundle, _, _ = export_review_markers([gap, clip], format, "00:00:00:00", False, media_manifest=True)
            with zipfile.ZipFile(io.BytesIO(bundle)) as z:
                self.assertEqual(len(z.namelist()), count)
                self.assertEqual(len(json.loads(z.read("media.json"))), 1)

    def row(self, **changes):
        return dict(title='样片 & "版本"', file_name='sample 25.mov', version_number=1,
                    kind='video', version_id=1, asset_id=2, duration=90, frame_rate=25,
                    width=1280, height=720, source_timecode='00:10:00:00', audio_codec='pcm_s16le',
                    audio_streams=[{'channels': 1, 'sample_rate': 48000, 'layout': 'mono'}],
                    time_start=2, time_end=3, visibility='team', author='客户', body='修改 <这里>\x00', **changes)

    def test_fcpxml_real_timeline_and_frame_aligned_markers(self):
        row=self.row()
        data,name,mime=export_review_markers([row], 'fcpxml', '01:00:00:00', False)
        root=ET.fromstring(data);sequence=root.find('.//sequence');clip=root.find('.//asset-clip')
        self.assertEqual(mime,'application/xml');self.assertTrue(name.endswith('.fcpxml'))
        self.assertEqual(sequence.attrib,{'format':'r1','duration':'90s','tcStart':'3600s','tcFormat':'NDF'})
        self.assertEqual(clip.get('offset'),'3600s');self.assertEqual(clip.get('start'),'600s')
        self.assertEqual(root.find('./resources/format').get('frameDuration'),'1/25s')
        self.assertEqual(root.find('./resources/asset').get('hasAudio'),'1')
        self.assertEqual(root.find('.//media-rep').get('src'),'file://localhost/sample%2025.mov')
        marker=clip.find('marker');self.assertEqual(marker.get('start'),'602s');self.assertEqual(marker.get('duration'),'1/25s')
        self.assertIn('2–3 秒',marker.get('note'));self.assertNotIn('\x00',data.decode())

    def test_fractional_df_is_rational_and_invalid_drop_time_is_rejected(self):
        row=self.row();row.update(frame_rate=29.97,source_timecode='00:00:00:00',time_start=60.06,time_end=61.06)
        data,_,_=export_review_markers([row],'fcpxml','01:00:00;00',True)
        root=ET.fromstring(data);sequence=root.find('.//sequence')
        self.assertEqual(sequence.get('tcFormat'),'DF')
        self.assertEqual(Fraction(sequence.get('tcStart')[:-1])*Fraction(30000,1001),107892)
        self.assertEqual(Fraction(root.find('.//marker').get('start')[:-1])*Fraction(30000,1001),1800)
        self.assertEqual(root.find('.//marker').get('duration'),'1001/30000s')
        with self.assertRaisesRegex(ValueError,'跳过'):
            export_review_markers([row],'fcpxml','00:01:00;00',True)

    def test_versions_are_separate_and_non_video_uses_positive_gap(self):
        first=self.row();second=first|{'version_id':2,'version_number':2,'kind':'text','file_name':'notes.txt','time_start':None,'time_end':None}
        data,_,mime=export_review_markers([first,second],'fcpxml','00:00:00:00',False)
        self.assertEqual(mime,'application/zip')
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(len(z.namelist()),2)
            roots=[ET.fromstring(z.read(n)) for n in z.namelist()]
            gap=next(r.find('.//gap') for r in roots if r.find('.//gap') is not None)
            self.assertGreater(Fraction(gap.get('duration')[:-1]),0)
            self.assertEqual(len(gap.findall('marker')),1)

    def test_conflicting_timecodes_and_outside_markers_do_not_extend_source(self):
        for changes, message in [({'timecode_conflict': True}, '冲突'),
                                 ({'time_start': 90, 'time_end': 91}, '范围'),
                                 ({'duration': 0}, '时长')]:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                export_review_markers([self.row() | changes], 'fcpxml', '00:00:00:00', False)

    def test_premiere_preserves_independent_source_and_timeline_timecodes(self):
        for source_tc, timeline_df, source_display, first_frame in [
            ("01:00:59;00", False, "DF", 109662),
            ("01:00:59:00", True, "NDF", 109770),
            (None, True, "NDF", 0),
        ]:
            with self.subTest(source=source_tc, timeline_df=timeline_df):
                row = self.row() | {"frame_rate": 29.97, "source_timecode": source_tc}
                data, _, _ = export_review_markers([row], "premiere", "02:00:00:00", timeline_df)
                sequence = ET.fromstring(data).find("sequence")
                file = sequence.find(".//file")
                self.assertEqual(sequence.findtext("timecode/displayformat"), "DF" if timeline_df else "NDF")
                self.assertEqual(file.findtext("timecode/string"), source_tc or "00:00:00:00")
                self.assertEqual(file.findtext("timecode/frame"), str(first_frame))
                self.assertEqual(file.findtext("timecode/displayformat"), source_display)
                self.assertEqual(file.findtext("timecode/rate/ntsc"), "TRUE")
                self.assertEqual(sequence.findtext("marker/in"), "60")
                self.assertEqual(sequence.findtext("marker/out"), "90")
                self.assertEqual(sequence.findtext(".//clipitem/in"), "0")

    def test_premiere_end_boundary_matches_the_original_length(self):
        row = self.row() | {"duration": 4, "time_start": 3, "time_end": 4}
        data, _, _ = export_review_markers([row], "premiere", "00:00:00:00", False)
        sequence = ET.fromstring(data).find("sequence")
        for path in ("duration", "marker/out", ".//file/duration", ".//clipitem/end", ".//clipitem/out"):
            self.assertEqual(sequence.findtext(path), "100")
        for changes, message in [({"time_end": 4.04}, "范围"), ({"time_start": 4}, "范围"),
                                 ({"timecode_conflict": True}, "冲突")]:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                export_review_markers([row | changes], "premiere", "00:00:00:00", False)

    def test_edl_uses_each_original_timecode_in_a_mixed_project(self):
        rows = [
            self.row() | dict(title="25fps", frame_rate=25, source_timecode="02:00:59:00",
                              time_start=37 / 25, time_end=66 / 25),
            self.row() | dict(title="DF", version_id=2, frame_rate=30000 / 1001,
                              source_timecode="01:00:59;00", time_start=37 * 1001 / 30000,
                              time_end=66 * 1001 / 30000),
        ]
        data, _, _ = export_review_markers(rows, "edl", "00:00:00:00", False, source_timeline=True)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            expected = [("FCM: NON-DROP FRAME", "02:01:00:12", "02:01:01:16"),
                        ("FCM: DROP FRAME", "01:01:00;09", "01:01:01;08")]
            for name, tokens in zip(archive.namelist(), expected, strict=True):
                content = archive.read(name).decode()
                for token in (*tokens, "|D:29"):
                    self.assertIn(token, content)

    def test_edl_keeps_each_comment_with_its_range_when_start_frames_coincide(self):
        rate = Fraction(30000, 1001)
        def comment(first, last, author, body):
            return self.row() | dict(frame_rate=float(rate), source_timecode="01:00:59;00",
                                     time_start=float(first / rate), time_end=None if last is None else float(last / rate),
                                     author=author, body=body)
        rows = [comment(65, 70, "剪辑", "部分重叠"), comment(37, 66, "甲", "跨分钟"),
                comment(38, 48, "乙", "内层"), comment(37.1, None, "丙", "选色 | 取样"),
                comment(37, 50, "丁", "稍短"), comment(70, None, "戊", "相邻")]
        data, _, _ = export_review_markers(rows, "edl", "", False, source_timeline=True)
        entries = data.decode().strip().split("\r\n\r\n")[1:]
        self.assertEqual(len(entries), 4)
        group = entries[1]
        self.assertIn("01:01:00;09 01:01:01;08", group)
        self.assertIn("【01:01:00;09 → 01:01:01;08】甲: 跨分钟", group)
        self.assertIn("【01:01:00;09 单帧】丙: 选色 ｜ 取样", group)
        self.assertIn("【01:01:00;09 → 01:01:00;22】丁: 稍短", group)
        self.assertTrue(group.endswith("|M:同帧审阅（3 条） |D:29"))
        for entry, title in zip((entries[0], entries[2], entries[3]), ("部分重叠", "内层", "相邻"), strict=True):
            self.assertIn(title, entry)
            self.assertEqual(len(entry.splitlines()), 2)

    def test_edl_wraps_long_notes_without_losing_characters(self):
        text = "镜🎬" * 1900 + "结尾"
        first = self.row() | dict(author="客户", body=text, time_start=1, time_end=None)
        second = first | dict(author="团队", body="另一条意见")
        for rows in ([first], [first, second]):
            with self.subTest(count=len(rows)):
                data, _, _ = export_review_markers(rows, "edl", "00:00:00:00", False)
                lines = data.decode().splitlines()
                self.assertTrue(all(len(line.encode()) < 8192 for line in lines))
                self.assertIn(text, "".join(lines[4:-2]))
                self.assertEqual(sum("|C:ResolveColorBlue" in line for line in lines), 1)

    def test_fcpxml_source_timeline_keeps_asset_level_notes(self):
        clip = self.row()
        note = clip | dict(version_id=None, kind=None, source_timecode=None, time_start=None, time_end=None, body="几帧之外的意见")
        data, _, _ = export_review_markers([clip, note], "fcpxml", "02:00:00:00", True, source_timeline=True)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            sequences = [ET.fromstring(archive.read(name)).find(".//sequence") for name in archive.namelist()]
            self.assertEqual([s.get("tcStart") for s in sequences], ["600s", "0s"])
            self.assertIn(note["body"], sequences[1].find(".//gap/marker").get("value"))

    def test_source_timeline_requires_unambiguous_valid_timecode(self):
        cases = [
            {"source_timecode": None}, {"timecode_conflict": True},
            {"source_timecode": "01:00:59;00", "frame_rate": 25},
            {"source_timecode": "01:01:00;01", "frame_rate": 30000 / 1001},
            {"source_timecode": "no-timecode"}, {"frame_rate": 240},
        ]
        for change in cases:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "手动填写"):
                export_review_markers([self.row() | change], "edl", "00:00:00:00", False, source_timeline=True)

    def test_edl_rejects_outside_markers_when_duration_is_known(self):
        row = self.row() | {"duration": 4, "time_start": 3, "time_end": 4}
        data, _, _ = export_review_markers([row], "edl", "01:00:00:00", False)
        self.assertIn(b"01:00:03:00 01:00:04:00", data)
        with self.assertRaisesRegex(ValueError, "范围"):
            export_review_markers([row | {"time_end": 4.04}], "edl", "01:00:00:00", False)
        # An offline marker-only exchange does not require a media reference.
        offline = row | {"duration": None, "timecode_conflict": True}
        self.assertEqual(export_review_markers([offline], "edl", "01:00:00:00", False)[0], data)

    def test_premiere_links_streams_without_merging_channels(self):
        streams = [
            {"channels": 1, "layout": "mono", "sample_rate": 48000, "offset": .4, "duration": 1.2},
            {"channels": 2, "layout": "stereo", "sample_rate": 48000, "offset": 0, "duration": 3.5},
        ]
        row = self.row() | {"audio_streams": json.dumps(streams), "duration": 3.5, "video_frame_count": 75}
        xml, _, _ = export_review_markers([row], "premiere", "00:00:00:00", False)
        sequence = ET.fromstring(xml).find("sequence")
        self.assertEqual(sequence.findtext("duration"), "88")
        video = sequence.find("media/video/track/clipitem")
        self.assertEqual(video.findtext("end"), "75")
        self.assertEqual(video.findtext("file/duration"), "88")
        self.assertEqual(video.findtext("file/media/audio/channelcount"), "3")
        self.assertEqual(video.findtext("file/media/audio/samplecharacteristics/samplerate"), "48000")
        tracks = sequence.findall("media/audio/track")
        self.assertEqual([t.findtext("outputchannelindex") for t in tracks], ["1", "2", "3"])
        self.assertEqual([t.findtext("clipitem/sourcetrack/trackindex") for t in tracks], ["1", "2", "3"])
        self.assertEqual([t.get("currentExplodedTrackIndex") for t in tracks], [None, "0", "1"])
        self.assertEqual([(t.findtext("clipitem/start"), t.findtext("clipitem/end")) for t in tracks],
                         [("10", "40"), ("0", "88"), ("0", "88")])
        ids = {clip.get("id") for clip in sequence.findall("media/*/track/clipitem")}
        for clip in sequence.findall("media/*/track/clipitem"):
            self.assertEqual({link.text for link in clip.findall("link/linkclipref")}, ids)

    def test_premiere_silent_and_unknown_channels(self):
        for streams, codec, ok in [([], None, True), (None, "aac", False),
                                    ([{}], "aac", False), ([{"channels": None}], "pcm", False),
                                    ([{"channels": 0}], "aac", False), ([{"channels": 33}], "pcm", False)]:
            row = self.row() | {"audio_streams": streams, "audio_codec": codec}
            with self.subTest(streams=streams):
                if ok:
                    xml, _, _ = export_review_markers([row], "premiere", "00:00:00:00", False)
                    self.assertIsNone(ET.fromstring(xml).find(".//audio"))
                else:
                    with self.assertRaises(ValueError):
                        export_review_markers([row], "premiere", "00:00:00:00", False)

    def test_probe_normalizes_stream_offsets_and_preserves_sample_precision(self):
        from app.services.extractors import _probe_media
        streams = [
            {"codec_type": "video", "start_time": "42.4", "nb_frames": "75", "duration": "3.0"},
            {"codec_type": "audio", "codec_name": "pcm_s24le", "start_time": "42", "duration": "3.4",
             "channels": 2, "sample_rate": "48000", "bits_per_raw_sample": "24", "channel_layout": "stereo"},
            {"codec_type": "audio", "codec_name": "aac", "channels": 1, "sample_rate": "44100"},
        ]
        for format_info in ({}, {"start_time": "42.0"}):
            payload = {"format": format_info, "streams": streams}
            with patch("app.services.extractors.shutil.which", return_value="ffprobe"), patch(
                "app.services.extractors.subprocess.run", return_value=SimpleNamespace(stdout=json.dumps(payload))
            ):
                metadata = _probe_media(Path("streams.mov"))["metadata"]
                self.assertEqual(metadata["video_frame_count"], 75)
                self.assertAlmostEqual(metadata["video_offset"], 0.4)
                first, second = metadata["audio_streams"]
                self.assertEqual(first, {"channels": 2, "sample_rate": 48000, "layout": "stereo", "depth": 24,
                                         "offset": 0, "duration": 3.4})
                self.assertEqual((second["depth"], second["duration"]), (0, None))

    def test_probe_reads_stream_timecode_and_detects_conflict(self):
        from app.services.extractors import _probe_media
        payload = {'streams': [{'codec_type': 'video', 'avg_frame_rate': '30000/1001',
                    'tags': {'timecode': '01:00:00;00'}}], 'format': {'duration': '3.003'}}
        with patch('app.services.extractors.shutil.which', return_value='/usr/bin/ffprobe'), \
             patch('app.services.extractors.subprocess.run') as run:
            run.return_value = SimpleNamespace(stdout=json.dumps(payload))
            result = _probe_media(Path('sample.mov'), timeout=5)['metadata']
            self.assertEqual(result['timecode'], '01:00:00;00')
            self.assertFalse(result['timecode_conflict'])
            self.assertEqual(run.call_args.kwargs['timeout'], 5)
            payload['format']['tags'] = {'timecode': '00:00:00;00'}
            run.return_value = SimpleNamespace(stdout=json.dumps(payload))
            result = _probe_media(Path('sample.mov'))['metadata']
            self.assertTrue(result['timecode_conflict'])
            self.assertIsNone(result['timecode'])


if __name__=='__main__':unittest.main()
