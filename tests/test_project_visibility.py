import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.database import Database
from app.services.workspaces import WorkspaceService


class ProjectVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db = Database(Path(self.directory.name) / 'project.db')
        self.db.initialize()
        self.projects = WorkspaceService(self.db)
        self.owner = self.db.create_user('owner', 'Owner', 'fixture', 'owner', [])['id']
        self.member = self.db.create_user('member', 'Member', 'fixture', 'member', [])['id']

    def test_public_creation_is_atomic_and_optional(self):
        private = self.projects.create_project('Private', '', '#123456', self.owner)
        public = self.projects.create_project('Public', '', '#123456', self.owner, all_members=True)
        self.assertEqual(self.projects.access_role(private['id'], self.member), '')
        self.assertEqual(self.projects.access_role(public['id'], self.member), 'viewer')
        self.db.execute("""CREATE TRIGGER simulate_failure BEFORE INSERT ON project_nas_settings
                           BEGIN SELECT RAISE(ABORT, 'fixture failure'); END""")
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            self.projects.create_project('Rolled back', '', '#123456', self.owner, all_members=True)
        self.assertIsNone(self.db.fetchone("SELECT id FROM projects WHERE name='Rolled back'"))

    def test_visibility_only_changes_implicit_access(self):
        pid = self.projects.create_project('Project', '', '#123456', self.owner)['id']
        self.projects.update_nas_settings(pid, Path(self.directory.name), False, True)
        previous = self.projects.nas_settings(pid)
        self.projects.set_member(pid, self.member, 'editor')
        for public in [True, True, False, False]:
            self.projects.set_visibility(pid, public)
            self.assertEqual(self.projects.nas_settings(pid), {**previous, 'all_members': int(public)})
            self.assertEqual(self.projects.access_role(pid, self.member), 'editor')

    def test_regular_account_can_create_only_private_projects(self):
        from app import main
        from fastapi.testclient import TestClient
        actor = {'role': 'member', 'user_id': self.member}
        isolated = SimpleNamespace(database=self.db, workspaces=self.projects,
                                   tasks=SimpleNamespace(share_cloud_cache=SimpleNamespace(configured=False)))
        with patch.dict(main.app.dependency_overrides, {main.require_auth: lambda: actor}), \
                patch.object(main, 'state', isolated), patch.object(main, '_audit'):
            client = TestClient(main.app)
            self.addCleanup(client.close)
            self.assertEqual(client.post('/api/projects', json={'name': 'Blocked', 'all_members': True}).status_code, 403)
            self.assertIsNone(self.db.fetchone("SELECT id FROM projects WHERE name='Blocked'"))
            project = client.post('/api/projects', json={'name': 'Private'})
            self.assertEqual(project.status_code, 201)
            path = f"/api/projects/{project.json()['id']}/visibility"
            self.assertEqual(client.put(path, json={'all_members': True}).status_code, 403)
            actor.update(role='owner', user_id=self.owner)
            self.assertEqual(client.put(path, json={'all_members': True}).json(), {'all_members': True})
            self.assertEqual(client.put(path, json={}).status_code, 422)
            self.assertEqual(client.put('/api/projects/99999/visibility', json={'all_members': True}).status_code, 404)
