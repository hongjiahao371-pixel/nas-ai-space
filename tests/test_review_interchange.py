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
    def row(self, **changes):
        return dict(title='样片 & "版本"', file_name='sample 25.mov', version_number=1,
                    kind='video', version_id=1, asset_id=2, duration=90, frame_rate=25,
                    width=1280, height=720, source_timecode='00:10:00:00', audio_codec='pcm_s16le',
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
