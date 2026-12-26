"""Design previews: package isolation, coordinates, cancellation and source safety."""
import hashlib
import os
from pathlib import Path
import sys
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch, Mock
from zipfile import ZipFile
from lxml import etree
from pypdf import PdfReader
from app.services.design_documents import sanitize_idml, safe_xml, render_design_pdf, _run
from app.services.scanner import file_kind, MODEL_EXTENSIONS


def _design_tools(executable):
    # Isolate discovery from libraries that also call shutil.which, including pypdf.
    tools = Mock(wraps=shutil)
    tools.which.return_value = executable
    return patch('app.services.design_documents.shutil', tools)


def package(path, extra=None):
    content = {
        "designmap.xml": '<Document xmlns:p="urn:pack"><p:Preferences src="Resources/Preferences.xml"/><p:Spread src="Spreads/p.xml"/></Document>',
        "Resources/Preferences.xml": '<Preferences/>',
        "Resources/Fonts.xml": '<Fonts><FontFamily><Font FontStyleName="Regular" PostScriptName="Missing-Font"/></FontFamily></Fonts>',
        "Spreads/p.xml": '<Root><Spread><Page GeometricBounds="0 0 800 600" ItemTransform="1 0 0 1 0 0"/><Rectangle ItemTransform="1 0 0 1 80 100"><Link LinkResourceURI="file:///etc/passwd"/><Script>danger()</Script></Rectangle></Spread></Root>',
    }
    content.update(extra or {})
    with ZipFile(path, "w") as z:
        for name, value in content.items(): z.writestr(name, value)


class DesignDocumentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
    def tearDown(self): self.temp.cleanup()

    def test_formats_are_classified_for_actual_preview_paths(self):
        for ext in ['.cdr', '.idml', '.indd']: self.assertEqual(file_kind(ext), 'document')
        for ext in ['.dwg', '.blend', '.usdc']:
            self.assertIn(ext, MODEL_EXTENSIONS)
            self.assertEqual(file_kind(ext), 'other')

    def test_idml_removes_external_content_preserves_font_map_and_centers_page(self):
        source, target = self.root/'a.idml', self.root/'b.idml'; package(source)
        before = source.read_bytes()
        sanitize_idml(source, target, {'WenQuanYiZenHei'})
        with ZipFile(target) as z:
            root = etree.fromstring(z.read('Spreads/p.xml'))
            self.assertEqual(root.find('.//Rectangle').get('ItemTransform'), '1.0 0.0 0.0 1.0 -220.0 -300.0')
            self.assertIsNone(root.find('.//Link')); self.assertIsNone(root.find('.//Script'))
            self.assertEqual(etree.fromstring(z.read('Resources/Fonts.xml')).find('.//Font').get('PostScriptName'), 'WenQuanYiZenHei')
            prefs = etree.fromstring(z.read('Resources/Preferences.xml')).find('DocumentPreference')
            self.assertEqual((float(prefs.get('PageWidth')), float(prefs.get('PageHeight'))), (600,800))
        self.assertEqual(source.read_bytes(), before)

    def test_idml_package_rejects_escape_remote_sources_duplicates_and_dtd(self):
        for extra in [{'../secret.xml':'<x/>'}, {'designmap.xml':'<Document src="https://example.test/a.xml"/>'}, {'Spreads/p.xml':'<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x>&e;</x>'}]:
            package(self.root/'a.idml', extra)
            with self.assertRaises(ValueError): sanitize_idml(self.root/'a.idml',self.root/'b.idml')
        package(self.root/'a.idml')
        import warnings
        with warnings.catch_warnings(), ZipFile(self.root/'a.idml','a') as z:
            warnings.simplefilter('ignore'); z.writestr('designmap.xml','<x/>')
        with self.assertRaises(ValueError): sanitize_idml(self.root/'a.idml',self.root/'b.idml')

    def test_idml_master_does_not_consume_page_limit(self):
        from app.services.design_documents import MAX_PAGES
        for amount in [MAX_PAGES, MAX_PAGES + 1]:
            package(self.root / 'book.idml', {
                'Spreads/p.xml': '<Root>' + '<Page/>' * amount + '</Root>',
                'MasterSpreads/master.xml': '<Root><Page/></Root>',
            })
            if amount == MAX_PAGES:
                sanitize_idml(self.root / 'book.idml', self.root / 'ready.idml')
            else:
                with self.assertRaisesRegex(ValueError, '页'):
                    sanitize_idml(self.root / 'book.idml', self.root / 'rejected.idml')

    def test_invalid_page_bounds_and_xml_are_rejected(self):
        package(self.root/'a.idml',{'Spreads/p.xml':'<Root><Spread><Page GeometricBounds="0 0 nan 600"/></Spread></Root>'})
        with self.assertRaises(ValueError): sanitize_idml(self.root/'a.idml',self.root/'b.idml')
        with self.assertRaises(ValueError): safe_xml(b'x'*(8*1024*1024+1))

    def test_cdr_physical_size_is_bounded_and_original_is_unchanged(self):
        source = self.root/'drawing.cdr'; source.write_bytes(b'fixture')
        svg=b'<html xmlns="http://www.w3.org/1999/xhtml"><svg xmlns="http://www.w3.org/2000/svg" width="8in" height="12in" viewBox="0 0 600 900"><rect x="20" y="20" width="100" height="100" fill="red"/></svg></html>'
        def invoke(command, stage, cancelled, stdout=None, **kw): stdout.write(svg)
        with _design_tools('/fake/cdr2xhtml'),patch('app.services.design_documents._run',side_effect=invoke):
            out=render_design_pdf(source,self.root/'result.pdf')
        page=PdfReader(out).pages[0]; self.assertEqual(len(PdfReader(out).pages),1)
        self.assertLessEqual(float(page.mediabox.height),2000)
        self.assertAlmostEqual(float(page.mediabox.width)/float(page.mediabox.height),2/3,places=2)
        self.assertEqual(source.read_bytes(),b'fixture')

    def test_cdr_external_image_is_rejected(self):
        source=self.root/'a.cdr';source.write_bytes(b'fixture')
        def invoke(command,stage,cancelled,stdout=None,**kw): stdout.write(b'<x><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><image href="file:///etc/passwd"/></svg></x>')
        with _design_tools('/fake'),patch('app.services.design_documents._run',side_effect=invoke),self.assertRaises(ValueError):
            render_design_pdf(source,self.root/'result.pdf')
        self.assertFalse((self.root/'result.pdf').exists())

    def test_cancelled_preview_does_not_publish_a_pdf(self):
        source=self.root/'a.indd';source.write_bytes(b'fixture')
        with self.assertRaises(InterruptedError): render_design_pdf(source,self.root/'result.pdf',lambda:True)
        self.assertFalse((self.root/'result.pdf').exists())
        self.assertEqual(source.read_bytes(),b'fixture')

    def test_invalid_indd_never_publishes_a_partial_document(self):
        source=self.root/'a.indd';source.write_bytes(b'not an InDesign document')
        with _design_tools('/fake/scribus'),self.assertRaisesRegex(ValueError,'InDesign'):
            render_design_pdf(source,self.root/'result.pdf')
        self.assertFalse((self.root/'result.pdf').exists())
        self.assertEqual(list(self.root.glob('.design-*')),[])

    def test_design_watermarks_use_converted_pdf_and_preserve_original(self):
        from app.config import settings as base_settings
        from dataclasses import replace
        from app.services.office_preview import office_pdf_path
        from app.services.share_watermarks import watermark_copy, render_watermark
        from pypdf import PdfWriter
        settings=replace(base_settings,data_dir=self.root/'data',cache_dir=self.root/'cache')
        for ext in ['.cdr','.idml','.indd']:
            source=self.root/('sample'+ext);source.write_bytes(b'original fixture')
            pdf=office_pdf_path(settings,source);pdf.parent.mkdir(parents=True,exist_ok=True)
            writer=PdfWriter()
            writer.add_blank_page(width=600,height=800)
            writer.add_blank_page(width=600,height=800).rotate(90)
            writer.write(pdf)
            before = pdf.read_bytes()
            database=Mock();database.get_file.return_value={'path':str(source)}
            copy=watermark_copy(database,settings,{'id':1,'watermark_text':'REVIEW','options':{}},{'id':2,'file_id':3,'kind':'document'})
            self.assertEqual(copy.source,pdf);self.assertEqual(copy.kind,'pdf')
            render_watermark(copy)
            pages = PdfReader(copy.destination).pages
            self.assertEqual([(int(p.mediabox.width), int(p.mediabox.height)) for p in pages],
                             [(600, 800), (800, 600)])
            self.assertTrue(all(p.rotation == 0 and p.get_contents().get_data() for p in pages))
            self.assertEqual(pdf.read_bytes(), before)
            self.assertNotEqual(copy.destination.read_bytes(),pdf.read_bytes())
            self.assertEqual(source.read_bytes(),b'original fixture')

    def test_child_environment_is_private_and_cancel_terminates_process(self):
        output=self.root/'environment.txt'
        with patch.dict(os.environ,{'NAS_AI_TEST_SECRET':'synthetic-only'}):
            _run([sys.executable,'-c','import os,pathlib;pathlib.Path("environment.txt").write_text(str(os.environ.get("NAS_AI_TEST_SECRET")))'],self.root,lambda:False)
        self.assertEqual(output.read_text(),'None')
        started=time.monotonic()
        with self.assertRaises(InterruptedError):
            _run([sys.executable,'-c','import time;time.sleep(30)'],self.root,lambda:True)
        self.assertLess(time.monotonic()-started,5)

if __name__=='__main__':unittest.main()
