"""Exercise the UPK entrypoint against the actual app and a private SQLite DB."""
from contextlib import ExitStack
from dataclasses import replace
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main
from upk.entry import space_start as entry


class TokenTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_create_persist_and_fail_closed(self):
        value = entry.system_token(self.root)
        self.assertGreaterEqual(len(value), 32)
        self.assertEqual(entry.system_token(self.root), value)
        path = self.root / ".system-token"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        path.chmod(0o644)
        with self.assertRaises(RuntimeError):
            entry.system_token(self.root)
        path.chmod(0o600)
        path.write_bytes(b"")
        with self.assertRaises(RuntimeError):
            entry.system_token(self.root)

    def test_no_symlink_and_no_hardlink(self):
        original = self.root / "other"
        original.write_text("a" * 72)
        original.chmod(0o600)
        path = self.root / ".system-token"
        path.symlink_to(original)
        with self.assertRaises(OSError):
            entry.system_token(self.root)
        path.unlink()
        os.link(original, path)
        with self.assertRaises(RuntimeError):
            entry.system_token(self.root)
        self.assertEqual(original.read_text(), "a" * 72)

    def test_password_required(self):
        for value in ("", "short", " " * 10, "a" * 513, "abcdefg\nh"):
            with self.assertRaises(RuntimeError):
                entry.setup_digest(value)

    def test_permissions_limited_to_app_directories(self):
        private = tuple(self.root / path.name for path in entry.WRITABLE)
        self.assertEqual([p.name for p in private], ["data", "uploads", "recycle"])
        for directory in private:
            directory.mkdir()
            (directory / "existing").touch()
            (directory / "existing").chmod(0o644)
        library = self.root / "library"
        library.mkdir()
        library.chmod(0o755)
        with patch.object(entry, "WRITABLE", private), patch("os.geteuid", return_value=1000), \
                patch("os.getegid", return_value=1000):
            entry.prepare_user(indexer=True)
            self.assertEqual(library.stat().st_mode & 0o777, 0o755)
            entry.prepare_user(indexer=False)
        self.assertEqual(library.stat().st_mode & 0o777, 0o755)
        for directory in private:
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            self.assertEqual((directory / "existing").stat().st_mode & 0o777, 0o644)


class ClaimTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        db = main.configure_database(root / "app.db")
        stack.callback(db.close)
        tasks = SimpleNamespace(share_cloud_cache=SimpleNamespace(configured=False))
        stack.enter_context(patch.object(main, "state", SimpleNamespace(database=db, tasks=tasks)))
        stack.enter_context(patch.object(main, "settings", replace(main.settings, api_token=entry.system_token(root))))
        stack.enter_context(patch.object(main.app.router, "routes", list(main.app.router.routes)))
        for key in ("SESSION_COOKIE", "CSRF_COOKIE"):
            stack.enter_context(patch.object(main, key, getattr(main, key)))
        for key in ("BOOTSTRAP_ATTEMPTS", "LOGIN_FAILURES"):
            stack.enter_context(patch.object(main, key, {}))
        self.password = " 绿联 NAS $ 1&2! "
        self.client = TestClient(entry.upk_app(entry.setup_digest(self.password)))
        stack.callback(self.client.close)
        self.client.headers.update({"X-Session-Cookie": "1"})
        self.client.cookies.set("nas_ai_session", "docker-session")
        self.client.cookies.set("nas_ai_csrf", "docker-csrf")

    def claim(self, value):
        return self.client.post("/api/auth/bootstrap", json={
            "username": "owner", "display_name": "测试", "password": value,
        })

    def test_claim_once_login_logout_and_separate_docker_session(self):
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.claim(self.password.strip()).status_code, 403)
        failure = self.claim("incorrect")
        self.assertIn("绿联应用中心", failure.json()["detail"])
        self.assertNotIn(self.password, failure.text)
        self.assertTrue(self.client.get("/api/auth/bootstrap").json()["required"])
        result = self.claim(self.password)
        self.assertEqual(result.status_code, 201, result.text)
        self.assertNotIn("token", result.json())
        self.assertEqual(self.client.get("/api/auth/me").json()["role"], "owner")
        self.assertEqual(self.claim("incorrect").status_code, 409)
        self.assertEqual(self.claim(self.password).status_code, 409)
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 403)
        csrf = self.client.cookies["nas_ai_upk_csrf"]
        logout = self.client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(self.client.cookies["nas_ai_session"], "docker-session")
        self.assertEqual(self.client.cookies["nas_ai_csrf"], "docker-csrf")
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        login = self.client.post("/api/auth/login", json={"username": "owner", "password": self.password})
        self.assertEqual(login.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)

    def test_claim_attempt_budget(self):
        for _ in range(5):
            self.assertEqual(self.claim("incorrect").status_code, 403)
        self.assertEqual(self.claim(self.password).status_code, 429)
        self.assertTrue(self.client.get("/api/auth/bootstrap").json()["required"])

    def test_installation_hint_and_csrf_script(self):
        for path in ("/", "/index.html", "/assets/index.html", "/project/example"):
            page = self.client.get(path).text
            self.assertIn("安装时填写的管理员密码", page)
            self.assertIn("/assets/app.js?v=upk-", page)
            self.assertNotIn(self.password, page)
        js = self.client.get("/assets/app.js?v=upk").text
        self.assertIn("nas_ai_upk_csrf=", js)
        self.assertNotIn("nas_ai_csrf=", js)
        self.assertNotIn(self.password, js)
        self.assertEqual(self.client.get("/assets/styles.css").status_code, 200)
