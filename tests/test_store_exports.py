"""Round-trip the store app's AI artifact downloads without running an AI model."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile
import io
import json
import os
import tempfile
import unittest

from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pptx import Presentation
from pypdf import PdfReader

from app.services.artifact_exports import export_artifact


class StoreExportsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root / 'cache'
        self.source = self.root / 'v001-secret-title.md'
        self.content = '# 工作小结\n\n| 项目 | 数量 |\n| --- | --- |\n| 照片 | 7 |\n\n' + (
            '请核对原始凭证与数据。\n\n' * 50) + '最后一行。\n'
        self.source.write_text(self.content, encoding='utf-8')
        self.operator = '中文 & "studio" <NAS>'
        env = patch.dict(os.environ, NAS_AI_STORE_BUILD='1', NAS_AI_CONTENT_PRODUCER=self.operator)
        env.start()
        self.addCleanup(env.stop)

    def export(self, fmt, version='4/17'):
        return export_artifact(self.source, '用户成果', fmt, self.cache, version_key=version)[0]

    def read_fields(self, fmt, content):
        if fmt == 'md':
            front, body = content.decode().split('\n---\n', 1)
            self.assertTrue(front.startswith('---\nAIGC:\n'))
            self.assertIn('AI生成', body.splitlines()[1])
            self.assertTrue(body.endswith(self.content))
            return {k.strip(): json.loads(v) for k, v in
                    (row.split(': ', 1) for row in front.splitlines()[2:])}
        if fmt == 'pdf':
            doc = PdfReader(io.BytesIO(content), strict=True)
            self.assertGreater(len(doc.pages), 1)
            texts = [page.extract_text() for page in doc.pages]
            self.assertTrue(all('AI生成' in page for page in texts))
            self.assertIn('最后一行', texts[-1])
            return json.loads(doc.metadata['/AIGC'])
        with ZipFile(io.BytesIO(content)) as archive:
            props = ET.fromstring(archive.read('docProps/custom.xml'))
            item, = [node for node in props if node.get('name') == 'AIGC']
            self.assertTrue(item[0].tag.endswith('docPropsVTypes}lpwstr'))
            rels = ET.fromstring(archive.read('_rels/.rels'))
            rel, = [r for r in rels if r.get('Type').endswith('/custom-properties')]
            self.assertEqual(rel.get('Target').lstrip('/'), 'docProps/custom.xml')
            content_types = ET.fromstring(archive.read('[Content_Types].xml'))
            self.assertTrue(any(t.get('PartName') == '/docProps/custom.xml' and
                                t.get('ContentType').endswith('.custom-properties+xml') for t in content_types))
        if fmt == 'docx':
            word = Document(io.BytesIO(content))
            self.assertIn('AI生成', word.paragraphs[0].text)
            self.assertIn('AI生成', word.sections[0].footer.paragraphs[0].text)
            self.assertEqual(word.tables[0].cell(1, 1).text, '7')
            self.assertEqual(word.paragraphs[-1].text, '最后一行。')
        else:
            slides = Presentation(io.BytesIO(content)).slides
            texts = [''.join(s.text for s in slide.shapes if s.has_text_frame) for slide in slides]
            self.assertGreater(len(texts), 1)
            self.assertTrue(all('AI生成' in text for text in texts))
            self.assertIn('最后一行。', texts[-1])
        return json.loads(item[0].text)

    def test_authorized_http_downloads_have_consistent_marks(self):
        from app import main
        api = FastAPI()
        api.add_api_route('/{artifact_id}/{version_id}', main.download_artifact_version, methods=['GET'])
        api.dependency_overrides[main.require_auth] = lambda: {'user_id': 22, 'role': 'member'}
        productivity = Mock()
        productivity.artifact_file.return_value = self.source
        productivity.artifact.return_value = {'title': '用户成果'}
        records = []
        with patch.object(main, 'state', SimpleNamespace(productivity=productivity)), \
                patch.object(main, 'settings', SimpleNamespace(cache_dir=self.cache)), TestClient(api) as client:
            for fmt in ('md', 'docx', 'pptx', 'pdf'):
                with self.subTest(fmt=fmt):
                    response = client.get('/4/17', params={'format': fmt} if fmt != 'md' else {})
                    self.assertEqual(response.status_code, 200)
                    self.assertIn('attachment', response.headers['content-disposition'])
                    productivity.artifact_file.assert_called_with(4, 17, 22, False)
                    records.append(self.read_fields(fmt, response.content))
            productivity.artifact_file.return_value = None
            self.assertEqual(client.get('/4/17').status_code, 404)
        self.assertEqual(len(records), 4)
        self.assertTrue(all(record == records[0] for record in records))
        doc_id = records[0]['ProduceID']
        self.assertRegex(doc_id, r'^[a-f0-9]{64}$')
        self.assertEqual(records[0], dict(Label='1', ContentProducer=self.operator,
            ContentPropagator=self.operator, ProduceID=doc_id, PropagateID=doc_id,
            ReservedCode1='', ReservedCode2=''))
        self.assertEqual(self.source.read_text(encoding='utf-8'), self.content)

    def test_store_cache_does_not_reuse_unmarked_files_or_other_versions(self):
        for fmt in ('md', 'docx', 'pptx', 'pdf'):
            with self.subTest(fmt=fmt):
                with patch.dict(os.environ, NAS_AI_STORE_BUILD='0'):
                    old = self.export(fmt)
                    if fmt == 'md':
                        self.assertEqual(old, self.source)
                    elif fmt == 'pdf':
                        self.assertNotIn('/AIGC', PdfReader(old).metadata)
                    else:
                        with ZipFile(old) as z:
                            self.assertNotIn('docProps/custom.xml', z.namelist())
                marked = self.export(fmt)
                self.assertNotEqual(old, marked)
                self.assertEqual(marked, self.export(fmt))
                self.assertEqual(marked.stat().st_mode & 0o777, 0o600)
                self.assertNotEqual(marked, self.export(fmt, '4/18'))
        self.assertFalse(list(self.cache.glob('*.part.*')))

    def test_content_and_provider_change_identity(self):
        with patch.dict(os.environ, NAS_AI_CONTENT_PRODUCER=''):
            initial = self.read_fields('md', self.export('md').read_bytes())
            self.assertEqual(initial['ContentProducer'], 'NAS AI Space')
        other = self.read_fields('md', self.export('md').read_bytes())
        self.assertNotEqual(initial['ProduceID'], other['ProduceID'])
        self.content += '更正。\n'
        self.source.write_text(self.content, encoding='utf-8')
        revision = self.read_fields('md', self.export('md').read_bytes())
        self.assertNotEqual(revision['ProduceID'], other['ProduceID'])
