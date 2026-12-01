import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.database import Database
from app.services.workspaces import WorkspaceService


class UserProjectAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / 'test.db')
        self.db.initialize()
        self.service = WorkspaceService(self.db)
        self.user = self.db.create_user('member', '成员', 'not-a-real-password', 'member', [])
        self.other = self.db.create_user('other', '其他成员', 'not-a-real-password', 'member', [])

    def project(self, name, owner=None, public=False, role=None):
        p = self.service.create_project(name, 'PRIVATE CONTENT', '#123456', owner)
        if public:
            self.service.update_nas_settings(p['id'], None, True, False)
        if role:
            self.service.set_member(p['id'], self.user['id'], role)
        return p['id']

    def overview(self, **kwargs):
        return self.service.user_project_access(self.user['id'], admin=False, **kwargs)

    def test_effective_roles_sources_and_private_projects(self):
        owned = self.project('Owned', owner=self.user['id'])
        public = self.project('Public', public=True)
        private = self.project('Hidden', owner=self.other['id'])
        ids = {self.project(role, public=True, role=role): role for role in ['manager', 'editor', 'reviewer', 'viewer']}
        data = self.overview()
        rows = {p['id']: p for p in data['items']}
        self.assertEqual(data['total'], 6)
        self.assertNotIn(private, rows)
        self.assertEqual(rows[owned]['access_source'], 'project_owner')
        self.assertEqual(rows[public]['access_source'], 'all_members')
        for pid, role in ids.items():
            self.assertEqual(rows[pid]['access_source'], 'membership')
            self.assertEqual(rows[pid]['access_role'], role)
        for pid, row in rows.items():
            self.assertEqual(row['access_role'], self.service.access_role(pid, self.user['id']))
            self.assertEqual(set(row), {'id', 'name', 'access_role', 'access_source'})

    def test_revocation_public_fallback_and_visibility_removal(self):
        pid = self.project('Public', public=True, role='editor')
        self.db.execute('DELETE FROM project_members WHERE project_id=?', (pid,))
        row = self.overview()['items'][0]
        self.assertEqual((row['access_source'], row['access_role']), ('all_members', 'viewer'))
        self.service.update_nas_settings(pid, None, False, False)
        self.assertEqual(self.overview()['total'], 0)

    def test_administrators_see_every_project_without_explicit_membership(self):
        for i in range(3):
            self.project(str(i), owner=self.other['id'])
        rows = self.service.user_project_access(self.user['id'], admin=True)['items']
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row['access_source'] == 'system_admin' and row['access_role'] == 'owner' for row in rows))

    def test_pagination_search_is_literal_and_disjoint(self):
        for i in range(105):
            self.project(f'Sample {i:03}', public=True)
        self.project('Literal % _', public=True)
        first = self.overview(limit=50)
        second = self.overview(limit=50, offset=50)
        third = self.overview(limit=50, offset=100)
        self.assertEqual(first['total'], 106)
        self.assertEqual([len(p['items']) for p in [first, second, third]], [50, 50, 6])
        self.assertEqual(len({p['id'] for page in [first, second, third] for p in page['items']}), 106)
        self.assertEqual(self.overview(query='sample')['total'], 105)
        self.assertEqual(self.overview(query='%')['total'], 1)
        self.assertEqual(self.overview(query="' OR 1=1 --")['total'], 0)

    def test_api_admin_only_disabled_grants_and_parameter_bounds(self):
        from fastapi.testclient import TestClient
        from app import main
        from types import SimpleNamespace
        admin = {'user_id': None, 'role': 'admin'}
        member = {'user_id': self.user['id'], 'role': 'member'}
        self.project('Configured grant', role='reviewer')
        old = dict(main.app.dependency_overrides)
        # Exercise the real route and validation with an isolated database; no app startup.
        self.addCleanup(lambda: (main.app.dependency_overrides.clear(), main.app.dependency_overrides.update(old)))
        main.app.dependency_overrides[main.require_auth] = lambda: admin
        client = TestClient(main.app)
        self.addCleanup(client.close)
        isolated = SimpleNamespace(database=self.db, workspaces=self.service,
                                   tasks=SimpleNamespace(share_cloud_cache=SimpleNamespace(configured=False)))
        with patch.object(main, 'state', isolated):
            url = f"/api/users/{self.user['id']}/projects"
            data = client.get(url).json()
            self.assertTrue(data['access_enabled'])
            self.db.execute('UPDATE users SET enabled=0 WHERE id=?', (self.user['id'],))
            data = client.get(url).json()
            self.assertFalse(data['access_enabled'])
            self.assertEqual(data['total'], 1)
            self.assertEqual(set(data['user']), {'id', 'username', 'display_name', 'role', 'enabled'})
            self.assertEqual(client.get('/api/users/999999/projects').status_code, 404)
            for params in [{'limit': 101}, {'limit': 0}, {'offset': -1}, {'q': 'a' * 201}]:
                self.assertEqual(client.get(url, params=params).status_code, 422)
            main.app.dependency_overrides[main.require_auth] = lambda: member
            self.assertEqual(client.get(url).status_code, 403)
            self.assertEqual(client.get('/api/users/999999/projects').status_code, 403)
