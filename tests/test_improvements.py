from __future__ import annotations
import hashlib,json,sqlite3,tarfile,tempfile,unittest,subprocess,shutil,io,time,sys,threading
from pathlib import Path
from dataclasses import replace
from unittest.mock import Mock,patch
from PIL import Image
from app.config import settings
from app.database import Database
from app.services.local_ai import LocalAIClient
from app.services.multimodal import MultimodalService,DIMENSION,validate_embedding
from app.services.search import SearchService
from app.services.scanner import scan_library
from app.services.recovery import RecoveryService
from app.services.artifact_exports import export_artifact
from app.services.media_exports import export_clip,scene_frames
from app.services.notifications import NotificationService
from app.services.extractors import prepare_caption_upgrade_image

class ImprovementsTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.library=self.root/'library';self.library.mkdir();self.data=self.root/'data';self.data.mkdir()
  self.cfg=replace(settings,data_dir=self.data,cache_dir=self.data/'cache',database_path=self.data/'source.db',scan_root=self.library,scan_roots=(self.library,),upload_root=self.root/'uploads',ingest_root=self.root/'uploads'/'inbox',recycle_root=self.data/'recycle',mutation_roots=(),vector_backup_dir=self.data/'snapshots',qdrant_url='http://127.0.0.1:1',multimodal_enabled=True,multimodal_base_url='http://127.0.0.1:1',embedding_base_url='',embedding_model='',notification_webhook_url='')
  self.cfg.cache_dir.mkdir();self.db=Database(self.cfg.database_path);self.db.initialize();self.lib=self.db.create_library('test',str(self.library))
  for name in ['IMG_001.jpg','IMG_002.jpg']:Image.new('RGB',(40,30),'red').save(self.library/name)
  scan_library(self.db,self.lib,lambda *_:None,lambda:False)
  self.files=[self.db.get_file(x) for x in self.db.pending_file_ids()]
 def tearDown(self):self.tmp.cleanup()
 def hit(self,file,score=.5):return {'score':score,'payload':{'file_id':file['id'],'library_id':file['library_id'],'mtime_ns':file['mtime_ns'],'size':file['size'],'source_label':'直接图片','content':'直接图片'}}
 def service(self):return MultimodalService(self.cfg)
 def test_visual_score_beats_caption_word_coverage(self):
  a,b=self.files
  self.db.execute('UPDATE files SET ai_caption=? WHERE id=?',('鸭子 头 潜在 水里',b['id']))
  search=SearchService(self.db,LocalAIClient(self.cfg),Mock(search=Mock(return_value=[])))
  search.multimodal=Mock(enabled=True,search=Mock(return_value=[self.hit(a,.768),self.hit(b,.736)]))
  result=search.search('鸭子头潜在水里',precise=True)
  self.assertEqual(result['results'][0]['id'],a['id'])
  self.assertGreater(result['results'][0]['confidence'],.5)
 def test_visual_query_filters_permissions_disabled_libraries_and_stale_revisions(self):
  search=SearchService(self.db,LocalAIClient(self.cfg),Mock())
  hit=self.hit(self.files[0]);self.assertEqual(len(search.visual_results([hit],'image',20,[self.lib['id']])['results']),1)
  self.assertFalse(search.visual_results([hit],'image',20,[])['results'])
  hit['payload']['mtime_ns']=1;self.assertFalse(search.visual_results([hit],'image',20)['results'])
  self.db.execute('UPDATE libraries SET enabled=0 WHERE id=?',(self.lib['id'],))
  self.assertFalse(search.visual_results([self.hit(self.files[0])],'image',20)['results'])
 def test_shared_query_lease_yields_background_work_and_expires(self):
  one,two=self.service(),self.service()
  with patch('app.services.hardware.memory_runtime',return_value={'available_bytes':8*1024**3}):
   with one.interactive_request():self.assertEqual(two.wait_reason(),'interactive')
   self.assertEqual(two.wait_reason(),'')
   with one._state() as db:db.execute("INSERT INTO interactive_requests VALUES ('expired',?)",(time.time()-1,))
   self.assertEqual(two.wait_reason(),'')
 def test_query_does_not_wait_on_index_database_writer(self):
  service=self.service()
  with service._state():pass
  writer=sqlite3.connect(service.state_path,timeout=.1)
  writer.execute('BEGIN IMMEDIATE')
  try:
   service.embed=Mock(return_value=[1.0]+[0.0]*(DIMENSION-1))
   with patch.object(service,'_state',side_effect=AssertionError('interactive query must not write the state DB')):
    vector=service.query_embedding('a new uncached query')
   self.assertEqual(len(vector),DIMENSION)
   service.embed.assert_called_once()
  finally:writer.rollback();writer.close()
 def test_cached_query_is_not_blocked_by_unrelated_model_request(self):
  service=self.service();vector=[1.0]+[0.0]*(DIMENSION-1)
  service._cache['cached']=(time.monotonic(),vector)
  returned=threading.Event();results=[]
  def query():results.append(service.query_embedding('cached'));returned.set()
  service._gate.acquire();worker=threading.Thread(target=query)
  try:
   worker.start();self.assertTrue(returned.wait(1),'cache lookup waited for the inference lock')
  finally:service._gate.release();worker.join(timeout=2)
  self.assertEqual(results,[vector]);self.assertIsNot(results[0],vector)
 def test_shared_interactive_lock_survives_nested_readers_and_releases_on_failure(self):
  one,two=self.service(),self.service()
  with one.interactive_request():
   with two.interactive_request():self.assertTrue(one._interactive_active())
   self.assertTrue(two._interactive_active())
  self.assertFalse(two._interactive_active())
  with self.assertRaises(RuntimeError):
   with one.interactive_request():raise RuntimeError('failed model')
  self.assertFalse(two._interactive_active())
 def test_interactive_process_crash_releases_lock_without_expiry_wait(self):
  code="from app.config import settings; from dataclasses import replace; from pathlib import Path; from app.services.multimodal import MultimodalService; import sys,time; s=MultimodalService(replace(settings,data_dir=Path(sys.argv[1]))); c=s.interactive_request(); c.__enter__(); print('locked',flush=True); time.sleep(20)"
  child=subprocess.Popen([sys.executable,'-c',code,str(self.data)],stdout=subprocess.PIPE,text=True)
  try:
   self.assertEqual(child.stdout.readline().strip(),'locked')
   self.assertTrue(self.service()._interactive_active())
  finally:child.terminate();child.wait(timeout=5);child.stdout.close()
  self.assertFalse(self.service()._interactive_active())
 def test_pause_persists_across_service_instances(self):
  self.service().set_policy({'paused':True,'order':'oldest'})
  self.assertEqual(self.service().run_batch()['waiting'],'paused')
  self.assertEqual(self.service().policy()['order'],'oldest')
 def test_schedule_crosses_midnight(self):
  service=self.service();service.set_policy({'mode':'night','start_hour':23,'end_hour':7})
  with patch('app.services.multimodal.datetime') as clock,patch('app.services.hardware.memory_runtime',return_value={'available_bytes':8*1024**3}):
   clock.now.return_value.hour=2;self.assertEqual(service.wait_reason(),'')
   clock.now.return_value.hour=12;self.assertEqual(service.wait_reason(),'scheduled')
 def test_errors_back_off_stop_and_can_be_manually_retried(self):
  service=self.service();service.wait_reason=Mock(return_value='');service.index_file=Mock(side_effect=ValueError('bad source'))
  for attempt in range(3):
   service.run_batch()
   with service._state() as db:db.execute('UPDATE retry_state SET next_retry=0')
  count=service.index_file.call_count;service.run_batch();self.assertEqual(service.index_file.call_count,count)
  self.assertEqual(service.status()['terminal_errors'],2)
  self.assertEqual(service.retry(),2);service.run_batch();self.assertGreater(service.index_file.call_count,count)
 def test_stale_ready_row_does_not_count_as_new_coverage(self):
  service=self.service();file=self.files[0]
  with service._state() as db:db.execute('INSERT INTO media_index VALUES (?,?,?,?,?,?,?)',(file['id'],'old-signature','ready',1,'image','',time.time()))
  self.assertEqual(service.status()['indexed_files'],0);self.assertEqual(service.status()['pending_files'],2)
 def test_image_signatures_survive_video_sampling_upgrade(self):
  file=self.files[0];legacy=["embeddinggemma2-q8-v1",file['mtime_ns'],file['size'],6,12]
  self.assertEqual(self.service().signature(file),hashlib.sha256(json.dumps(legacy).encode()).hexdigest())
 def test_heic_always_converts_before_caption_upgrade(self):
  file={**self.files[0],'path':str(self.library/'small.heic'),'width':40,'height':30,'size':100}
  (self.library/'small.heic').write_bytes(b'heic')
  with patch('app.services.extractors._convert_image') as convert:
   def write(source,target,*_):Image.new('RGB',(40,30)).save(target)
   convert.side_effect=write
   with prepare_caption_upgrade_image(file,self.cfg) as prepared:
    self.assertEqual(prepared.suffix,'.jpg')
    with Image.open(prepared) as image:self.assertEqual(image.format,'JPEG')
   convert.assert_called_once()
 def test_backup_does_not_touch_main_source_and_contains_both_indexes(self):
  recovery=self.make_recovery();before=hashlib.sha256(self.cfg.database_path.read_bytes()).hexdigest()
  result=recovery.create();self.assertEqual(before,hashlib.sha256(self.cfg.database_path.read_bytes()).hexdigest())
  verified=recovery.verify(result['name']);self.assertTrue(verified['verified']);self.assertEqual(len(verified['collections']),2)
  with tarfile.open(recovery._bundle(result['name'])) as archive:self.assertIn('multimodal.db',archive.getnames())
 def make_recovery(self):
  service=self.service();service.heartbeat('running')
  stores=[]
  for index,collection in enumerate([self.cfg.qdrant_collection,self.cfg.multimodal_collection]):
   folder=self.data/('vectors'+str(index));folder.mkdir(exist_ok=True);(folder/'fake.snapshot').write_bytes(b'snapshot'+bytes([index]))
   store=Mock();store.settings=replace(self.cfg,qdrant_collection=collection,vector_backup_dir=folder)
   response=Mock(status_code=200);response.json.return_value={'result':{'points_count':1,'config':{'params':{'vectors':{'size':DIMENSION if index else 1024,'distance':'Cosine'}}}}}
   store._http.return_value.get.return_value=response;store.create_snapshot.return_value={'name':'fake.snapshot'};stores.append(store)
  service.vectors=stores[1];return RecoveryService(self.db,self.cfg,stores[0],service)
 def test_full_recovery_keeps_existing_indexes_without_a_model_endpoint(self):
  self.cfg=replace(self.cfg,multimodal_base_url='')
  recovery=self.make_recovery()
  self.assertFalse(recovery.multimodal.enabled)
  saved=recovery.create()
  self.assertTrue(saved['multimodal'])
  self.assertEqual(set(saved['collections']),{self.cfg.qdrant_collection,self.cfg.multimodal_collection})
  with tarfile.open(recovery._bundle(saved['name'])) as archive:
   self.assertIn('multimodal.db',archive.getnames())
   self.assertIn('vectors-1.snapshot',archive.getnames())
 def test_recovery_rejects_modified_bytes(self):
  recovery=self.make_recovery();name=recovery.create()['name'];path=recovery._bundle(name)
  with tarfile.open(path) as archive:entries=[(m,archive.extractfile(m).read()) for m in archive.getmembers()]
  with tarfile.open(path,'w') as archive:
   for m,data in entries:
    if m.name=='vectors-0.snapshot':data=b'corrupt';m.size=len(data)
    archive.addfile(m,io.BytesIO(data))
  with self.assertRaises(ValueError):recovery.verify(name)
 def test_recovery_verifies_without_default_tmpfs_or_extracted_snapshots(self):
  recovery=self.make_recovery();name=recovery.create()['name']
  from app.services.recovery import verify_sqlite
  checked=[]
  def check(path):
   self.assertFalse(list(Path(path).parent.glob('*.snapshot')))
   verify_sqlite(path);checked.append(Path(path).name)
  with patch('tempfile.tempdir',str(self.root/'unavailable-tmpfs')),patch('app.services.recovery.verify_sqlite',side_effect=check):
   self.assertTrue(recovery.verify(name)['verified'])
  self.assertEqual(set(checked),{'main.db','multimodal.db'})
  self.assertFalse(list(recovery.directory.glob('.verify-*')))
 def test_snapshot_copy_fallback_for_cross_filesystem_backups(self):
  recovery=self.make_recovery()
  with patch('app.services.recovery.os.link',side_effect=OSError('cross-device link')):
   name=recovery.create()['name']
  self.assertTrue(recovery.verify(name)['verified'])
 def test_streaming_verification_checks_snapshot_bytes_not_only_size(self):
  recovery=self.make_recovery();name=recovery.create()['name'];path=recovery._bundle(name)
  with tarfile.open(path) as archive:entries=[(m,archive.extractfile(m).read()) for m in archive.getmembers()]
  with tarfile.open(path,'w') as archive:
   for m,data in entries:
    if m.name=='vectors-0.snapshot':data=bytes([data[0]^1])+data[1:]
    archive.addfile(m,io.BytesIO(data))
  with self.assertRaises(ValueError):recovery.verify(name)
  self.assertFalse(list(recovery.directory.glob('.verify-*')))
 def test_recovery_refuses_live_destination(self):
  recovery=self.make_recovery();name=recovery.create()['name']
  with self.assertRaises(ValueError):recovery.restore_to(name,self.data,self.cfg.qdrant_url)
 def test_native_exports_preserve_chinese_tables_and_final_paragraph(self):
  source=self.root/'source.md';source.write_text('# 项目说明\n\n这是中文文档。\n\n| 项目 | 数量 |\n| --- | --- |\n| 图片 | 123 |\n\n'+('测试段落'*180)+'\n\n最后一行保留。\n')
  docx,_=export_artifact(source,'测试成果','docx',self.data/'exports');pdf,_=export_artifact(source,'测试成果','pdf',self.data/'exports');pptx,_=export_artifact(source,'测试成果','pptx',self.data/'exports')
  from docx import Document
  doc=Document(docx);self.assertIn('最后一行保留。',''.join(p.text for p in doc.paragraphs));self.assertEqual(doc.tables[0].cell(1,1).text,'123')
  from pypdf import PdfReader
  self.assertIn('最后一行保留。',''.join(p.extract_text() for p in PdfReader(pdf).pages))
  from pptx import Presentation
  prs=Presentation(pptx);self.assertGreater(len(prs.slides),1);self.assertIn('最后一行保留。',''.join(shape.text for slide in prs.slides for shape in slide.shapes if shape.has_text_frame))
 def test_unconfigured_notification_has_no_outbound_request(self):
  notify=NotificationService(self.db,self.cfg);notify.enqueue('1','test','title','body')
  with patch('httpx.Client') as client:self.assertFalse(notify.flush()['configured']);client.assert_not_called()
 def test_notification_failure_is_durable_and_deduplicated(self):
  notify=NotificationService(self.db,replace(self.cfg,notification_webhook_url='http://127.0.0.1:1/hook'))
  notify.enqueue('same','test','title','body');notify.enqueue('same','test','title','body')
  notify.flush();rows=self.db.fetchall('SELECT * FROM external_notifications');self.assertEqual(len(rows),1);self.assertEqual(rows[0]['attempts'],1);self.assertEqual(rows[0]['status'],'pending');self.assertNotIn('/hook',rows[0]['error'])
 @unittest.skipUnless(shutil.which('ffmpeg'),'ffmpeg required')
 def test_clip_export_preserves_source_and_validates_duration(self):
  source=self.library/'test.mp4';subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i','color=c=red:s=128x128:d=3','-c:v','libx264',str(source)],check=True)
  scan_library(self.db,self.lib,lambda *_:None,lambda:False)
  file=self.db.fetchone('SELECT * FROM files WHERE name=?',('test.mp4',));self.db.execute('UPDATE files SET duration=3 WHERE id=?',(file['id'],))
  export_id=self.db.execute("INSERT INTO clip_exports(file_id,start_time,end_time,created_at) VALUES (?,.5,1.5,'test')",(file['id'],));before=hashlib.sha256(source.read_bytes()).hexdigest()
  result=export_clip(self.db,self.cfg,export_id);self.assertAlmostEqual(result['duration'],1,delta=.1);self.assertEqual(before,hashlib.sha256(source.read_bytes()).hexdigest())
  self.assertEqual(self.db.fetchone('SELECT status FROM clip_exports WHERE id=?',(export_id,))['status'],'ready')

