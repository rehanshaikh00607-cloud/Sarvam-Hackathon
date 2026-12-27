import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import db, main
from backend.app.services import auth_service

os.environ.setdefault("DATABASE_URL", "")


class OwnerAuthenticationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp_dir.name) / "test_auth.db"
        db.init_db()

        self._orig_hash = os.environ.get("DOIT_OWNER_PASSWORD_HASH")
        self._orig_secret = os.environ.get("DOIT_SESSION_SECRET")
        self._orig_cookie_secure = os.environ.get("DOIT_COOKIE_SECURE")

        self.password = "CorrectHorseBatteryStaple!99"
        os.environ["DOIT_OWNER_PASSWORD_HASH"] = auth_service.hash_password(
            self.password, iterations=100_000
        )
        os.environ["DOIT_SESSION_SECRET"] = "test-session-secret-must-be-at-least-32-chars-long"
        os.environ.pop("DOIT_COOKIE_SECURE", None)
        with db.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO users (
                    email, display_name, password_hash, role,
                    is_active, token_version, created_at, updated_at
                )
                VALUES ('owner@test.local', 'Owner', ?, 'owner', 1, 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')
                """,
                (os.environ["DOIT_OWNER_PASSWORD_HASH"],),
            )
        auth_service.reset_login_rate_limits()
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        auth_service.reset_login_rate_limits()
        db.DB_PATH = self._orig_db_path
        if self._orig_hash is None:
            os.environ.pop("DOIT_OWNER_PASSWORD_HASH", None)
        else:
            os.environ["DOIT_OWNER_PASSWORD_HASH"] = self._orig_hash
        if self._orig_secret is None:
            os.environ.pop("DOIT_SESSION_SECRET", None)
        else:
            os.environ["DOIT_SESSION_SECRET"] = self._orig_secret
        if self._orig_cookie_secure is None:
            os.environ.pop("DOIT_COOKIE_SECURE", None)
        else:
            os.environ["DOIT_COOKIE_SECURE"] = self._orig_cookie_secure
        self._tmp_dir.cleanup()

    def test_public_endpoints_accessible_without_login(self) -> None:
        health_resp = self.client.get("/health")
        self.assertEqual(health_resp.status_code, 200)
        self.assertEqual(health_resp.json()["status"], "ok")

        status_resp = self.client.get("/api/auth/status")
        self.assertEqual(status_resp.status_code, 200)
        self.assertEqual(
            status_resp.json(),
            {
                "authenticated": False,
                "auth_configured": True,
                "registration_enabled": auth_service.is_registration_enabled(),
            },
        )

    def test_all_workspace_endpoints_require_authentication(self) -> None:
        protected_requests = [
            ("GET", "/api/tasks"),
            ("POST", "/api/tasks"),
            ("GET", "/api/documents"),
            ("GET", "/api/emails"),
            ("GET", "/api/research/history"),
            ("GET", "/api/calendar/events"),
            ("GET", "/api/reminders"),
            ("GET", "/api/memories"),
            ("GET", "/api/agent/briefing"),
            ("GET", "/api/agent/insights"),
            ("GET", "/api/goals"),
            ("GET", "/api/workflows"),
            ("GET", "/api/missions"),
            ("GET", "/api/languages"),
            ("POST", "/api/voice/transcribe"),
            ("GET", "/api/nonexistent"),
            ("GET", "/api"),
        ]
        for method, path in protected_requests:
            with self.subTest(method=method, path=path):
                resp = self.client.request(method, path)
                self.assertEqual(resp.status_code, 401)
                self.assertEqual(resp.json(), {"detail": "Authentication required."})

    def test_fail_closed_when_auth_config_missing_or_weak(self) -> None:
        os.environ.pop("DOIT_OWNER_PASSWORD_HASH", None)
        self.assertEqual(self.client.get("/api/tasks").status_code, 401)
        login_resp = self.client.post("/api/auth/login", json={"password": self.password})
        self.assertEqual(login_resp.status_code, 503)

        os.environ["DOIT_OWNER_PASSWORD_HASH"] = auth_service.hash_password(
            self.password, iterations=100_000
        )
        os.environ["DOIT_SESSION_SECRET"] = "too-short"
        self.assertEqual(self.client.get("/api/tasks").status_code, 401)
        self.assertEqual(
            self.client.post("/api/auth/login", json={"password": self.password}).status_code,
            503,
        )

    def test_login_logout_cookie_attributes_and_session_invalidation(self) -> None:
        bad = self.client.post("/api/auth/login", json={"password": "wrong-password"})
        self.assertEqual(bad.status_code, 401)

        ok = self.client.post("/api/auth/login", json={"password": self.password})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json(), {"authenticated": True})
        set_cookie = ok.headers.get("set-cookie", "")
        self.assertIn("doit_session=", set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("samesite=lax", set_cookie.lower())

        saved_token = self.client.cookies.get(auth_service.SESSION_COOKIE_NAME)
        self.assertTrue(saved_token)

        self.assertEqual(self.client.get("/api/tasks").status_code, 200)
        status_after = self.client.get("/api/auth/status").json()
        self.assertTrue(status_after["authenticated"])

        logout = self.client.post("/api/auth/logout")
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(logout.json(), {"authenticated": False})

        # Even if an attacker replays the pre-logout cookie, it is revoked server-side
        replay_client = TestClient(main.app)
        replay_client.cookies.set(auth_service.SESSION_COOKIE_NAME, saved_token)
        self.assertEqual(replay_client.get("/api/tasks").status_code, 401)

    def test_tampered_malformed_and_expired_tokens_rejected(self) -> None:
        for bad_token in [
            "not-a-token",
            "abc.def",
            f"{auth_service.create_session_token()}tampered",
        ]:
            c = TestClient(main.app)
            c.cookies.set(auth_service.SESSION_COOKIE_NAME, bad_token)
            self.assertEqual(c.get("/api/tasks").status_code, 401)

        expired = auth_service.create_session_token(ttl_seconds=-10)
        c_exp = TestClient(main.app)
        c_exp.cookies.set(auth_service.SESSION_COOKIE_NAME, expired)
        self.assertEqual(c_exp.get("/api/tasks").status_code, 401)

    def test_secure_cookie_flag_enabled_for_https_and_csrf_origin_blocked(self) -> None:
        with patch.dict(os.environ, {"DOIT_TRUST_PROXY_HEADERS": "true"}, clear=False):
            https_login = self.client.post(
                "/api/auth/login",
                json={"password": self.password},
                headers={"x-forwarded-proto": "https", "host": "doit.example.com"},
            )
            self.assertEqual(https_login.status_code, 200)
            self.assertIn("Secure", https_login.headers.get("set-cookie", ""))

        # Cross-origin state-changing request must be rejected with 403
        cross_site = self.client.post(
            "/api/tasks",
            json={"title": "CSRF attempt"},
            headers={"origin": "https://evil.example.net", "host": "127.0.0.1:8000"},
        )
        self.assertEqual(cross_site.status_code, 403)

    def test_malformed_origin_and_referer_rejected_while_same_origin_allowed(self) -> None:
        for bad_headers in [
            {"origin": "null", "host": "127.0.0.1:8000"},
            {"origin": "not-a-url", "host": "127.0.0.1:8000"},
            {"referer": "not-a-url", "host": "127.0.0.1:8000"},
            {"referer": "https://attacker.example/form", "host": "127.0.0.1:8000"},
        ]:
            with self.subTest(bad_headers=bad_headers):
                resp = self.client.post(
                    "/api/auth/login",
                    json={"password": self.password},
                    headers=bad_headers,
                )
                self.assertEqual(resp.status_code, 403)

        ok_same_origin = self.client.post(
            "/api/auth/login",
            json={"password": self.password},
            headers={"origin": "http://127.0.0.1:8000", "host": "127.0.0.1:8000"},
        )
        self.assertEqual(ok_same_origin.status_code, 200)

    def test_login_rate_limiting_returns_429_and_recovers(self) -> None:
        with patch.dict(os.environ, {"DOIT_TRUST_PROXY_HEADERS": "true"}, clear=False):
            for _ in range(5):
                r = self.client.post(
                    "/api/auth/login",
                    json={"password": "wrong-password"},
                    headers={"x-forwarded-for": "203.0.113.10"},
                )
                self.assertEqual(r.status_code, 401)

            blocked = self.client.post(
                "/api/auth/login",
                json={"password": self.password},
                headers={"x-forwarded-for": "203.0.113.10"},
            )
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("retry-after", {k.lower() for k in blocked.headers.keys()})

            # Different client IP is not locked out
            other_ip = self.client.post(
                "/api/auth/login",
                json={"password": self.password},
                headers={"x-forwarded-for": "203.0.113.11"},
            )
            self.assertEqual(other_ip.status_code, 200)

    def test_session_fixation_prevented_and_openapi_docs_disabled(self) -> None:
        r1 = self.client.post("/api/auth/login", json={"password": self.password})
        self.assertEqual(r1.status_code, 200)
        old_token = self.client.cookies.get(auth_service.SESSION_COOKIE_NAME)

        # Logging in again with old cookie revokes old token and issues a new one
        r2 = self.client.post("/api/auth/login", json={"password": self.password})
        self.assertEqual(r2.status_code, 200)
        new_token = self.client.cookies.get(auth_service.SESSION_COOKIE_NAME)
        self.assertNotEqual(old_token, new_token)

        old_client = TestClient(main.app)
        old_client.cookies.set(auth_service.SESSION_COOKIE_NAME, old_token)
        self.assertEqual(old_client.get("/api/tasks").status_code, 401)

        # /docs, /redoc, /openapi.json disabled by default in production
        for doc_path in ("/docs", "/redoc", "/openapi.json"):
            resp = self.client.get(doc_path)
            self.assertEqual(resp.status_code, 404)

    def test_unconfigured_login_error_does_not_leak_env_var_names(self) -> None:
        os.environ.pop("DOIT_OWNER_PASSWORD_HASH", None)
        resp = self.client.post("/api/auth/login", json={"password": self.password})
        self.assertEqual(resp.status_code, 503)
        self.assertNotIn("DOIT_OWNER_PASSWORD_HASH", resp.text)
        self.assertNotIn("DOIT_SESSION_SECRET", resp.text)

    def test_production_startup_validation_fails_closed_on_invalid_config(self) -> None:
        base_env = {
            "DOIT_ENV": "production",
            "DOIT_OWNER_PASSWORD_HASH": os.environ["DOIT_OWNER_PASSWORD_HASH"],
            "DOIT_SESSION_SECRET": os.environ["DOIT_SESSION_SECRET"],
            "SARVAM_API_KEY": "test-sarvam-key",
            "DOIT_COOKIE_SECURE": "true",
        }
        with patch.dict(os.environ, base_env, clear=False):
            auth_service.validate_startup_configuration(db.DB_PATH)

        bad_cases = [
            {**base_env, "DOIT_OWNER_PASSWORD_HASH": "not-a-hash"},
            {**base_env, "DOIT_SESSION_SECRET": "short"},
            {**base_env, "SARVAM_API_KEY": ""},
            {**base_env, "DOIT_COOKIE_SECURE": "false"},
            {**base_env, "DOIT_ALLOWED_ORIGINS": "*"},
            {**base_env, "DOIT_SESSION_TTL_SECONDS": "abc"},
        ]
        for env_case in bad_cases:
            with patch.dict(os.environ, env_case, clear=False):
                with self.assertRaises(auth_service.AuthConfigurationError):
                    auth_service.validate_startup_configuration(db.DB_PATH)

    def test_forwarded_headers_ignored_unless_trusted_proxy_enabled(self) -> None:
        # Without DOIT_TRUST_PROXY_HEADERS=true, X-Forwarded-Proto: https is NOT trusted
        r_untrusted = self.client.post(
            "/api/auth/login",
            json={"password": self.password},
            headers={"x-forwarded-proto": "https", "host": "doit.example.com"},
        )
        self.assertEqual(r_untrusted.status_code, 200)
        self.assertNotIn("Secure", r_untrusted.headers.get("set-cookie", ""))

        with patch.dict(os.environ, {"DOIT_TRUST_PROXY_HEADERS": "true"}, clear=False):
            r_trusted = self.client.post(
                "/api/auth/login",
                json={"password": self.password},
                headers={"x-forwarded-proto": "https", "host": "doit.example.com"},
            )
            self.assertEqual(r_trusted.status_code, 200)
            self.assertIn("Secure", r_trusted.headers.get("set-cookie", ""))

    def test_ai_endpoint_rate_limiting_returns_429(self) -> None:
        self.assertEqual(
            self.client.post("/api/auth/login", json={"password": self.password}).status_code,
            200,
        )
        for _ in range(10):
            # Validation fails (422) after passing rate-limiter
            r = self.client.post("/api/research", json={})
            self.assertEqual(r.status_code, 422)

        throttled = self.client.post("/api/research", json={})
        self.assertEqual(throttled.status_code, 429)
        self.assertIn("retry-after", {k.lower() for k in throttled.headers.keys()})


if __name__ == "__main__":
    unittest.main()
