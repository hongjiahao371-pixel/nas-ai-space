from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
import json, tempfile, unittest, sys
from app.config import settings
from app.database import Database
from app.services.scanner import scan_library, is_ignored
from app.services.workspaces import WorkspaceService
from app.services import editing_proxy as proxy

class EditingProxyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.library=self.root/'library';self.library.mkdir()
        self.source=self.library/'original.mov';self.source.write_bytes(b'original')
        self.cfg=replace(settings,scan_root=self.library,scan_roots=(self.library,),upload_root=self.root/'uploads',cache_dir=self.root/'cache',mutation_roots=((self.library,self.library),))
        self.db=Database(self.root/'db.sqlite');self.db.initialize();lib=self.db.create_library('test',str(self.library))
        scan_library(self.db,lib,lambda *_:None,lambda:False)
        f=self.db.fetchone('SELECT * FROM files WHERE name=?',(self.source.name,))
        self.owner=self.db.create_user('owner','owner','hash','owner',[])['id']
        self.outsider=self.db.create_user('outsider','outsider','hash','member',[])['id']
        self.ws=WorkspaceService(self.db);self.project=self.ws.create_project('test','','#888888',self.owner)
        self.asset=self.ws.create_asset(self.project['id'],f,None,'video',self.owner);self.version=self.asset['cover_version_id']
        self.props={'video_index':0,'fps':'30000/1001','frames':90,'duration':3.003,'timecode':'01:00:00;00','width':640,'height':360,'audio':[{'channels':2,'sample_rate':48000},{'channels':1,'sample_rate':44100}],'sample_aspect_ratio':'1:1'}
    def generate(self, run=None, probe=None, cancelled=lambda:False):
        with patch.object(proxy,'probe',side_effect=probe or (lambda *_:self.props)),patch.object(proxy,'_run',side_effect=run or (lambda args,*_,**kw:Path(args[-1]).write_bytes(b'proxy'))):
            return proxy.generate(self.db,self.cfg,self.version,'720p',proxy.revision(self.source),self.owner,lambda *_:None,cancelled)
    def test_resized_proxy_preserves_video_transform_and_pixel_aspect(self):
        import shutil
        import struct
        import subprocess
        import zipfile

        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg and ffprobe required for real MOV validation")

        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
            "testsrc2=size=1440x810:rate=25", "-f", "lavfi", "-i", "sine=sample_rate=48000",
            "-t", "0.4", "-map", "0:v", "-map", "1:a", "-vf", "setsar=4/3",
            "-c:v", "mpeg4", "-threads", "2", "-c:a", "pcm_s16le",
            "-timecode", "01:00:00:00", str(self.source)
        ], check=True)
        # Independent fixture: the video is the first track in this tiny MOV.
        movie = bytearray(self.source.read_bytes())
        tkhd = movie.index(b"tkhd") + 4
        self.assertEqual(movie[tkhd], 0)
        offset = tkhd + 40
        self.assertEqual(struct.unpack_from(">9i", movie, offset), proxy.IDENTITY)
        unit = 1 << 16
        matrix = (0, unit, 0, unit, 0, 0, 270 * unit, 90 * unit, 1 << 30)
        struct.pack_into(">9i", movie, offset, *matrix)
        self.source.write_bytes(movie)
        library = self.db.fetchone("SELECT * FROM libraries WHERE path=?", (str(self.library),))
        scan_library(self.db, library, lambda *_: None, lambda: False)
        rev = proxy.revision(self.source)
        proxy.generate(self.db, self.cfg, self.version, "720p", rev, self.owner, lambda *_: None, lambda: False)
        root = proxy.directory(self.cfg, self.version, "720p", rev)
        with zipfile.ZipFile(root / "editing-proxy.zip") as archive:
            manifest = proxy.ready(self.db, self.cfg, self.version, "720p", self.owner)
            self.assertEqual(archive.read(manifest["proxy_relative_path"]), (root / "proxy.mov").read_bytes())
        actual = proxy.probe(root / "proxy.mov")
        self.assertEqual(actual["display_matrix"], [*matrix[:6], 240 * unit, 80 * unit, 1 << 30])
        self.assertEqual(actual["sample_aspect_ratio"], "4:3")
        self.assertEqual((actual["width"], actual["height"], actual["frames"]), (1280, 720, 10))
        self.assertEqual(actual["audio"], [{"channels": 1, "sample_rate": 48000}])
        self.assertEqual(self.source.read_bytes(), movie)

    def test_aspect_mismatch_is_not_published(self):
        wrong = {**self.props, "sample_aspect_ratio": "4:3"}
        with self.assertRaisesRegex(ValueError, "显示宽高比"):
            self.generate(probe=self.probes(wrong))
        self.assertIsNone(proxy.ready(self.db, self.cfg, self.version, "720p"))

    def test_source_revision_and_revoked_access_fail_before_encoding(self):
        rev=proxy.revision(self.source)
        with self.assertRaises(PermissionError):proxy.source_context(self.db,self.cfg,self.version,self.outsider,True)
        self.db.execute('UPDATE users SET enabled=0 WHERE id=?',(self.owner,))
        with self.assertRaises(PermissionError):self.generate()
        self.db.execute('UPDATE users SET enabled=1 WHERE id=?',(self.owner,))
        self.source.write_bytes(b'changed')
        with self.assertRaises(ValueError):proxy.generate(self.db,self.cfg,self.version,'720p',rev,self.owner,lambda *_:None,lambda:False)
    def test_audio_or_timecode_mismatch_is_not_published(self):
        for field,value in [('audio',[]),('timecode','00:00:00:00'),('fps','25'),('frames',89)]:
            with self.subTest(field=field),self.assertRaises(ValueError):self.generate(probe=self.probes({**self.props,field:value}))
            self.assertIsNone(proxy.ready(self.db,self.cfg,self.version,'720p',self.owner))
    def probes(self, second):
        values=iter([self.props,second]);return lambda *_:next(values)
    def test_changed_or_revoked_during_encoding_never_publishes(self):
        def run(args,*_,**kw):
            Path(args[-1]).write_bytes(b'proxy');self.db.execute('UPDATE users SET enabled=0 WHERE id=?',(self.owner,))
        with self.assertRaises(PermissionError):self.generate(run=run)
        self.db.execute('UPDATE users SET enabled=1 WHERE id=?',(self.owner,))
        self.assertIsNone(proxy.ready(self.db,self.cfg,self.version,'720p',self.owner))
    def test_sidecar_is_idempotent_original_intact_and_conflict_refused(self):
        self.generate();result=proxy.publish_sidecar(self.db,self.cfg,self.version,'720p',self.owner)
        proxy.publish_sidecar(self.db,self.cfg,self.version,'720p',self.owner)
        target=self.library/result['relative_path'];self.assertEqual(target.read_bytes(),b'proxy');self.assertEqual(self.source.read_bytes(),b'original')
        target.write_bytes(b'user data')
        with self.assertRaises(ValueError):proxy.publish_sidecar(self.db,self.cfg,self.version,'720p',self.owner)
        self.assertEqual(target.read_bytes(),b'user data')
    def test_readonly_and_symlink_sidecars_are_refused(self):
        self.generate()
        with self.assertRaises(PermissionError):proxy.sidecar_parent(replace(self.cfg,mutation_roots=()),self.source)
        outside=self.root/'outside';outside.mkdir();(self.library/'.nasAIProxy').symlink_to(outside,target_is_directory=True)
        with self.assertRaises(OSError):proxy.publish_sidecar(self.db,self.cfg,self.version,'720p',self.owner)
        self.assertEqual(list(outside.iterdir()),[])
    def test_cancel_kills_child_and_does_not_publish(self):
        with self.assertRaises(InterruptedError):proxy._run([sys.executable,'-c','import time;time.sleep(30)'],lambda:True)
        with self.assertRaises(InterruptedError):self.generate(cancelled=lambda:True)
        self.assertIsNone(proxy.ready(self.db,self.cfg,self.version,'720p',self.owner))
    def test_proxy_folders_are_not_reingested(self):
        self.assertTrue(is_ignored(Path('.nasAIProxy')));self.assertTrue(is_ignored(Path('.seekProxy')))
    def test_nominal_cfr_with_variable_timestamps_is_rejected(self):
        metadata={'streams':[{'index':0,'codec_type':'video','avg_frame_rate':'25/1','r_frame_rate':'25/1','width':20,'height':20}]}
        def run(command,cancelled,stdout):
            stdout.write(json.dumps(metadata).encode() if '-show_streams' in command else b'best_effort_timestamp_time=0\nbest_effort_timestamp_time=.04\nbest_effort_timestamp_time=.12\n')
        with patch.object(proxy,'_run',side_effect=run),self.assertRaisesRegex(ValueError,'时间戳'):proxy.probe(self.source)

    def test_jpeg_xl_real_preview_when_decoder_available(self):
        import subprocess, shutil
        from PIL import Image
        from app.services.extractors import _convert_image, BROWSER_IMAGE_PREVIEW_EXTENSIONS
        from app.services.scanner import file_kind
        self.assertEqual(file_kind('.jxl'),'image');self.assertIn('.jxl',BROWSER_IMAGE_PREVIEW_EXTENSIONS)
        if not shutil.which('ffmpeg') or 'libjxl' not in subprocess.check_output(['ffmpeg','-hide_banner','-encoders'],stderr=subprocess.DEVNULL,text=True):
            self.skipTest('Native JPEG XL acceptance requires the packaged FFmpeg libjxl codec')
        source=self.library/'still.jxl';target=self.root/'preview.jpg'
        subprocess.run(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-f','lavfi','-i','testsrc=size=160x120:rate=1','-frames:v','1','-c:v','libjxl','-distance','0',str(source)],check=True)
        self.assertEqual(_convert_image(source,target,160),'ffmpeg')
        with Image.open(target) as im:self.assertEqual(im.size,(160,120));self.assertGreater(len(im.convert('RGB').getcolors(19200)),20)

    def test_clear_removes_cache_but_keeps_original_and_sidecar(self):
        self.generate();result=proxy.publish_sidecar(self.db,self.cfg,self.version,'720p',self.owner)
        proxy.clear_cache(self.db,self.cfg,self.version,'720p',self.owner)
        self.assertIsNone(proxy.ready(self.db,self.cfg,self.version,'720p',self.owner))
        self.assertEqual((self.library/result['relative_path']).read_bytes(),b'proxy')
        self.assertEqual(self.source.read_bytes(),b'original')

    def test_cancel_or_revoke_during_packaging_never_publishes(self):
        original_write = proxy.zipfile.ZipFile.write
        for mode in ('cancel', 'revoke'):
            cancelled = [False]
            def write(archive, *args, **kwargs):
                result = original_write(archive, *args, **kwargs)
                if mode == 'cancel': cancelled[0] = True
                else: self.db.execute('UPDATE users SET enabled=0 WHERE id=?', (self.owner,))
                return result
            with self.subTest(mode=mode), patch.object(proxy.zipfile.ZipFile, 'write', write):
                with self.assertRaises((InterruptedError, PermissionError)):
                    self.generate(cancelled=lambda:cancelled[0])
            self.db.execute('UPDATE users SET enabled=1 WHERE id=?', (self.owner,))
            self.assertIsNone(proxy.ready(self.db,self.cfg,self.version,'720p',self.owner))

    def test_editor_tool_matches_escaped_paths_and_rejects_changed_proxies(self):
        from app.static.editor_link import find_proxy, fcpxml
        self.generate()
        proxy.publish_sidecar(self.db, self.cfg, self.version, "720p", self.owner)
        moved = self.root / "剪辑 + #1"
        self.library.rename(moved)
        src = moved / self.source.name
        source, movie = find_proxy(src, "720p")
        self.assertEqual(source, src.resolve())
        xml = self.root / 'input.fcpxml'
        xml.write_text(f'<fcpxml><resources><asset><media-rep kind="original-media" src="{source.as_uri()}"/>'
                       '</asset></resources></fcpxml>')
        result = fcpxml(xml, {source: movie})
        self.assertIn(movie.as_uri(), result)
        xml.write_text(result)
        with self.assertRaises(ValueError):
            fcpxml(xml, {source: movie})
        movie.write_bytes(b'wrong')
        with self.assertRaises(ValueError):
            find_proxy(source, "720p")
        movie.write_bytes(b'proxy')
        src.write_bytes(b'mismatch')
        with self.assertRaises(ValueError):
            find_proxy(source, "720p")

    def test_editor_tool_rejects_ambiguous_and_symlink_proxies(self):
        from app.static.editor_link import find_proxy
        self.generate()
        proxy.publish_sidecar(self.db, self.cfg, self.version, "720p", self.owner)
        source, movie = find_proxy(self.source, "720p")
        stale = movie.parent.parent / "11111111"
        stale.mkdir()
        with self.assertRaises(ValueError):
            find_proxy(source, "720p")
        stale.rmdir()
        copy = self.root / "proxy-copy"
        movie.rename(copy)
        movie.symlink_to(copy)
        with self.assertRaises(ValueError):
            find_proxy(source, "720p")