class ApiImprovementsTests(unittest.TestCase):
 hit=ImprovementsTests.hit
 def setUp(self):
  ImprovementsTests.setUp(self)
  self.cfg=replace(self.cfg,api_token='t'*48,automatic_backup_enabled=False,auto_index_enabled=False,watch_enabled=False,vision_model='',chat_model='',transcription_base_url='')
  import app.main as main
  self.main=main
  from fastapi.testclient import TestClient
  self.patch=patch.object(main,'settings',self.cfg);self.patch.start();self.client=TestClient(main.app);self.client.__enter__()
  self.headers={'Authorization':'Bearer '+self.cfg.api_token}
 def tearDown(self):self.client.__exit__(None,None,None);self.patch.stop();ImprovementsTests.tearDown(self)
 @unittest.skipUnless(shutil.which('pdftoppm') and shutil.which('pdfinfo'),'Poppler needed')
 def test_page_reader_checks_bounds_version_and_access(self):
  pdf=self.library/'blue.pdf'
  Image.new('RGB',(96,64),'blue').save(pdf)
  scan_library(self.db,self.lib,lambda *_:None,lambda:False)
  row=self.db.fetchone("SELECT * FROM files WHERE name='blue.pdf'")
  ws=self.main.state.workspaces
  project=ws.create_project("画册", "", "#123456", None)
  asset=ws.create_asset(project["id"],row,None,"印前",None)
  version=asset["cover_version_id"]
  base=f"/api/asset-versions/{version}/pages"
  def get(path):
   return self.client.get(path,headers=self.headers)
  self.assertEqual(self.client.get(base).status_code,401)
  self.assertEqual(get(base).json(),{"total":1,"available":1})
  self.assertEqual(get(f"/api/files/{row['id']}/pages").json(),get(base).json())
  first=get(base+'?page=1')
  self.assertIn("no-store",first.headers["cache-control"])
  with Image.open(io.BytesIO(first.content)) as im:
   self.assertEqual(max(im.size),1600)
   self.assertGreater(im.getpixel((1,1))[2],240)
  self.assertEqual(get(base+'?page=2').status_code,409)
  self.assertEqual(get(base+'?page=0').status_code,422)
  with patch.object(ws,'access_role',side_effect=['viewer',None]):
   self.assertEqual(get(base+'?page=1').status_code,404)
  pdf.write_bytes(b"replaced")
  self.assertEqual(get(base+'?page=1').status_code,409)
 def test_scene_and_reference_pages_exclude_audio_duplicates_and_stale_points(self):
  service=self.main.state.search.multimodal
  one,two=self.files
  soundtrack=self.hit(two,.95)
  soundtrack['payload']['source_label']='视频音轨'
  stale=self.hit(two,.90)
  stale['payload']['mtime_ns']-=1
  hits=[soundtrack,stale,self.hit(one,.8),self.hit(one,.75),self.hit(two,.6)]
  reference=(self.library/'IMG_001.jpg').read_bytes()
  with patch.object(service,'image_search',return_value=hits),patch.object(service,'scene_search',return_value=hits):
   for offset,row in enumerate([one,two]):
    for response in [self.client.get('/api/search?q=day&scene=true&limit=1&offset='+str(offset),headers=self.headers),
                     self.client.post('/api/search/image?limit=1&offset='+str(offset),headers=self.headers,content=reference)]:
     self.assertEqual(response.status_code,200,response.text)
     result=response.json()
     self.assertEqual([r['id'] for r in result['results']],[row['id']])
     self.assertEqual(result['has_more'],offset==0)
     self.assertEqual(result['offset'],offset)
     self.assertEqual(result['results'][0]['sources'],['AI 搜画面' if result['mode']=='scene' else '以图搜图'])

   narrowed=self.client.get('/api/search?q=day&scene=true&min_score=.7',headers=self.headers)
   self.assertEqual([item['id'] for item in narrowed.json()['results']],[one['id']])
   self.assertEqual(self.client.get('/api/search?q=day&scene=true&min_score=1.5',headers=self.headers).status_code,422)
   filtered=self.client.post('/api/search/image?min_score=.7',content=reference,headers=self.headers)
   self.assertEqual([item['id'] for item in filtered.json()['results']],[one['id']])

 def test_scene_uses_only_visual_points_batches_and_threshold(self):
  service=self.main.state.search.multimodal
  with patch.object(service,'query_embedding',return_value=[1.0]) as query,patch.object(
      service.vectors,'search',side_effect=[[self.hit(self.files[0],.02)],[self.hit(self.files[1],.8)]]) as vectors:
   self.assertEqual(service.scene_search('风景',20,file_ids=[]),[])
   query.assert_not_called()
   result=service.scene_search('风景',20,file_ids=list(range(1,2002)))
   self.assertEqual([r['score'] for r in result],[.8])
   self.assertEqual([len(c.args[-1]) for c in vectors.call_args_list],[2000,1])
   self.assertTrue(all(c.kwargs['visual_only'] for c in vectors.call_args_list))

 def test_scoped_search_rechecks_project_and_never_substitutes_text(self):
  state=self.main.state
  ws=state.workspaces
  project=ws.create_project("定稿", "", "#123456", None)
  before,after=self.files
  asset=ws.create_asset(project["id"],before,None,"画册",None)
  query=f"/api/search?q=IMG&project_id={project['id']}"
  def get(suffix):
   return self.client.get(query+suffix,headers=self.headers)
  def switch(*args):
   self.assertEqual(args[-1],[before["id"]])
   ws.add_version(asset["id"],after,"V2","",None)
   return [self.hit(before),self.hit(after)]
  model=state.search.multimodal
  with patch.object(model,'scene_search',side_effect=switch):
   self.assertEqual([r["id"] for r in get('&scene=true').json()['results']],[after["id"]])
  with patch.object(model,'enabled',False):
   self.assertEqual(get('&scene=true').status_code,409)
   full=get('&semantic=false&precise=false')
   self.assertEqual([r['id'] for r in full.json()['results']],[after['id']])
  with patch.object(model,'scene_search',side_effect=RuntimeError('unavailable')):
   self.assertEqual(get('&scene=true').status_code,503)
  with patch.object(model,'scene_search',return_value=[]):
   with patch.object(ws,'access_role',side_effect=['viewer',None]):
    self.assertEqual(get('&scene=true').status_code,404)
   self.assertEqual(get('&scene=true&kind=audio').status_code,400)
   self.assertEqual(get('&scene=true&date_from=2099-01-01').json()['empty_reason'],'scope')
  with patch.object(ws,'access_role',side_effect=['viewer',None]):
   self.assertEqual(get('&semantic=false&precise=false').status_code,404)

  ws.update_nas_settings(project['id'],None,False,True)
  self.assertEqual(get('&scene=true').status_code,409)
  self.assertEqual(get('&semantic=false&precise=false').status_code,409)

 def test_similarity_pages_are_stable_when_equal_scores_arrive_in_reverse_order(self):
  for i in range(9):
   Image.new("RGB",(40,30),"blue").save(self.library/f"tie-{i}.jpg")
  scan_library(self.db,self.lib,lambda *_:None,lambda:False)
  source,*others=self.db.fetchall("SELECT * FROM files ORDER BY id")
  # Equal fifth and sixth scores straddle the page boundary. Higher scores win over lower IDs.
  expected=list(reversed(others[6:]))+others[:2]+list(reversed(others[2:6]))
  hits=[self.hit(source,1)]+[self.hit(row,score) for row,score in zip(expected,[.99,.96,.94,.90,.8,.8,.75,.7,.6,.5])]
  shuffled=hits.copy()
  shuffled[5],shuffled[6]=shuffled[6],shuffled[5]
  url=f"/api/files/{source['id']}/visual-similar"
  search=self.main.state.search
  model=search.multimodal
  for indexed,backend in ((True,model.vectors),(False,search.vectors)):
   with self.subTest(indexed=indexed),patch.object(model,'enabled',indexed),patch.object(
       model,'indexed_reference',return_value=[1.0]),patch.object(search.vectors,'representative_vector',return_value=[1.0]),patch.object(
       backend,'search',side_effect=[shuffled,hits]):
    ids=[]
    for offset in (0,5):
     response=self.client.get(url,headers=self.headers,params={'kind':'image','limit':5,'offset':offset})
     self.assertEqual(response.status_code,200,response.text)
     ids.extend(item['id'] for item in response.json()['results'])
    self.assertEqual(ids,[row['id'] for row in expected])

 def test_visual_ties_sorted_before_trimming_merged_batches(self):
  service=self.main.state.search.multimodal
  ids=list(range(2,2002))+[1]
  hits=[[{'score':.9,'payload':{'file_id':3}},{'score':.8,'payload':{'file_id':2}}],
        [{'score':.8,'payload':{'file_id':1}}]]
  with patch.object(service.vectors,'search',side_effect=hits):
   result=service.visual_hits([1.],2,'image',None,ids)
  self.assertEqual([hit['payload']['file_id'] for hit in result],[3,1])

 def test_unavailable_similarity_service_returns_retryable_error(self):
  source=self.files[0]
  with patch.object(self.main.state.search.multimodal,'enabled',False), \
       patch.object(self.main.state.search,'similar',side_effect=self.main.httpx.ConnectError('private backend')):
   result=self.client.get(f"/api/files/{source['id']}/visual-similar",headers=self.headers)
  self.assertEqual(result.status_code,503)
  self.assertEqual(result.json()['detail'],'暂时无法连接素材检索服务，请稍后重试。')
 def test_indexed_similarity_skips_pixels_and_rechecks_metadata(self):
  model=self.main.state.search.multimodal
  source,other=self.files
  url=f"/api/files/{source['id']}/visual-similar"
  def get(**params):
   return self.client.get(url,headers=self.headers,params=params)
  with patch.object(model,'indexed_reference',return_value=[1.0]),patch.object(model,'embed') as embed,patch.object(
      model,'visual_hits',return_value=[self.hit(source),self.hit(other)]) as hits,patch.object(type(model),'image_input') as pixels:
   self.assertEqual([r['id'] for r in get(file_extensions='.JPG').json()['results']],[other['id']])
   self.assertFalse(get(file_extensions='png').json()['results'])
   pixels.assert_not_called()
   embed.assert_not_called()
   def removed(*args):
    self.db.execute("UPDATE files SET status='missing' WHERE id=?",(source['id'],))
    return [self.hit(other)]
   hits.side_effect=removed
   self.assertEqual(get().status_code,409)
   self.assertEqual(get().status_code,409)

 def test_missing_reference_never_uses_an_old_index(self):
  source=self.files[0]
  with patch.object(self.main.state.search.multimodal,'indexed_reference') as reuse:
   self.db.execute("UPDATE libraries SET enabled=0 WHERE id=?",(source['library_id'],))
   result=self.client.get(f"/api/files/{source['id']}/visual-similar",headers=self.headers)
   self.assertEqual(result.status_code,409)
   self.db.execute("UPDATE libraries SET enabled=1 WHERE id=?",(source['library_id'],))
   Path(source["path"]).unlink()
   result=self.client.get(f"/api/files/{source['id']}/visual-similar",headers=self.headers)
   self.assertEqual(result.status_code,409)
   reuse.assert_not_called()

 def test_media_filters_apply_to_library_and_search(self):
  first,second=self.files
  self.db.execute('UPDATE files SET width=2560,height=1440 WHERE id=?',(first['id'],))
  self.db.execute("UPDATE files SET width=1080,height=1920,kind='video',duration=12.5 WHERE id=?",(second['id'],))
  for path,key in [('/api/files','items'),('/api/search?q=IMG&semantic=false&precise=false','results')]:
   def get(**params):
    from urllib.parse import urlencode
    return self.client.get(path+('&' if '?' in path else '?')+urlencode(params),headers=self.headers)
   def ids(**params):return [row['id'] for row in get(**params).json()[key]]
   self.assertEqual(ids(orientation='landscape',min_short_edge=1440,file_extensions='.JPG，png'),[first['id']])
   self.assertEqual(ids(orientation='portrait',min_duration=12.5,max_duration=12.5),[second['id']])
   self.assertFalse(ids(max_size_mib=0))
   self.assertFalse(ids(min_size_mib=1))
   self.assertFalse(ids(max_duration=10))
   self.assertFalse(ids(orientation='square'))
   for bad in [dict(min_size_mib=2,max_size_mib=1),dict(file_extensions='*'),dict(orientation='invalid')]:
    self.assertEqual(get(**bad).status_code,400)

 def test_project_rules_constrain_one_current_asset_for_search_and_similarity(self):
  first,second=self.files
  ws=self.main.state.workspaces
  pid=ws.create_project('初选','','#123456',None)['id']
  folder=ws.create_folder(pid,"入围",None)['id']
  a=ws.create_asset(pid,first,folder,'A',None)
  b=ws.create_asset(pid,second,None,'B',None)
  # Same file in another folder with no rating must not satisfy a mixed rule.
  ws.create_asset(pid,first,None,'A2',None)
  ws.batch_update_assets(pid,[a["id"]],None,['红色','图片'],rating=5)
  ws.batch_update_assets(pid,[b["id"]],None,['图片'],rating=3)
  rules=dict(folder_id=folder,min_rating=5,tags=['红色','图片'])
  def query(project=pid,**filters):
   params=dict(q='IMG',semantic=False,precise=False,project_rules=json.dumps(filters))
   if project:params['project_id']=project
   return self.client.get('/api/search',params=params,headers=self.headers)
  self.assertEqual([r["id"] for r in query(**rules).json()["results"]],[first["id"]])
  self.assertEqual(query(None,**rules).status_code,400)
  self.assertEqual(query(folder_id=2**80).status_code,400)
  self.assertEqual(query(unknown='tag').status_code,400)
  self.assertEqual(query(min_rating=5,max_rating=2).status_code,400)
  self.assertFalse(query(folder_id=folder,max_rating=3).json()['results'])
  self.assertFalse(query(tags=['不存在']).json()['results'])
  with patch.object(self.main.state.search.multimodal,'indexed_reference',return_value=[1.0]),patch.object(
    self.main.state.search.multimodal,'visual_hits',return_value=[self.hit(first),self.hit(second)]):
   def similar():
    return self.client.get(f"/api/files/{second['id']}/visual-similar",params={
      'project_id':pid,'project_rules':json.dumps(rules)},headers=self.headers)
   self.assertEqual([r['id'] for r in similar().json()['results']],[first['id']])
   ws.batch_update_assets(pid,[a['id']],None,[],rating=2)
   self.assertFalse(similar().json()['results'])

 def test_similarity_fallback_filters_without_leaking_other_projects(self):
  state=self.main.state
  source,other=self.files
  ws=state.workspaces
  pid=ws.create_project('范围','','#123456',None)['id']
  ws.create_asset(pid,source,None,'A',None)
  url=f"/api/files/{source['id']}/visual-similar?project_id={pid}"
  def get(suffix=''):
   return self.client.get(url+suffix,headers=self.headers)
  hits=[self.hit(source),self.hit(other)]
  with patch.object(state.search.multimodal,'image_search',return_value=hits):
   self.assertEqual(get().json()['results'],[])
  with patch.object(state.search.multimodal,'enabled',False),patch.object(
      state.search.vectors,'representative_vector',return_value=[1.0]),patch.object(
      state.search.vectors,'search',return_value=hits) as vector:
   self.assertEqual(get().json()['results'],[])
   self.assertEqual(vector.call_args.args[-1],[source['id']])
   ws.create_asset(pid,other,None,'B',None)
   self.assertEqual([r['id'] for r in get().json()['results']],[other['id']])
   self.assertEqual(get('&kind=video').json()['results'],[])
   self.assertEqual(get('&date_to=1990-01-01').json()['results'],[])
   with patch.object(ws,'access_role',side_effect=['viewer',None]):
    self.assertEqual(get().status_code,404)

 def test_search_metadata_batched_and_private(self):
  with patch.object(self.db,"fetchall",wraps=self.db.fetchall) as queries,patch.object(self.main.state,"database",self.db):
   items=[dict(id=i) for i in range(1,101)]
   self.main._personalize_files(items,{"user_id":999})
   self.assertEqual(queries.call_count,2)
   self.assertTrue(all(not r["favorite"] and not r["tags"] for r in items))

 def test_filter_only_album_edit_and_private_scope(self):
  auth=self.client.post('/api/auth/bootstrap',json={'username':'albumowner','password':'TestAlbums2026++','display_name':'制片'})
  headers={'Authorization':'Bearer '+auth.json()['token']}
  url='/api/smart-albums'
  def send(method,path,**kwargs):
   return self.client.request(method,path,headers=headers,**kwargs)
  for body in [{'name':'空条件'}, {'name':'   ','kind':'image'}, {'name':'画面','filters':{'scene':True}},
               {'name':'标签','filters':{'tag':1}}, {'name':'空标签','filters':{'tag':'  '}},
               {'name':'时间','filters':{'date_to':'2026-02-30'}},
               {'name':'收藏','filters':{'favorite':'false'}},
               {'name':'无效','filters':{'library_id':-1}}, {'name':'无效','filters':{'min_short_edge':-1}}]:
   self.assertEqual(send('POST',url,json=body).status_code,400)
  body={'name':'相册','query':'','filters':{'file_extensions':'jpg','library_id':self.lib['id']}}
  first=send('POST',url,json=body).json()
  record=f"{url}/{first['id']}"
  with patch.object(self.main.state.search,'search',side_effect=AssertionError('no FTS')):
   pages=[send('GET',record+'/items',params={'limit':1,'offset':i}).json() for i in (0,1)]
   self.assertEqual([p['has_more'] for p in pages],[True,False])
   self.assertEqual({p['results'][0]['id'] for p in pages},{r['id'] for r in self.files})
   self.assertNotIn('path',pages[0]['results'][0])
   self.assertEqual(send('GET',record+'/items?offset=1040').json()['results'],[])
   self.assertEqual(send('GET','/api/search?q=&kind=image&offset=1040').json()['results'],[])
   self.assertEqual(send('GET','/api/search?q=abc&offset=1040').status_code,422)
  updated={**body,'name':'仅收藏','filters':{'favorite':True},'expected_updated_at':first['updated_at']}
  response=send('PUT',record,json=updated)
  self.assertEqual(response.status_code,200,response.text)
  self.assertEqual(response.json()['id'],first['id'])
  self.assertEqual(send('PUT',record,json=updated).status_code,409)
  self.assertEqual(send('GET',record+'/items').json()['total'],0)
  self.db.set_favorite(first['user_id'],self.files[0]['id'],True)
  self.assertEqual(send('GET',record+'/items').json()['total'],1)
  with patch.object(self.main,'_personal_user_id',return_value=first['user_id']+1):
   self.assertEqual(send('PUT',record,json=updated).status_code,404)
   self.assertEqual(send('GET',record+'/items').status_code,404)
  with patch.object(self.main,'_library_ids',return_value=[]):
   self.assertEqual(send('GET',record+'/items').json()['total'],0)
  self.db.execute('UPDATE libraries SET enabled=0 WHERE id=?',(self.lib['id'],))
  self.assertEqual(send('GET',record+'/items').json()['results'],[])

 def test_saved_scene_scope_is_checked_on_every_read(self):
  login=self.client.post('/api/auth/bootstrap',json={'username':'sceneowner','password':'SceneTest2026++','display_name':'制片'})
  headers={'Authorization':'Bearer '+login.json()['token']}
  state=self.main.state
  pid=self.client.post('/api/projects',headers=headers,json={'name':'相册'}).json()['id']
  state.workspaces.create_asset(pid,self.files[1],None,'定稿',None)
  owner=self.db.fetchone("SELECT id FROM users WHERE username='sceneowner'")['id']
  self.db.set_favorite(owner,self.files[1]['id'],True)
  self.db.set_file_tags(owner,self.files[1]['id'],['待审'])
  data={'name':'蓝色','query':'蓝色','kind':'image','filters':{'scene':True,'project_id':pid,'favorite':True,'tag':'待审','min_score':.4}}
  album=self.client.post('/api/smart-albums',json=data,headers=headers)
  self.assertEqual(album.status_code,201,album.text)
  url=f"/api/smart-albums/{album.json()['id']}/items"
  with patch.object(state.search.multimodal,'scene_search',return_value=[self.hit(r) for r in self.files]):
   result=self.client.get(url,headers=headers).json()
   self.assertEqual([r['id'] for r in result['results']],[self.files[1]['id']])
   self.assertEqual(result['results'][0]['tags'],['待审'])
   self.assertTrue(result['results'][0]['favorite'])
   self.db.set_favorite(owner,self.files[1]['id'],False)
   self.assertEqual(self.client.get(url,headers=headers).json()['results'],[])
   with patch.object(state.workspaces,'access_role',return_value=None):
    self.assertEqual(self.client.get(url,headers=headers).status_code,404)
    self.assertEqual(self.client.post('/api/smart-albums',json=data,headers=headers).status_code,404)

 def test_visual_project_rechecks_cover_and_access_after_inference(self):
  state=self.main.state
  ws=state.workspaces
  project=ws.create_project("定稿", "", "#123456", None)
  before,after=self.files
  asset=ws.create_asset(project["id"],before,None,"画册",None)
  url=f"/api/search/image?kind=visual&project_id={project['id']}"
  data=(self.library/'IMG_001.jpg').read_bytes()
  def request():
   return self.client.post(url,content=data,headers=self.headers)
  def change_cover(*args):
   self.assertEqual(args[-1],[before["id"]])
   ws.add_version(asset["id"],after,"V2","",None)
   return [self.hit(before),self.hit(after)]
  with patch.object(state.search.multimodal,'image_search',side_effect=change_cover):
   response=request()
   self.assertEqual(response.status_code,200,response.text)
   self.assertEqual([item["id"] for item in response.json()["results"]],[after["id"]])
  with patch.object(state.search.multimodal,'image_search',return_value=[self.hit(after)]):
   with patch.object(ws,'access_role',side_effect=["viewer",None]):
    self.assertEqual(request().status_code,404)
 def test_image_api_crop_validation_permissions_and_invalid_content(self):
  state=self.main.state
  with patch.object(state.search.multimodal,'image_search',return_value=[self.hit(self.files[0])]) as query:
   data=(self.library/'IMG_001.jpg').read_bytes()
   r=self.client.post('/api/search/image?left=.25&top=.25&right=.75&bottom=.75',content=data,headers=self.headers)
   self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['results'][0]['id'],self.files[0]['id']);query.assert_called_once()
   self.assertEqual(self.client.post('/api/search/image?left=.9&right=.1',content=data,headers=self.headers).status_code,400)
   self.assertEqual(self.client.post('/api/search/image',content=b'not an image',headers=self.headers).status_code,400)
   self.assertEqual(self.client.post('/api/search/image',content=data).status_code,401)
 def test_policy_endpoint_rejects_invalid_order_and_preserves_pause(self):
  r=self.client.put('/api/index/multimodal/policy',json={'paused':True,'order':'oldest'},headers=self.headers);self.assertEqual(r.status_code,200,r.text)
  r=self.client.get('/api/index/status',headers=self.headers);self.assertTrue(r.json()['multimodal']['policy']['paused'])
  self.assertEqual(self.client.put('/api/index/multimodal/policy',json={'order':'invalid'},headers=self.headers).status_code,400)
 def test_recovery_endpoints_require_admin_and_reject_paths(self):
  self.assertEqual(self.client.get('/api/operations/recovery').status_code,401)
  self.assertEqual(self.client.post('/api/operations/recovery/not-a-bundle/verify',headers=self.headers).status_code,409)
  state=self.main.state;state.tasks.quiescing=True
  self.assertEqual(self.client.post('/api/index/multimodal/retry',headers=self.headers).status_code,503)
  state.tasks.quiescing=False
 def test_individual_media_retry_preserves_other_terminal_failures(self):
  service=self.main.state.search.multimodal
  for file in self.files:
   with service._state() as db:
    db.execute('INSERT INTO media_index VALUES (?,?,?,?,?,?,?)',(file['id'],service.signature(file),'error',0,'','test',1))
    db.execute('INSERT INTO retry_state VALUES (?,?,?,?)',(file['id'],3,0,1))
  target=self.files[0]['id'];other=self.files[1]['id']
  self.assertEqual(self.client.post(f'/api/index/multimodal/{target}/retry').status_code,401)
  response=self.client.post(f'/api/index/multimodal/{target}/retry',headers=self.headers)
  self.assertEqual(response.status_code,200,response.text)
  with service._state() as db:
   self.assertEqual(db.execute('SELECT status FROM media_index WHERE file_id=?',(target,)).fetchone()[0],'pending')
   self.assertEqual(db.execute('SELECT terminal FROM retry_state WHERE file_id=?',(other,)).fetchone()[0],1)
  self.assertEqual(self.client.post('/api/index/multimodal/9999/retry',headers=self.headers).status_code,404)
 def test_clip_api_rejects_image_and_bad_intervals(self):
  file=self.files[0];r=self.client.post(f"/api/files/{file['id']}/clips",json={'start':0,'end':2},headers=self.headers);self.assertEqual(r.status_code,400)
  self.db.execute("UPDATE files SET kind='video',duration=5 WHERE id=?",(file['id'],))
  self.assertEqual(self.client.post(f"/api/files/{file['id']}/clips",json={'start':3,'end':2},headers=self.headers).status_code,400)
  self.assertEqual(self.client.post(f"/api/files/{file['id']}/clips",json={'start':0,'end':6},headers=self.headers).status_code,400)
  self.assertEqual(self.client.get('/api/clips/999999',headers=self.headers).status_code,404)
 def test_native_downloads_use_existing_artifact_permissions(self):
  from app.security import hash_password
  user=self.db.create_user('export-qa','export-qa',hash_password('TestPassword123'),'admin',[])
  login=self.client.post('/api/auth/login',json={'username':'export-qa','password':'TestPassword123'})
  self.assertEqual(login.status_code,200,login.text)
  headers={'Authorization':'Bearer '+login.json()['token']}
  service=self.main.state.productivity
  artifact=service.create_artifact('原生导出测试','report',user['id'])
  with patch.object(service.ai,'generate_artifact',return_value='# 原生导出测试\n\n中文内容及最后一行。'):
   version=service.generate_artifact_version(artifact['id'],'test',[self.files[0]['id']],user['id'])
  for fmt,signature in [('docx',b'PK'),('pptx',b'PK'),('pdf',b'%PDF')]:
   url=f"/api/artifacts/{artifact['id']}/versions/{version['id']}/download?format={fmt}"
   response=self.client.get(url,headers=headers);self.assertEqual(response.status_code,200,response.text[:200] if response.status_code!=200 else '');self.assertTrue(response.content.startswith(signature));self.assertEqual(self.client.get(url).status_code,401)

class BackupCoordinationTests(unittest.TestCase):
 setUp=ImprovementsTests.setUp
 tearDown=ImprovementsTests.tearDown
 def test_fresh_backup_appearing_while_quiescing_is_not_recaptured(self):
  import asyncio
  from app.services.tasks import TaskManager
  cfg=replace(self.cfg,automatic_backup_enabled=True,automatic_backup_interval_hours=24)
  manager=TaskManager(self.db,cfg,LocalAIClient(cfg),Mock())
  manager.running_workers=1;appeared=False
  def bundles():return [{'age_seconds':0}] if appeared else []
  manager.recovery=Mock();manager.recovery.list.side_effect=bundles
  manager.recovery.multimodal.status.return_value={'total_media':2,'pending_files':2}
  async def sleep(seconds):
   nonlocal appeared
   if seconds==.2:appeared=True;manager.running_workers=0
   if seconds==3600:raise asyncio.CancelledError()
  with patch('app.services.tasks.asyncio.sleep',sleep):
   asyncio.run(manager._run_automatic_backup(manager.backup_schedule()))
  manager.recovery.create.assert_not_called();self.assertFalse(manager.quiescing)
