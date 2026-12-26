import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from starlette.requests import Request as StarletteRequest

from backend.app import db, main
from backend.app.services import auth_service

os.environ.setdefault("DATABASE_URL", "")


def _make_probe_request(
    *,
    cookie_token: str | None = None,
    query_string: str = "",
    headers: dict[str, str] | None = None,
) -> StarletteRequest:
    raw_headers: list[tuple[bytes, bytes]] = []
    if cookie_token is not None:
        raw_headers.append(
            (b"cookie", f"{auth_service.SESSION_COOKIE_NAME}={cookie_token}".encode("ascii"))
        )
    for k, v in (headers or {}).items():
        raw_headers.append((k.lower().encode("ascii"), v.encode("ascii")))
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/probe",
        "query_string": query_string.encode("ascii"),
        "headers": raw_headers,
    }
    return StarletteRequest(scope)


class RequiredUserIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp_dir.name) / "test_identity.db"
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
        self.owner_password = "OwnerStrongPassword!2026"
        os.environ.pop("DOIT_ENV", None)
        os.environ.pop("DOIT_ALLOW_SIGNUP", None)
        os.environ.pop("DOIT_OWNER_EMAIL", None)
        os.environ["DOIT_OWNER_PASSWORD_HASH"] = auth_service.hash_password(
            self.owner_password, iterations=100_000
        )
        os.environ["DOIT_SESSION_SECRET"] = "test-identity-secret-at-least-32-chars-long"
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

    def _seed_owner_row(self, email: str = "owner@example.com", is_active: int = 1) -> int:
        ts = "2026-12-26T12:00:00+00:00"
        conn = sqlite3.connect(db.DB_PATH)
        cur = conn.execute(
            """
            INSERT INTO users (
                email, display_name, password_hash, role,
                is_active, token_version, created_at, updated_at
            )
            VALUES (?, 'Owner', ?, 'owner', ?, 1, ?, ?)
            """,
            (email, os.environ["DOIT_OWNER_PASSWORD_HASH"], is_active, ts, ts),
        )
        owner_id = int(cur.lastrowid)
        conn.commit()
        conn.close()
        return owner_id

    def test_valid_owner_session_returns_owner_db_user_id(self) -> None:
        owner_id = self._seed_owner_row()
        login_resp = self.client.post("/api/auth/login", json={"password": self.owner_password})
        self.assertEqual(login_resp.status_code, 200)
        token = login_resp.cookies.get(auth_service.SESSION_COOKIE_NAME)

        req = _make_probe_request(cookie_token=token)
        resolved = main.get_required_user_id(req)
        self.assertIsInstance(resolved, int)
        self.assertEqual(resolved, owner_id)

    def test_valid_regular_user_session_returns_db_user_id(self) -> None:
        reg = self.client.post(
            "/api/auth/register",
            json={"email": "alice@example.com", "password": "AliceStrongPass!2026"},
        )
        self.assertEqual(reg.status_code, 201)
        expected_id = reg.json()["user"]["id"]
        token = reg.cookies.get(auth_service.SESSION_COOKIE_NAME)

        req = _make_probe_request(cookie_token=token)
        resolved = main.get_required_user_id(req)
        self.assertIsInstance(resolved, int)
        self.assertEqual(resolved, expected_id)

    def test_missing_invalid_and_expired_sessions_rejected(self) -> None:
        with self.assertRaises(main.HTTPException) as missing_ctx:
            main.get_required_user_id(_make_probe_request())
        self.assertEqual(missing_ctx.exception.status_code, 401)

        with self.assertRaises(main.HTTPException) as invalid_ctx:
            main.get_required_user_id(_make_probe_request(cookie_token="tampered.token"))
        self.assertEqual(invalid_ctx.exception.status_code, 401)

        self._seed_owner_row()
        expired = auth_service.create_session_token(
            subject="1", token_version=1, role="owner", ttl_seconds=-10
        )
        with self.assertRaises(main.HTTPException) as exp_ctx:
            main.get_required_user_id(_make_probe_request(cookie_token=expired))
        self.assertEqual(exp_ctx.exception.status_code, 401)

    def test_inactive_account_rejected_for_user_and_owner(self) -> None:
        reg = self.client.post(
            "/api/auth/register",
            json={"email": "bob@example.com", "password": "BobStrongPass!2026"},
        )
        user_id = reg.json()["user"]["id"]
        user_token = reg.cookies.get(auth_service.SESSION_COOKIE_NAME)

        conn = sqlite3.connect(db.DB_PATH)
        conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (user_id,))
        conn.commit()
        conn.close()

        with self.assertRaises(main.HTTPException) as ctx:
            main.get_required_user_id(_make_probe_request(cookie_token=user_token))
        self.assertEqual(ctx.exception.status_code, 401)

        self._seed_owner_row(is_active=0)
        owner_token = auth_service.create_session_token(subject="owner", role="owner")
        with self.assertRaises(main.HTTPException) as owner_ctx:
            main.get_required_user_id(_make_probe_request(cookie_token=owner_token))
        self.assertEqual(owner_ctx.exception.status_code, 401)

    def test_unresolved_user_id_and_unseeded_owner_fail_without_auto_creating(self) -> None:
        # Unseeded legacy owner session must fail safely and NOT auto-create a user
        owner_token = auth_service.create_session_token(subject="owner", role="owner")
        with self.assertRaises(main.HTTPException) as ctx:
            main.get_required_user_id(_make_probe_request(cookie_token=owner_token))
        self.assertEqual(ctx.exception.status_code, 401)

        conn = sqlite3.connect(db.DB_PATH)
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        conn.close()
        self.assertEqual(count, 0)

        # Deleted user token also fails safely
        deleted_token = auth_service.create_session_token(subject="9999", token_version=1, role="user")
        with self.assertRaises(main.HTTPException) as del_ctx:
            main.get_required_user_id(_make_probe_request(cookie_token=deleted_token))
        self.assertEqual(del_ctx.exception.status_code, 401)

    def test_client_supplied_user_id_cannot_override_session_identity(self) -> None:
        reg = self.client.post(
            "/api/auth/register",
            json={"email": "carol@example.com", "password": "CarolStrongPass!2026"},
        )
        carol_id = reg.json()["user"]["id"]
        carol_token = reg.cookies.get(auth_service.SESSION_COOKIE_NAME)

        # Mount a temporary FastAPI route using Depends(get_required_user_id)
        probe_app = FastAPI()

        @probe_app.post("/probe")
        def probe_endpoint(
            request: Request,
            resolved_user_id: int = Depends(main.get_required_user_id),
        ) -> dict[str, int]:
            return {"resolved_user_id": resolved_user_id}

        probe_client = TestClient(probe_app)
        probe_client.cookies.set(auth_service.SESSION_COOKIE_NAME, carol_token)
        resp = probe_client.post(
            "/probe?user_id=999",
            json={"user_id": 999},
            headers={"X-User-Id": "999", "user_id": "999"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["resolved_user_id"], carol_id)

    def test_multiple_owner_rows_and_doit_owner_email_matching(self) -> None:
        owner1_id = self._seed_owner_row(email="owner1@example.com")
        owner2_id = self._seed_owner_row(email="owner2@example.com")
        owner_token = auth_service.create_session_token(subject="owner", role="owner")

        # Ambiguous multiple owner rows without DOIT_OWNER_EMAIL -> rejected (401)
        os.environ.pop("DOIT_OWNER_EMAIL", None)
        with self.assertRaises(main.HTTPException) as amb_ctx:
            main.get_required_user_id(_make_probe_request(cookie_token=owner_token))
        self.assertEqual(amb_ctx.exception.status_code, 401)

        # Non-matching DOIT_OWNER_EMAIL -> rejected (401)
        os.environ["DOIT_OWNER_EMAIL"] = "nonexistent@example.com"
        with self.assertRaises(main.HTTPException) as mismatch_ctx:
            main.get_required_user_id(_make_probe_request(cookie_token=owner_token))
        self.assertEqual(mismatch_ctx.exception.status_code, 401)

        # Matching DOIT_OWNER_EMAIL (case-insensitive with whitespace) -> resolves uniquely
        os.environ["DOIT_OWNER_EMAIL"] = "  OWNER2@EXAMPLE.COM "
        resolved = main.get_required_user_id(_make_probe_request(cookie_token=owner_token))
        self.assertEqual(resolved, owner2_id)
        self.assertNotEqual(resolved, owner1_id)

    def test_regular_user_token_version_mismatch_rejected(self) -> None:
        reg = self.client.post(
            "/api/auth/register",
            json={"email": "dave@example.com", "password": "DaveStrongPass!2026"},
        )
        self.assertEqual(reg.status_code, 201)
        dave_id = reg.json()["user"]["id"]
        stale_token = reg.cookies.get(auth_service.SESSION_COOKIE_NAME)

        # Valid before version bump
        self.assertEqual(
            main.get_required_user_id(_make_probe_request(cookie_token=stale_token)),
            dave_id,
        )

        # Increment token_version in DB -> stale token rejected with 401
        conn = sqlite3.connect(db.DB_PATH)
        conn.execute(
            "UPDATE users SET token_version = token_version + 1 WHERE id = ?",
            (dave_id,),
        )
        conn.commit()
        conn.close()

        with self.assertRaises(main.HTTPException) as ver_ctx:
            main.get_required_user_id(_make_probe_request(cookie_token=stale_token))
        self.assertEqual(ver_ctx.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
