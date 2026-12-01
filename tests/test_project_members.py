import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from app.database import Database
from app.services.workspaces import WorkspaceService


class ProjectMemberManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database(Path(self.temp.name) / 'members.db'); self.db.initialize()
        self.service = WorkspaceService(self.db)
        self.owner = self.user('project-owner')
        self.admin = self.user('system-admin', 'admin')
        self.system_owner = self.user('system-owner', 'owner')
        self.member = self.user('member')
        self.project = self.service.create_project('Project', '', '#123456', self.owner['id'])
        self.pid = self.project['id']

    def user(self, name, role='member'):
        return self.db.create_user(name, name, 'test-hash-not-a-credential', role, [])

    def test_global_administrators_are_fixed_effective_members_without_mutating_grants(self):
        self.service.set_member(self.pid, self.admin['id'], 'reviewer')
        self.service.set_member(self.pid, self.member['id'], 'editor')
        before = self.db.fetchall('SELECT * FROM project_members ORDER BY user_id')
        data = self.service.member_management(self.pid)
        rows = {x['id']: x for x in data['members']}
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[self.owner['id']]['access_source'], 'project_owner')
        for u in [self.admin, self.system_owner]:
            self.assertEqual((rows[u['id']]['role'], rows[u['id']]['access_source']), ('owner', 'system_admin'))
        self.assertEqual(rows[self.member['id']]['role'], 'editor')
        self.assertEqual(before, self.db.fetchall('SELECT * FROM project_members ORDER BY user_id'))
        self.assertEqual([u['id'] for u in data['candidates']], [self.member['id']])
        for row in data['candidates']:
            self.assertEqual(set(row), {'id', 'username', 'display_name'})
        self.db.execute("UPDATE users SET role='member' WHERE id=?", (self.admin['id'],))
        rows = {x['id']: x for x in self.service.member_management(self.pid)['members']}
        self.assertEqual((rows[self.admin['id']]['role'], rows[self.admin['id']]['access_source']), ('reviewer', 'membership'))

    def test_disabled_accounts_remain_visible_but_cannot_be_selected(self):
        self.service.set_member(self.pid, self.member['id'], 'viewer')
        for u in [self.member, self.admin]:
            self.db.execute('UPDATE users SET enabled=0 WHERE id=?', (u['id'],))
        data = self.service.member_management(self.pid)
        rows = {x['id']: x for x in data['members']}
        self.assertFalse(rows[self.member['id']]['enabled'])
        self.assertFalse(rows[self.admin['id']]['enabled'])
        self.assertEqual(data['candidates'], [])

    def test_candidate_search_and_pagination_do_not_include_owner_admins_or_disabled(self):
        for i in range(105): self.user(f'Candidate-{i:03d}')
        wildcard = self.user('Literal-%_')
        first = self.service.member_management(self.pid, 'candidate', 100, 0)
        last = self.service.member_management(self.pid, 'candidate', 100, 100)
        self.assertEqual((first['total'], len(first['candidates']), len(last['candidates'])), (105, 100, 5))
        self.assertEqual(len({x['id'] for p in [first, last] for x in p['candidates']}), 105)
        self.assertEqual(self.service.member_management(self.pid, '%')['candidates'][0]['id'], wildcard['id'])
        self.assertEqual(self.service.member_management(self.pid, "' OR 1=1 --")['total'], 0)
        self.assertEqual(self.service.member_management(self.pid, 'system')['total'], 0)

    def test_public_visibility_and_revoked_explicit_members_are_reported_separately(self):
        self.service.update_nas_settings(self.pid, None, True, False)
        self.service.set_member(self.pid, self.member['id'], 'editor')
        self.service.remove_member(self.pid, self.member['id'])
        data = self.service.member_management(self.pid)
        self.assertTrue(data['all_members'])
        self.assertNotIn(self.member['id'], [x['id'] for x in data['members']])
        self.assertEqual(self.service.access_role(self.pid, self.member['id']), 'viewer')

    def test_real_route_requires_project_management_role_and_keeps_global_users_private(self):
        from app import main
        from fastapi.testclient import TestClient
        old = dict(main.app.dependency_overrides)
        self.addCleanup(lambda: (main.app.dependency_overrides.clear(), main.app.dependency_overrides.update(old)))
        actor = {'user_id': self.owner['id'], 'role': 'member'}
        main.app.dependency_overrides[main.require_auth] = lambda: actor
        isolated = SimpleNamespace(database=self.db, workspaces=self.service,
                                   tasks=SimpleNamespace(share_cloud_cache=SimpleNamespace(configured=False)))
        client = TestClient(main.app); self.addCleanup(client.close)
        with patch.object(main, 'state', isolated):
            url = f'/api/projects/{self.pid}/members'
            self.assertEqual(client.get(url).status_code, 200)
            self.assertEqual(client.get('/api/users').status_code, 403)
            actor['user_id'] = self.member['id']
            self.assertEqual(client.get(url).status_code, 404)  # Hidden private project.
            for role, expected in [('manager', 200), ('editor', 403), ('reviewer', 403), ('viewer', 403)]:
                self.service.set_member(self.pid, self.member['id'], role)
                self.assertEqual(client.get(url).status_code, expected)
            self.service.update_nas_settings(self.pid, None, True, False)
            self.assertEqual(client.get(url).status_code, 403)
            actor['role'] = 'admin'
            self.assertEqual(client.get(url).status_code, 200)
            self.assertEqual(client.get('/api/projects/999999/members').status_code, 404)
            for params in [{'limit': 0}, {'limit': 101}, {'offset': -1}, {'q': 'x' * 201}]:
                self.assertEqual(client.get(url, params=params).status_code, 422)
