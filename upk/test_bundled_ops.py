import email.message
import importlib.util
import os
from pathlib import Path
import socket
import stat
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


agent = load('agent', 'host/agent.py')
with patch.dict(sys.modules, agent=agent), patch.object(sys, 'path', list(sys.path)):
    ops = load('space_ops', 'entry/space_ops.py')
entry = load('space_start', 'entry/space_start.py')


class BundledResourceTests(unittest.TestCase):
    def test_bridge_key_created_once_and_rejected_if_exposed(self):
        def info(fd):
            result = list(fstat(fd))
            result[4] = 0
            return os.stat_result(result)
        fstat = os.fstat
        with tempfile.TemporaryDirectory() as directory, patch('os.fstat', side_effect=info):
            path = Path(directory) / 'client.key'
            self.assertIsNone(entry.load_ops_key(path, 0))
            key = ops.client_key(path)
            self.assertEqual(64, len(key))
            self.assertEqual(0o400, stat.S_IMODE(path.stat().st_mode))
            self.assertEqual(key, ops.client_key(path))
            self.assertEqual(entry.load_ops_key(path, 0), key.decode())
            path.chmod(0o444)
            self.assertIsNone(entry.load_ops_key(path, 0))
            with self.assertRaises(RuntimeError):
                ops.client_key(path)
            path.chmod(0o400)
            link = Path(directory) / 'alias'
            link.symlink_to(path)
            self.assertIsNone(entry.load_ops_key(link, 0))
            os.link(path, Path(directory) / 'copy')
            self.assertIsNone(entry.load_ops_key(path, 0))
            with self.assertRaises(RuntimeError):
                ops.client_key(path)

    def test_wrong_key_peer_and_duplicate_headers_fail_before_engine(self):
        key = b'b' * 64
        conn = Mock()
        with patch.object(socket, 'SO_PEERCRED', 17, create=True), patch.object(agent, 'inspect') as lookup:
            for uid,gid,values in [(0,1000,[key]),(1000,101,[key]),(1000,1000,[]),
                                   (1000,1000,[b'a'*64]),(1000,1000,[key,key])]:
                headers = email.message.Message()
                for value in values:
                    headers['X-Space-Client'] = value.decode()
                conn.getsockopt.return_value = struct.pack('3i', 0, uid, gid)
                with self.assertRaises(agent.Rejected) as exc:
                    ops.require_app(conn, headers, key)
                self.assertEqual(exc.exception.status, 403)
            lookup.assert_not_called()

    def test_only_running_app_with_private_read_only_mount(self):
        key = b'c' * 64
        conn = Mock()
        conn.getsockopt.return_value = struct.pack('3i', 0, 1000, 1000)
        headers = email.message.Message()
        headers['X-Space-Client'] = key.decode()
        work = '/volume1/@appstore/com.jvsheng.nasaispace'
        mount = dict(Type='volume', Destination=str(ops.BRIDGE), RW=False)
        app = dict(State={'Running':True}, Mounts=[mount],
                   Config={'Labels':{'com.docker.compose.project.working_dir':work}})
        with patch.object(socket, 'SO_PEERCRED', 17, create=True), patch.object(agent, 'inspect', return_value=app):
            self.assertEqual(ops.require_app(conn, headers, key), work)
            for wrong in [dict(mount,RW=True),dict(mount,Type='bind'),dict(mount,Destination='/app/data')]:
                app['Mounts'] = [wrong]
                with self.assertRaises(agent.Rejected):
                    ops.require_app(conn, headers, key)
            app['Mounts'] = [mount]
            app['State']['Running'] = False
            with self.assertRaises(agent.Rejected):
                ops.require_app(conn, headers, key)
