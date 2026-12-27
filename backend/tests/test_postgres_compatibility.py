import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import db, main
from backend.app.services import auth_service


class PostgresTranslationAndConfigTests(unittest.TestCase):
    def test_translate_qmark_to_pyformat_preserves_quoted_literals(self) -> None:
        sql = "SELECT * FROM tasks WHERE title = ? AND note = 'what? 100% ok' AND status = ?"
        expected = "SELECT * FROM tasks WHERE title = %s AND note = 'what? 100%% ok' AND status = %s"
        self.assertEqual(db._translate_qmark_to_pyformat(sql), expected)

    def test_validate_startup_accepts_placeholder_postgres_url(self) -> None:
        placeholder_url = "postgresql://user:password@db.example.com/neondb?sslmode=require"
        pw_hash = auth_service.hash_password("PlaceholderPass!123", iterations=100_000)
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": placeholder_url,
                "DOIT_ENV": "production",
                "DOIT_OWNER_PASSWORD_HASH": pw_hash,
                "DOIT_SESSION_SECRET": "placeholder-session-secret-at-least-32-chars",
                "SARVAM_API_KEY": "placeholder-sarvam-key",
                "DOIT_COOKIE_SECURE": "true",
            },
            clear=False,
        ):
            self.assertTrue(db.is_postgres_configured())
            auth_service.validate_startup_configuration(db.DB_PATH)

    def test_validate_startup_rejects_malformed_postgres_url_without_leaking_secret(self) -> None:
        pw_hash = auth_service.hash_password("PlaceholderPass!123", iterations=100_000)
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": "postgresql://secret_user:secret_pass@/neondb",
                "DOIT_ENV": "production",
                "DOIT_OWNER_PASSWORD_HASH": pw_hash,
                "DOIT_SESSION_SECRET": "placeholder-session-secret-at-least-32-chars",
                "SARVAM_API_KEY": "placeholder-sarvam-key",
                "DOIT_COOKIE_SECURE": "true",
            },
            clear=False,
        ):
            with self.assertRaises(auth_service.AuthConfigurationError) as ctx:
                auth_service.validate_startup_configuration(db.DB_PATH)
            self.assertNotIn("secret_pass", str(ctx.exception))


@unittest.skipUnless(db.is_postgres_configured(), "DATABASE_URL not configured for live PostgreSQL test")
class PostgresLiveIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        db.init_db()
        cls.password = "DisposableCiPgPass!2026"
        pw_hash = auth_service.hash_password(cls.password, iterations=100_000)
        os.environ["DOIT_OWNER_PASSWORD_HASH"] = pw_hash
        os.environ["DOIT_SESSION_SECRET"] = "ci-postgres-session-secret-at-least-32-chars"
        with db.get_connection() as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE role = 'owner' LIMIT 1"
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO users (
                        email, display_name, password_hash, role,
                        is_active, token_version, created_at, updated_at
                    )
                    VALUES (
                        'owner@ci.local', 'Owner', ?, 'owner',
                        1, 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'
                    )
                    """,
                    (pw_hash,),
                )
        auth_service.reset_login_rate_limits()
        cls.client = TestClient(main.app)
        login_resp = cls.client.post("/api/auth/login", json={"password": cls.password})
        assert login_resp.status_code == 200, login_resp.text

    def test_postgres_crud_and_auth_revocation(self) -> None:
        # Tasks CRUD
        t_resp = self.client.post("/api/tasks", json={"title": "PG Task", "priority": "high"})
        self.assertEqual(t_resp.status_code, 201)
        task_id = t_resp.json()["id"]
        self.assertEqual(self.client.get(f"/api/tasks/{task_id}").status_code, 200)
        self.assertEqual(self.client.patch(f"/api/tasks/{task_id}/complete").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/tasks/{task_id}").status_code, 200)

        # Documents CRUD
        d_resp = self.client.post(
            "/api/documents",
            json={"title": "PG Doc", "content": "Postgres works", "document_type": "note"},
        )
        self.assertEqual(d_resp.status_code, 201)
        doc_id = d_resp.json()["id"]
        self.assertEqual(self.client.delete(f"/api/documents/{doc_id}").status_code, 200)

        # Missions CRUD
        m_resp = self.client.post(
            "/api/missions",
            json={
                "objective": "Verify PG mission",
                "title": "PG Mission",
                "steps": [
                    {
                        "step_number": 1,
                        "title": "Create note",
                        "description": "Create note",
                        "tool_name": "create_document",
                        "inputs": {"title": "N", "content": "C", "document_type": "note"},
                        "depends_on": [],
                        "requires_approval": True,
                    }
                ],
            },
        )
        self.assertEqual(m_resp.status_code, 201)
        mission_id = m_resp.json()["id"]
        self.assertEqual(self.client.delete(f"/api/missions/{mission_id}").status_code, 200)

        # Logout revokes session in PostgreSQL revoked_sessions
        token = self.client.cookies.get(auth_service.SESSION_COOKIE_NAME)
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 200)
        replay = TestClient(main.app)
        replay.cookies.set(auth_service.SESSION_COOKIE_NAME, token)
        self.assertEqual(replay.get("/api/tasks").status_code, 401)


if __name__ == "__main__":
    unittest.main()
