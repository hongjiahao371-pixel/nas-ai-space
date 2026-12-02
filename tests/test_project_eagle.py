import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from app.database import Database
from app.services.ingest import collect_project_inbox, project_eagle_source
from app.services.scanner import scan_library
from app.services.workspaces import WorkspaceService


class SavedEagleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        uploads = root / 'uploads'
        uploads.mkdir()
        self.settings = SimpleNamespace(upload_root=uploads, scan_roots=(uploads,), max_upload_bytes=1024**2)
        self.db = Database(root / 'project.db')
        self.db.initialize()
        self.ws = WorkspaceService(self.db)
        self.user = self.db.create_user('editor', 'Editor', 'fixture', 'member', [])['id']
        self.project = self.ws.create_project('QA', '', '#123456', self.user)['id']
        self.source = uploads / 'story.eaglepack'
        with zipfile.ZipFile(self.source, 'w') as archive:
            archive.writestr('notes.txt', 'content')
        lib = self.db.create_library('uploads', str(uploads))
        scan_library(self.db, lib, lambda *_: None, lambda: False)
        file = self.db.fetchone('SELECT * FROM files WHERE path=?', (str(self.source),))
        self.asset = self.ws.create_asset(self.project, file, None, 'story', self.user)
        self.version = self.asset['cover_version_id']
        _, _, self.revision = project_eagle_source(self.db, self.settings, self.version, self.user)

    def collect(self, **kwargs):
        return collect_project_inbox(self.db, self.settings, self.project, self.user, lambda *_: None,
                                     kwargs.pop('cancelled', lambda: False), eagle_version_id=self.version,
                                     source_revision=self.revision, **kwargs)

    def test_cancelled_unpack_and_repeat_import(self):
        original = self.source.read_bytes()
        with self.assertRaises(InterruptedError):
            self.collect(cancelled=lambda: True)
        self.assertFalse(list(self.settings.upload_root.rglob('.nas-ai-import-*')))
        self.assertFalse(list(self.settings.upload_root.rglob('contents')))
        self.assertEqual(self.collect()['assets_added'], 1)
        self.assertEqual(self.collect()['assets_added'], 0)
        self.assertEqual(self.source.read_bytes(), original)

    def test_moved_version_rejects_stale_queue(self):
        folder = self.ws.create_folder(self.project, 'new', None)['id']
        self.db.execute('UPDATE assets SET folder_id=? WHERE id=?', (folder, self.asset['id']))
        with self.assertRaisesRegex(ValueError, '目录已变化'):
            self.collect()
        self.assertEqual(self.collect(folder_id=folder)['assets_added'], 1)

    def test_permission_is_rechecked_by_worker(self):
        another = self.db.create_user('another', 'Another', 'fixture', 'member', [])['id']
        self.ws.set_member(self.project, another, 'editor')
        self.user = another
        self.ws.remove_member(self.project, another)
        with self.assertRaises(PermissionError):
            self.collect()
        self.assertFalse((self.settings.upload_root / 'eagle-imports').exists())
