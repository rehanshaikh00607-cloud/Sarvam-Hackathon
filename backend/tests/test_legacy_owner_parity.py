import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.app import db, main
from backend.app.services import auth_service

os.environ.setdefault("DATABASE_URL", "")


class LegacyOwnerParityTests(unittest.TestCase):
    """Step 27.2 regression tests for legacy owner session parity and auth status."""

    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp_dir.name) / "test_owner_parity.db"
        db.init_db()

        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "DOIT_ENV",
                "DOIT_ALLOW_SIGNUP",
                "DOIT_OWNER_EMAIL",
                "DOIT_OWNER_PASSWORD_HASH",
                "DOIT_SESSION_SECRET",
            )
        }
        self.owner_password = "OwnerParityStrong!2026"
        os.environ.pop("DOIT_ENV", None)
        os.environ.pop("DOIT_ALLOW_SIGNUP", None)
        os.environ.pop("DOIT_OWNER_EMAIL", None)
        os.environ["DOIT_OWNER_PASSWORD_HASH"] = auth_service.hash_password(
            self.owner_password, iterations=100_000
        )
        os.environ["DOIT_SESSION_SECRET"] = "test-owner-parity-secret-32-chars-min"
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

    def _seed_owner(
        self,
        email: str = "owner@example.com",
        *,
        is_active: int = 1,
        token_version: int = 1,
        password: str | None = None,
    ) -> int:
        pw_hash = (
            auth_service.hash_password(password, iterations=100_000)
            if password
            else os.environ["DOIT_OWNER_PASSWORD_HASH"]
        )
        ts = "2026-12-27T12:00:00+00:00"
        with db.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO users (
                    email, display_name, password_hash, role,
                    is_active, token_version, created_at, updated_at
                )
                VALUES (?, 'Primary Owner', ?, 'owner', ?, ?, ?, ?)
                """,
                (email, pw_hash, is_active, token_version, ts, ts),
            )
            return int(cur.lastrowid)

    def test_legacy_owner_login_with_single_active_owner_issues_db_backed_token(self) -> None:
        owner_id = self._seed_owner(email="primary@example.com", token_version=3)
        resp = self.client.post("/api/auth/login", json={"password": self.owner_password})
        self.assertEqual(resp.status_code, 200)

        token = resp.cookies.get(auth_service.SESSION_COOKIE_NAME)
        self.assertIsNotNone(token)
        payload = auth_service.verify_session_token(token or "")
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload["sub"], str(owner_id))
        self.assertEqual(payload["ver"], 3)
        self.assertEqual(payload["role"], "owner")
        self.assertEqual(payload["user_id"], owner_id)

        me = self.client.get("/api/auth/me")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["id"], owner_id)
        self.assertEqual(me.json()["email"], "primary@example.com")
        self.assertEqual(me.json()["role"], "owner")

    def test_legacy_owner_login_with_no_owner_row_fails_closed_without_autocreate(self) -> None:
        resp = self.client.post("/api/auth/login", json={"password": self.owner_password})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.client.get("/api/tasks").status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/auth/change-password",
                json={"current_password": self.owner_password, "new_password": "NewStrongPassword!99"},
            ).status_code,
            400,
        )
        with db.get_connection() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        self.assertEqual(cnt, 0)

    def test_legacy_owner_login_with_multiple_owner_rows_fails_closed(self) -> None:
        self._seed_owner(email="owner1@example.com")
        self._seed_owner(email="owner2@example.com")
        resp = self.client.post("/api/auth/login", json={"password": self.owner_password})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.client.get("/api/tasks").status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/auth/change-password",
                json={"current_password": self.owner_password, "new_password": "NewStrongPassword!99"},
            ).status_code,
            400,
        )

    def test_preexisting_legacy_sub_owner_session_me_logout_all_and_token_version(self) -> None:
        owner_id = self._seed_owner(email="legacyowner@example.com", token_version=1)
        legacy_token_a = auth_service.create_session_token(
            subject="owner", token_version=1, role="owner"
        )
        legacy_token_b = auth_service.create_session_token(
            subject="owner", token_version=1, role="owner"
        )

        client_a = TestClient(main.app)
        client_b = TestClient(main.app)
        client_a.cookies.set(auth_service.SESSION_COOKIE_NAME, legacy_token_a)
        client_b.cookies.set(auth_service.SESSION_COOKIE_NAME, legacy_token_b)

        # /api/auth/me resolves actual DB owner profile
        me = client_a.get("/api/auth/me")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["id"], owner_id)
        self.assertEqual(me.json()["email"], "legacyowner@example.com")

        # logout-all from client_a increments token_version and invalidates client_b too
        lo = client_a.post("/api/auth/logout-all")
        self.assertEqual(lo.status_code, 200)
        self.assertEqual(client_a.get("/api/auth/me").status_code, 401)
        self.assertEqual(client_b.get("/api/auth/me").status_code, 401)
        self.assertEqual(client_b.get("/api/tasks").status_code, 401)

        with db.get_connection() as conn:
            ver = conn.execute(
                "SELECT token_version FROM users WHERE id = ?", (owner_id,)
            ).fetchone()[0]
        self.assertEqual(ver, 2)

        # Re-issuing a single-session logout still keeps revoked jti invalid
        fresh_token = auth_service.create_session_token(
            subject="owner", token_version=2, role="owner"
        )
        client_c = TestClient(main.app)
        client_c.cookies.set(auth_service.SESSION_COOKIE_NAME, fresh_token)
        self.assertEqual(client_c.post("/api/auth/logout").status_code, 200)
        replay = TestClient(main.app)
        replay.cookies.set(auth_service.SESSION_COOKIE_NAME, fresh_token)
        self.assertEqual(replay.get("/api/tasks").status_code, 401)

    def test_inactive_owner_rejected_on_login_and_existing_sessions(self) -> None:
        self._seed_owner(email="inactive@example.com", is_active=0)
        resp = self.client.post("/api/auth/login", json={"password": self.owner_password})
        self.assertEqual(resp.status_code, 401)

        stale_token = auth_service.create_session_token(
            subject="owner", token_version=1, role="owner"
        )
        c = TestClient(main.app)
        c.cookies.set(auth_service.SESSION_COOKIE_NAME, stale_token)
        self.assertEqual(c.get("/api/tasks").status_code, 401)
        self.assertEqual(c.get("/api/auth/me").status_code, 401)

    def test_email_password_login_and_spoofing_protection(self) -> None:
        owner_id = self._seed_owner(
            email="realowner@example.com", password="EmailOwnerPass!2026"
        )
        reg = self.client.post(
            "/api/auth/register",
            json={"email": "alice@example.com", "password": "AliceUserPass!2026"},
        )
        self.assertEqual(reg.status_code, 201)
        alice_id = reg.json()["user"]["id"]

        # Normal email/password login works
        alice_client = TestClient(main.app)
        login = alice_client.post(
            "/api/auth/login",
            json={"email": "alice@example.com", "password": "AliceUserPass!2026"},
        )
        self.assertEqual(login.status_code, 200)

        # Client-supplied user_id spoofing cannot access owner resources
        owner_client = TestClient(main.app)
        owner_client.post(
            "/api/auth/login",
            json={"email": "realowner@example.com", "password": "EmailOwnerPass!2026"},
        )
        owner_task = owner_client.post("/api/tasks", json={"title": "Owner Private"}).json()
        spoof = alice_client.get(
            f"/api/tasks/{owner_task['id']}?user_id={owner_id}",
            headers={"X-User-Id": str(owner_id)},
        )
        self.assertEqual(spoof.status_code, 404)
        self.assertEqual(alice_client.get("/api/auth/me").json()["id"], alice_id)

    def test_auth_status_registration_enabled_flag(self) -> None:
        # In production mode with DOIT_ALLOW_SIGNUP unset -> registration_enabled False
        os.environ["DOIT_ENV"] = "production"
        os.environ.pop("DOIT_ALLOW_SIGNUP", None)
        st_disabled = self.client.get("/api/auth/status")
        self.assertEqual(st_disabled.status_code, 200)
        self.assertEqual(
            st_disabled.json(),
            {
                "authenticated": False,
                "auth_configured": True,
                "registration_enabled": False,
            },
        )

        # With DOIT_ALLOW_SIGNUP=true -> registration_enabled True
        os.environ["DOIT_ALLOW_SIGNUP"] = "true"
        st_enabled = self.client.get("/api/auth/status")
        self.assertEqual(st_enabled.status_code, 200)
        self.assertTrue(st_enabled.json()["registration_enabled"])

    def test_legacy_owner_login_before_users_table_initialized(self) -> None:
        fresh_db = Path(self._tmp_dir.name) / "uninitialized.db"
        orig = db.DB_PATH
        db.DB_PATH = fresh_db
        try:
            resp = self.client.post("/api/auth/login", json={"password": self.owner_password})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json(), {"authenticated": True})
        finally:
            db.DB_PATH = orig


if __name__ == "__main__":
    unittest.main()
