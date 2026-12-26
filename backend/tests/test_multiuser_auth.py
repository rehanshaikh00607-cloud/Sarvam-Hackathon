import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

from fastapi.testclient import TestClient

from backend.app import db, main
from backend.app.services import auth_service

os.environ.setdefault("DATABASE_URL", "")


class MultiUserAuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp_dir.name) / "test_multiuser_auth.db"
        db.init_db()

        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "DOIT_ENV",
                "DOIT_ALLOW_SIGNUP",
                "DOIT_OWNER_PASSWORD_HASH",
                "DOIT_SESSION_SECRET",
                "DOIT_COOKIE_SECURE",
                "SARVAM_API_KEY",
            )
        }
        self.owner_password = "OwnerStrongPassword!2026"
        os.environ.pop("DOIT_ENV", None)
        os.environ.pop("DOIT_ALLOW_SIGNUP", None)
        os.environ.pop("DOIT_COOKIE_SECURE", None)
        os.environ["DOIT_OWNER_PASSWORD_HASH"] = auth_service.hash_password(
            self.owner_password, iterations=100_000
        )
        os.environ["DOIT_SESSION_SECRET"] = "test-multiuser-secret-at-least-32-chars-long"
        auth_service.reset_login_rate_limits()
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        auth_service.reset_login_rate_limits()
        db.DB_PATH = self._orig_db_path
        for k, v in self._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp_dir.cleanup()

    def test_registration_normalizes_email_hashes_password_and_rejects_duplicates(self) -> None:
        pw = "UserStrongPass!2026"
        resp = self.client.post(
            "/api/auth/register",
            json={
                "email": "  Alice.User@Example.COM ",
                "password": pw,
                "display_name": "Alice",
            },
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertTrue(data["authenticated"])
        self.assertEqual(data["user"]["email"], "alice.user@example.com")
        self.assertEqual(data["user"]["display_name"], "Alice")
        self.assertEqual(data["user"]["role"], "user")
        self.assertTrue(data["user"]["is_active"])
        self.assertNotIn("password", data["user"])
        self.assertNotIn("password_hash", data["user"])

        # Cookie attributes
        set_cookie = resp.headers.get("set-cookie", "").lower()
        self.assertIn("httponly", set_cookie)
        self.assertIn("samesite=lax", set_cookie)

        # Password stored as PBKDF2 hash, never plaintext
        conn = sqlite3.connect(db.DB_PATH)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM users WHERE email = 'alice.user@example.com'").fetchone()
        conn.close()
        self.assertIsNotNone(row)
        self.assertTrue(row["password_hash"].startswith("pbkdf2_sha256$"))
        self.assertNotEqual(row["password_hash"], pw)

        # Duplicate email rejected (case-insensitive)
        dup = self.client.post(
            "/api/auth/register",
            json={"email": "ALICE.USER@example.com", "password": pw},
        )
        self.assertEqual(dup.status_code, 409)

        # Invalid email and weak password rejected
        self.assertEqual(
            self.client.post(
                "/api/auth/register",
                json={"email": "not-an-email", "password": pw},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/auth/register",
                json={"email": "bob@example.com", "password": "short"},
            ).status_code,
            422,
        )

    def test_public_registration_disabled_in_production_by_default(self) -> None:
        os.environ["DOIT_ENV"] = "production"
        resp = self.client.post(
            "/api/auth/register",
            json={"email": "bob@example.com", "password": "UserStrongPass!2026"},
        )
        self.assertEqual(resp.status_code, 403)

    def test_email_login_inactive_rejection_last_login_and_owner_compat(self) -> None:
        pw = "UserStrongPass!2026"
        reg = self.client.post(
            "/api/auth/register",
            json={"email": "bob@example.com", "password": pw, "display_name": "Bob"},
        )
        self.assertEqual(reg.status_code, 201)
        self.client.post("/api/auth/logout")

        # Wrong password -> generic 401
        bad = self.client.post(
            "/api/auth/login",
            json={"email": "bob@example.com", "password": "WrongPassword!2026"},
        )
        self.assertEqual(bad.status_code, 401)
        self.assertEqual(bad.json()["detail"], "Invalid email or password.")

        # Unknown email -> same generic 401
        unknown = self.client.post(
            "/api/auth/login",
            json={"email": "nobody@example.com", "password": pw},
        )
        self.assertEqual(unknown.status_code, 401)
        self.assertEqual(unknown.json()["detail"], "Invalid email or password.")

        # Valid login -> updates last_login_at and authenticates /api/auth/me
        ok = self.client.post(
            "/api/auth/login",
            json={"email": "BOB@EXAMPLE.COM", "password": pw},
        )
        self.assertEqual(ok.status_code, 200)
        me = self.client.get("/api/auth/me")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["email"], "bob@example.com")
        self.assertIsNotNone(me.json()["last_login_at"])

        # Deactivate Bob -> active session immediately rejected and login returns generic 401
        conn = sqlite3.connect(db.DB_PATH)
        conn.execute("UPDATE users SET is_active = 0 WHERE email = 'bob@example.com'")
        conn.commit()
        conn.close()

        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        inactive_login = self.client.post(
            "/api/auth/login",
            json={"email": "bob@example.com", "password": pw},
        )
        self.assertEqual(inactive_login.status_code, 401)
        self.assertEqual(inactive_login.json()["detail"], "Invalid email or password.")

        # Legacy owner password-only login still works
        owner_ok = self.client.post("/api/auth/login", json={"password": self.owner_password})
        self.assertEqual(owner_ok.status_code, 200)
        owner_me = self.client.get("/api/auth/me")
        self.assertEqual(owner_me.status_code, 200)
        self.assertEqual(owner_me.json()["role"], "owner")

    def test_password_change_revokes_prior_sessions_and_token_version_enforced(self) -> None:
        pw1 = "InitialStrongPass!2026"
        pw2 = "RotatedStrongPass!2026"
        client_a = TestClient(main.app)
        client_b = TestClient(main.app)

        reg = client_a.post(
            "/api/auth/register",
            json={"email": "carol@example.com", "password": pw1},
        )
        self.assertEqual(reg.status_code, 201)
        login_b = client_b.post(
            "/api/auth/login",
            json={"email": "carol@example.com", "password": pw1},
        )
        self.assertEqual(login_b.status_code, 200)
        old_cookie_b = client_b.cookies.get(auth_service.SESSION_COOKIE_NAME)

        # Client A changes password -> Client A gets fresh session, Client B's token_version is stale
        chg = client_a.post(
            "/api/auth/change-password",
            json={"current_password": pw1, "new_password": pw2},
        )
        self.assertEqual(chg.status_code, 200)
        self.assertEqual(client_a.get("/api/auth/me").status_code, 200)
        self.assertEqual(client_b.get("/api/auth/me").status_code, 401)

        # Replay of old cookie rejected
        replay = TestClient(main.app)
        replay.cookies.set(auth_service.SESSION_COOKIE_NAME, old_cookie_b)
        self.assertEqual(replay.get("/api/auth/me").status_code, 401)

        # logout-all invalidates Client A too
        self.assertEqual(client_a.post("/api/auth/logout-all").status_code, 200)
        self.assertEqual(client_a.get("/api/auth/me").status_code, 401)

    def test_csrf_and_session_fixation_and_expired_token_rejected(self) -> None:
        # Cross-origin register blocked
        csrf_reg = self.client.post(
            "/api/auth/register",
            json={"email": "eve@example.com", "password": "UserStrongPass!2026"},
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(csrf_reg.status_code, 403)

        # Session fixation: pre-existing valid token revoked upon registering new user
        self.client.post(
            "/api/auth/register",
            json={"email": "first@example.com", "password": "UserStrongPass!2026"},
        )
        first_cookie = self.client.cookies.get(auth_service.SESSION_COOKIE_NAME)
        self.client.post(
            "/api/auth/register",
            json={"email": "second@example.com", "password": "UserStrongPass!2026"},
        )
        replay = TestClient(main.app)
        replay.cookies.set(auth_service.SESSION_COOKIE_NAME, first_cookie)
        self.assertEqual(replay.get("/api/auth/me").status_code, 401)

        # Expired token rejected
        expired = auth_service.create_session_token(
            subject="1",
            token_version=1,
            role="user",
            ttl_seconds=-10,
        )
        exp_client = TestClient(main.app)
        exp_client.cookies.set(auth_service.SESSION_COOKIE_NAME, expired)
        self.assertEqual(exp_client.get("/api/auth/me").status_code, 401)


if __name__ == "__main__":
    unittest.main()
