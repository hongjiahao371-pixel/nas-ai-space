import io
import json
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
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

    def replace_archive(self, root, items):
        with zipfile.ZipFile(self.source, 'w') as archive:
            archive.writestr('pack.json', json.dumps({'folder': root, 'images': items}))
            for i, item in enumerate(items):
                directory = f"{item['id']}.info/"
                archive.writestr(directory + 'metadata.json', json.dumps(item))
                archive.writestr(directory + item['name'] + '.txt', f'original {i}')
                archive.writestr(directory + item['name'] + '_thumbnail.png', 'thumbnail')
        library = self.db.fetchone('SELECT * FROM libraries WHERE path=?', (str(self.settings.upload_root),))
        scan_library(self.db, library, lambda *_: None, lambda: False)
        _, _, self.revision = project_eagle_source(self.db, self.settings, self.version, self.user)

    def test_real_manifest_shape_same_names_and_empty_folders(self):
        self.replace_archive(
            {'id': 'r', 'name': 'story', 'children': [
                {'id': 'a', 'name': 'Draft'}, {'id': 'b', 'name': 'Final'}, {'id': 'c', 'name': 'Empty'}]},
            [{'id': 'x', 'name': 'Poster', 'ext': 'txt', 'folders': ['a', 'b'], 'tags': ['客户'],
              'palettes': [{'color': [18, 52, 86]}], 'rating': 4},
             {'id': 'y', 'name': 'Poster', 'ext': 'txt', 'folders': ['b'], 'rating': 1},
             {'id': 'z', 'name': 'Removed', 'ext': 'txt', 'isDeleted': True}])
        self.assertEqual(self.collect()['assets_added'], 3)
        self.assertEqual(self.collect()['assets_added'], 0)
        folders = {f['name']: f for f in self.ws.list_folders(self.project)}
        self.assertEqual(set(folders), {'story', 'Draft', 'Final', 'Empty'})
        for name, count in (('Draft', 1), ('Final', 2), ('Empty', 0)):
            self.assertEqual(folders[name]['parent_id'], folders['story']['id'])
            self.assertEqual(folders[name]['asset_count'], count)
        rows = self.db.fetchall("""SELECT a.rating AS rating, v.file_id AS file_id, p.colors_json AS colors, t.name AS tag
            FROM assets a JOIN asset_versions v ON v.id=a.cover_version_id
            LEFT JOIN asset_palettes p ON a.id=p.asset_id LEFT JOIN project_asset_tags t ON t.asset_id=a.id
            WHERE a.project_id=? AND a.title='Poster' ORDER BY a.rating""", (self.project,))
        self.assertEqual([r['rating'] for r in rows], [1, 4, 4])
        self.assertEqual(len({r['file_id'] for r in rows}), 2)
        for row in rows[1:]:
            self.assertEqual((json.loads(row['colors']), row['tag']), (['#123456'], '客户'))

    def test_cancel_during_insert_restores_entire_package(self):
        insert = WorkspaceService._insert_imported_asset

        def interrupted(*args, **kwargs):
            insert(*args, **kwargs)
            raise InterruptedError

        with patch.object(WorkspaceService, '_insert_imported_asset', interrupted):
            with self.assertRaises(InterruptedError):
                self.collect()
        self.assertEqual(self.ws.list_folders(self.project), [])
        self.assertEqual(self.db.fetchall('SELECT * FROM project_eagle_imports'), [])
        self.assertEqual(self.collect()['assets_added'], 1)

    def test_conflicting_root_is_not_reused_even_for_simultaneous_create(self):
        original = self.settings.upload_root / 'other.txt'
        original.write_text('a separate original')
        library = self.db.fetchone('SELECT * FROM libraries WHERE path=?', (str(self.settings.upload_root),))
        scan_library(self.db, library, lambda *_: None, lambda: False)
        file = self.db.fetchone('SELECT * FROM files WHERE path=?', (str(original),))
        barrier = Barrier(2)

        def create(importing):
            barrier.wait(timeout=5)
            try:
                if importing:
                    self.ws.import_eagle_package(self.project, self.user, None, 'example', 'Story',
                                                 [('Empty',)], [(file, None)], lambda: False)
                else:
                    self.ws.create_folder(self.project, 'story', None)
                return 'created'
            except ValueError as error:
                return str(error)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(create, [True, False]))
        self.assertEqual(results.count('created'), 1, results)
        self.assertTrue(any('同' in result for result in results))
        roots = [f for f in self.ws.list_folders(self.project) if f['parent_id'] is None]
        self.assertEqual(len(roots), 1)
        if roots[0]['name'] == 'story':
            self.assertEqual(self.db.fetchall('SELECT * FROM project_eagle_imports'), [])
        else:
            self.assertEqual(roots[0]['asset_count'], 1)

    def test_no_importable_items_preserves_existing_tree(self):
        self.replace_archive({'id': 'r', 'name': 'Deleted'}, [
            {'id': 'z', 'name': 'gone', 'ext': 'txt', 'isDeleted': True}])
        with self.assertRaisesRegex(ValueError, '没有可导入的原件'):
            self.collect()
        self.assertEqual(self.ws.list_folders(self.project), [])
        self.assertEqual(self.db.fetchall('SELECT * FROM project_eagle_imports'), [])

    def test_inbox_expands_container_zip_but_keeps_eagle_zip_original(self):
        self.settings.ingest_root = self.settings.upload_root / 'inbox'
        inbox = self.settings.ingest_root / f'project-{self.project}'
        inbox.mkdir(parents=True)
        original = io.BytesIO()
        with zipfile.ZipFile(original, 'w') as archive:
            archive.writestr('notes.txt', 'part of the original archive')
        with zipfile.ZipFile(self.source, 'w') as eagle:
            eagle.writestr('pack.json', json.dumps({'folder': {'id': 'r', 'name': 'story'}, 'images': [
                {'id': 'x', 'name': 'delivery', 'ext': 'zip', 'folders': ['r']},
            ]}))
            eagle.writestr('x.info/delivery.zip', original.getvalue())
        with zipfile.ZipFile(inbox / 'incoming.zip', 'w') as container:
            container.write(self.source, 'story.eaglepack')
            container.writestr('guide.txt', 'read me')
        for added in (2, 0):
            result = collect_project_inbox(self.db, self.settings, self.project, self.user,
                                           lambda *_: None, lambda: False)
            self.assertEqual(result['assets_added'], added)
            self.assertEqual(result['packages_extracted'], 2)
        file = self.db.fetchone("SELECT f.path FROM files f JOIN asset_versions v ON v.file_id=f.id "
                                "JOIN assets a ON a.id=v.asset_id WHERE a.project_id=? AND a.title='delivery'",
                                (self.project,))
        self.assertEqual(Path(file['path']).read_bytes(), original.getvalue())
        self.assertFalse(list(inbox.rglob('delivery-import')))
