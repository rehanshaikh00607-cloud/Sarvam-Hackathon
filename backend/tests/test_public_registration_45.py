import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.app import db, main
from backend.app.services import auth_service

os.environ.setdefault("DATABASE_URL", "")


class PublicSelfRegistrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp_dir.name) / "test_public_registration_45.db"
        db.init_db()

        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "DOIT_ENV",
                "DOIT_ALLOW_SIGNUP",
                "DOIT_OWNER_EMAIL",
                "DOIT_OWNER_PASSWORD_HASH",
                "DOIT_SESSION_SECRET",
                "DOIT_COOKIE_SECURE",
            )
        }
        self.owner_email = "owner@doit.local"
        self.owner_password = "OwnerStrongPassword!2026"
        self.owner_hash = auth_service.hash_password(
            self.owner_password, iterations=100_000
        )
        os.environ["DOIT_ENV"] = "production"
        os.environ["DOIT_ALLOW_SIGNUP"] = "true"
        os.environ["DOIT_OWNER_EMAIL"] = self.owner_email
        os.environ["DOIT_OWNER_PASSWORD_HASH"] = self.owner_hash
        os.environ["DOIT_SESSION_SECRET"] = "test-public-reg-secret-at-least-32-chars"
        os.environ["DOIT_COOKIE_SECURE"] = "false"

        # Seed existing owner record with pre-existing personal data
        now = "2026-12-27T00:00:00+00:00"
        with db.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO users (
                    email, display_name, password_hash, role,
                    is_active, token_version, created_at, updated_at, last_login_at
                )
                VALUES (?, ?, ?, 'owner', 1, 1, ?, ?, ?)
                """,
                (self.owner_email, "Workspace Owner", self.owner_hash, now, now, now),
            )
            self.owner_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO tasks (title, status, priority, user_id, created_at, updated_at)
                VALUES ('Owner Private Task', 'pending', 'high', ?, ?, ?)
                """,
                (self.owner_id, now, now),
            )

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

    def test_public_registration_enabled_in_production_with_allow_signup_true(self) -> None:
        status_resp = self.client.get("/api/auth/status")
        self.assertEqual(status_resp.status_code, 200)
        self.assertEqual(
            status_resp.json(),
            {
                "authenticated": False,
                "auth_configured": True,
                "registration_enabled": True,
            },
        )

        reg = self.client.post(
            "/api/auth/register",
            json={
                "email": "  New.User@Example.COM ",
                "password": "StrongUserPass!2026",
                "display_name": "New User",
            },
        )
        self.assertEqual(reg.status_code, 201)
        body = reg.json()
        self.assertTrue(body["authenticated"])
        self.assertEqual(body["user"]["email"], "new.user@example.com")
        self.assertEqual(body["user"]["role"], "user")
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)

    def test_rejects_duplicate_invalid_email_and_weak_passwords(self) -> None:
        ok = self.client.post(
            "/api/auth/register",
            json={
                "email": "alice@example.com",
                "password": "StrongUserPass!2026",
                "display_name": "Alice",
            },
        )
        self.assertEqual(ok.status_code, 201)

        # Duplicate email (case-insensitive)
        dup = self.client.post(
            "/api/auth/register",
            json={
                "email": "ALICE@EXAMPLE.COM",
                "password": "AnotherStrongPass!2026",
            },
        )
        self.assertEqual(dup.status_code, 409)

        # Malformed emails
        for bad_email in ("not-an-email", "a@.com", "a@b..com", "a@b.com.", ""):
            r = self.client.post(
                "/api/auth/register",
                json={"email": bad_email, "password": "StrongUserPass!2026"},
            )
            self.assertEqual(r.status_code, 422, f"Expected 422 for email={bad_email!r}")

        # Weak passwords (short, whitespace-only, repeated character)
        for bad_pw in ("short", "          ", "aaaaaaaaaa", "1111111111"):
            r = self.client.post(
                "/api/auth/register",
                json={"email": "bob@example.com", "password": bad_pw},
            )
            self.assertEqual(r.status_code, 422, f"Expected 422 for weak password")

    def test_two_new_accounts_get_empty_isolated_workspaces_and_owner_intact(self) -> None:
        client_a = TestClient(main.app)
        client_b = TestClient(main.app)

        reg_a = client_a.post(
            "/api/auth/register",
            json={"email": "usera@example.com", "password": "StrongPassA!2026", "display_name": "User A"},
        )
        self.assertEqual(reg_a.status_code, 201)

        reg_b = client_b.post(
            "/api/auth/register",
            json={"email": "userb@example.com", "password": "StrongPassB!2026", "display_name": "User B"},
        )
        self.assertEqual(reg_b.status_code, 201)

        # Both new users receive completely empty workspaces (no owner data leaked)
        for c in (client_a, client_b):
            self.assertEqual(c.get("/api/tasks").json(), [])
            self.assertEqual(c.get("/api/documents").json(), [])
            self.assertEqual(c.get("/api/goals").json(), [])
            self.assertEqual(c.get("/api/reminders").json(), [])
            self.assertEqual(c.get("/api/missions").json(), [])
            self.assertEqual(c.get("/api/workflows").json(), [])

        # User A creates a task and document; User B cannot view, modify, or delete them
        task_a = client_a.post("/api/tasks", json={"title": "User A Secret Task"}).json()
        task_a_id = task_a["id"]
        doc_a = client_a.post(
            "/api/documents",
            json={"title": "User A Secret Doc", "content": "Confidential"},
        ).json()
        doc_a_id = doc_a["id"]

        self.assertEqual(client_b.get("/api/tasks").json(), [])
        self.assertEqual(client_b.get("/api/documents").json(), [])
        self.assertEqual(client_b.patch(f"/api/tasks/{task_a_id}", json={"title": "Hijacked"}).status_code, 404)
        self.assertEqual(client_b.delete(f"/api/tasks/{task_a_id}").status_code, 404)
        self.assertEqual(client_b.get(f"/api/documents/{doc_a_id}").status_code, 404)
        self.assertEqual(client_b.delete(f"/api/documents/{doc_a_id}").status_code, 404)

        # Existing owner login and workspace remain unchanged
        owner_client = TestClient(main.app)
        owner_login = owner_client.post(
            "/api/auth/login",
            json={"email": self.owner_email, "password": self.owner_password},
        )
        self.assertEqual(owner_login.status_code, 200)
        owner_tasks = owner_client.get("/api/tasks").json()
        self.assertEqual(len(owner_tasks), 1)
        self.assertEqual(owner_tasks[0]["title"], "Owner Private Task")

    def test_registration_rate_limit_blocks_mass_creation(self) -> None:
        # 10 registrations per 300s per IP allowed; 11th returns 429 + Retry-After
        for i in range(10):
            r = self.client.post(
                "/api/auth/register",
                json={
                    "email": f"bulk{i}@example.com",
                    "password": "StrongBulkPass!2026",
                },
            )
            self.assertEqual(r.status_code, 201)

        blocked = self.client.post(
            "/api/auth/register",
            json={
                "email": "bulk10@example.com",
                "password": "StrongBulkPass!2026",
            },
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("retry-after", {k.lower() for k in blocked.headers.keys()})


if __name__ == "__main__":
    unittest.main()
