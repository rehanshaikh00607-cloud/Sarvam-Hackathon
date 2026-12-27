from datetime import datetime, timezone
import base64
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import time
from typing import Any
from urllib.parse import urlparse

from backend.app import db
from backend.app.db import get_connection

SESSION_COOKIE_NAME = "doit_session"
DEFAULT_PBKDF2_ITERATIONS = 600_000
DEFAULT_SESSION_TTL_SECONDS = 86_400
MIN_SESSION_SECRET_LENGTH = 32
MIN_USER_PASSWORD_LENGTH = 10
MAX_USER_PASSWORD_LENGTH = 512
DEFAULT_LOGIN_MAX_ATTEMPTS = 5
DEFAULT_LOGIN_WINDOW_SECONDS = 300
_MAX_TRACKED_LOGIN_KEYS = 1000
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s.]+\.[^@\s.]+(?:\.[^@\s.]+)*$")

_FAILED_LOGINS: dict[str, list[float]] = {}
_ENDPOINT_RATE_BUCKETS: dict[str, dict[str, list[float]]] = {}
_DUMMY_PASSWORD_HASH: str | None = None


class AuthConfigurationError(RuntimeError):
    """Raised when required authentication environment configuration is missing or weak."""


class DuplicateEmailError(ValueError):
    """Raised when attempting to register an already-registered email address."""


class AuthValidationError(ValueError):
    """Raised when registration or password-change input fails validation."""


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def hash_password(password: str, iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> str:
    """Generate a PBKDF2-HMAC-SHA256 password hash using Python's standard library."""
    if not password:
        raise ValueError("Password must not be empty.")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64url_encode(salt)}${_b64url_encode(dk)}"


def is_valid_password_hash(encoded_hash: str) -> bool:
    """Return True if encoded_hash has a valid pbkdf2_sha256 format."""
    parts = encoded_hash.strip().split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        if iterations < 100_000:
            return False
        salt = _b64url_decode(parts[2])
        dk = _b64url_decode(parts[3])
        return len(salt) >= 16 and len(dk) == 32
    except Exception:
        return False


def verify_password(password: str, encoded_hash: str) -> bool:
    """Verify a plaintext password against a PBKDF2-HMAC-SHA256 hash in constant time."""
    if not password or not is_valid_password_hash(encoded_hash):
        return False
    _, iter_str, salt_b64, dk_b64 = encoded_hash.strip().split("$")
    iterations = int(iter_str)
    salt = _b64url_decode(salt_b64)
    expected_dk = _b64url_decode(dk_b64)
    actual_dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual_dk, expected_dk)


def _get_owner_password_hash() -> str:
    return os.environ.get("DOIT_OWNER_PASSWORD_HASH", "").strip()


def _get_session_secret() -> str:
    return os.environ.get("DOIT_SESSION_SECRET", "").strip()


def get_session_ttl_seconds() -> int:
    raw = os.environ.get("DOIT_SESSION_TTL_SECONDS", "").strip()
    if not raw:
        return DEFAULT_SESSION_TTL_SECONDS
    try:
        ttl = int(raw)
        return ttl if ttl > 0 else DEFAULT_SESSION_TTL_SECONDS
    except ValueError:
        return DEFAULT_SESSION_TTL_SECONDS


def is_auth_configured() -> bool:
    """Return True only when both owner password hash and strong session secret are configured."""
    password_hash = _get_owner_password_hash()
    secret = _get_session_secret()
    return is_valid_password_hash(password_hash) and len(secret) >= MIN_SESSION_SECRET_LENGTH


def require_session_secret() -> str:
    """Return a strong DOIT_SESSION_SECRET or raise AuthConfigurationError."""
    secret = _get_session_secret()
    if len(secret) < MIN_SESSION_SECRET_LENGTH:
        raise AuthConfigurationError(
            f"Authentication is not configured: DOIT_SESSION_SECRET must be at least {MIN_SESSION_SECRET_LENGTH} characters."
        )
    return secret


def require_auth_configured() -> tuple[str, str]:
    """Return (password_hash, session_secret) or raise AuthConfigurationError (fail-closed)."""
    password_hash = _get_owner_password_hash()
    secret = require_session_secret()
    if not is_valid_password_hash(password_hash):
        raise AuthConfigurationError(
            "Owner authentication is not configured: valid DOIT_OWNER_PASSWORD_HASH is required."
        )
    return password_hash, secret


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_dummy_password_hash() -> str:
    global _DUMMY_PASSWORD_HASH
    if _DUMMY_PASSWORD_HASH is None:
        _DUMMY_PASSWORD_HASH = hash_password("dummy-timing-equalizer-password", iterations=DEFAULT_PBKDF2_ITERATIONS)
    return _DUMMY_PASSWORD_HASH


def normalize_email(email: str) -> str:
    """Normalize and validate an email address."""
    cleaned = email.strip().lower()
    if not cleaned or len(cleaned) > 254 or not _EMAIL_RE.match(cleaned):
        raise AuthValidationError("Please provide a valid email address.")
    return cleaned


def validate_user_password(password: str) -> str:
    """Validate password length and non-blank content without mutating characters."""
    if not password or not password.strip():
        raise AuthValidationError("Password must not be empty.")
    if len(password) < MIN_USER_PASSWORD_LENGTH:
        raise AuthValidationError(
            f"Password must be at least {MIN_USER_PASSWORD_LENGTH} characters."
        )
    if len(password) > MAX_USER_PASSWORD_LENGTH:
        raise AuthValidationError(
            f"Password must be at most {MAX_USER_PASSWORD_LENGTH} characters."
        )
    if len(set(password)) < 3:
        raise AuthValidationError(
            "Password is too weak; avoid repeating the same character."
        )
    return password


def is_registration_enabled() -> bool:
    """Public registration is disabled by default in production unless explicitly enabled."""
    raw = os.environ.get("DOIT_ALLOW_SIGNUP", "").strip().lower()
    if raw in {"0", "false", "no"}:
        return False
    if raw in {"1", "true", "yes"}:
        return True
    return not is_production_mode()


def _user_public_dict(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "email": str(row["email"]),
        "display_name": str(row["display_name"]),
        "role": str(row["role"]),
        "is_active": bool(row["is_active"]),
        "created_at": str(row["created_at"]),
        "last_login_at": row["last_login_at"],
    }


def register_user(
    *,
    email: str,
    password: str,
    display_name: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Register a new user account (role='user') and return (user_dict, session_token)."""
    secret = require_session_secret()
    norm_email = normalize_email(email)
    valid_pw = validate_user_password(password)
    name = (display_name or "").strip()[:100] or norm_email.split("@", 1)[0][:100]
    pw_hash = hash_password(valid_pw)
    now = _utc_now_iso()

    with get_connection() as conn:
        existing = conn.execute(
            "SELECT id FROM users WHERE email = ?",
            (norm_email,),
        ).fetchone()
        if existing is not None:
            raise DuplicateEmailError("An account with this email already exists.")
        try:
            cur = conn.execute(
                """
                INSERT INTO users (
                    email, display_name, password_hash, role,
                    is_active, token_version, created_at, updated_at, last_login_at
                )
                VALUES (?, ?, ?, 'user', 1, 1, ?, ?, ?)
                """,
                (norm_email, name, pw_hash, now, now, now),
            )
        except (sqlite3.IntegrityError, Exception) as exc:
            if "unique" in str(exc).lower() or isinstance(exc, sqlite3.IntegrityError):
                raise DuplicateEmailError("An account with this email already exists.") from exc
            raise
        user_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    token = create_session_token(
        subject=str(user_id),
        token_version=1,
        role="user",
        secret=secret,
    )
    return _user_public_dict(row), token


def authenticate_user(email: str, password: str) -> tuple[dict[str, Any], str] | None:
    """Authenticate email/password against users table; return (user_dict, token) or None."""
    secret = require_session_secret()
    try:
        norm_email = normalize_email(email)
    except AuthValidationError:
        verify_password(password or "invalid", _get_dummy_password_hash())
        return None

    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE email = ?",
            (norm_email,),
        ).fetchone()
        if row is None:
            verify_password(password, _get_dummy_password_hash())
            return None

        if not verify_password(password, row["password_hash"]):
            return None

        if not bool(row["is_active"]):
            return None

        now = _utc_now_iso()
        conn.execute(
            "UPDATE users SET last_login_at = ?, updated_at = ? WHERE id = ?",
            (now, now, row["id"]),
        )
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()

    token = create_session_token(
        subject=str(updated["id"]),
        token_version=int(updated["token_version"]),
        role=str(updated["role"]),
        secret=secret,
    )
    return _user_public_dict(updated), token


def change_user_password(
    *,
    user_id: int,
    current_password: str,
    new_password: str,
) -> tuple[dict[str, Any], str] | None:
    """Verify current_password, update hash, increment token_version, and issue new token."""
    secret = require_session_secret()
    valid_new = validate_user_password(new_password)

    with get_connection() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None or not bool(row["is_active"]):
            return None
        if not verify_password(current_password, row["password_hash"]):
            return None
        if current_password == valid_new:
            raise AuthValidationError("New password must differ from your current password.")

        new_hash = hash_password(valid_new)
        new_ver = int(row["token_version"]) + 1
        now = _utc_now_iso()
        conn.execute(
            """
            UPDATE users
            SET password_hash = ?, token_version = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_hash, new_ver, now, user_id),
        )
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    token = create_session_token(
        subject=str(user_id),
        token_version=new_ver,
        role=str(updated["role"]),
        secret=secret,
    )
    return _user_public_dict(updated), token


def revoke_all_user_sessions(user_id: int) -> bool:
    """Increment token_version to invalidate all active sessions for user_id."""
    now = _utc_now_iso()
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE users SET token_version = token_version + 1, updated_at = ? WHERE id = ?",
            (now, user_id),
        )
        return cur.rowcount > 0


def get_user_by_id(user_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return None
        return _user_public_dict(row)


def _resolve_unambiguous_owner_row() -> dict[str, Any] | None:
    """Return the single database owner row if unambiguous, else None.

    Returns the row even if inactive so callers can fail closed on inactive owners.
    """
    configured_email = os.environ.get("DOIT_OWNER_EMAIL", "").strip().lower()
    try:
        with get_connection() as conn:
            if configured_email:
                rows = conn.execute(
                    "SELECT id, email, display_name, role, is_active, token_version FROM users WHERE role = 'owner' AND email = ?",
                    (configured_email,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, email, display_name, role, is_active, token_version FROM users WHERE role = 'owner' ORDER BY id ASC"
                ).fetchall()
    except Exception as exc:
        msg = str(exc).lower()
        if "no such table" in msg or "does not exist" in msg:
            return None
        raise
    if len(rows) != 1:
        return None
    return dict(rows[0])


def resolve_session_user_id(session_payload: dict[str, Any] | None) -> int | None:
    """Resolve a verified session payload to an active database users.id, or None.

    Never auto-creates users and never falls back to another account.
    """
    if not isinstance(session_payload, dict):
        return None

    sub = session_payload.get("sub")
    if not isinstance(sub, str) or not sub:
        return None

    if sub == "owner":
        row = _resolve_unambiguous_owner_row()
        if row is None or not bool(row["is_active"]):
            return None
        ver = session_payload.get("ver")
        if isinstance(ver, int) and int(row["token_version"]) != ver:
            return None
        return int(row["id"])

    if not sub.isdigit():
        return None

    user_id = int(sub)
    ver = session_payload.get("ver")
    if not isinstance(ver, int):
        return None

    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, is_active, token_version FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if row is None or not bool(row["is_active"]):
        return None
    if int(row["token_version"]) != ver:
        return None
    return int(row["id"])


def authenticate_owner(password: str) -> str | None:
    """Verify owner password and issue a DB-backed session token when unambiguous."""
    password_hash, secret = require_auth_configured()
    if not verify_password(password, password_hash):
        return None
    owner_row = _resolve_unambiguous_owner_row()
    if owner_row is not None:
        if not bool(owner_row["is_active"]):
            return None
        return create_session_token(
            subject=str(owner_row["id"]),
            token_version=int(owner_row["token_version"]),
            role="owner",
            secret=secret,
        )
    return create_session_token(secret=secret)


def create_session_token(
    *,
    subject: str = "owner",
    token_version: int = 1,
    role: str = "owner",
    secret: str | None = None,
    ttl_seconds: int | None = None,
) -> str:
    """Create a cryptographically signed session token."""
    signing_secret = secret if secret is not None else require_session_secret()
    now = int(time.time())
    ttl = ttl_seconds if ttl_seconds is not None else get_session_ttl_seconds()
    payload = {
        "sub": subject,
        "ver": token_version,
        "role": role,
        "iat": now,
        "exp": now + ttl,
        "jti": secrets.token_urlsafe(24),
    }
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    sig = hmac.new(
        signing_secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def _ensure_revoked_table(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS revoked_sessions (
            jti TEXT PRIMARY KEY,
            expires_at INTEGER NOT NULL
        )
        """
    )


def _is_jti_revoked(jti: str) -> bool:
    now = int(time.time())
    with get_connection() as conn:
        _ensure_revoked_table(conn)
        conn.execute("DELETE FROM revoked_sessions WHERE expires_at <= ?", (now,))
        row = conn.execute(
            "SELECT 1 FROM revoked_sessions WHERE jti = ?",
            (jti,),
        ).fetchone()
        return row is not None


def verify_session_token(token: str) -> dict[str, Any] | None:
    """Validate signature, expiration, structure, revocation, and user token_version."""
    if not token or "." not in token:
        return None
    try:
        secret = require_session_secret()
    except AuthConfigurationError:
        return None

    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts
    try:
        expected_sig = hmac.new(
            secret.encode("utf-8"),
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(provided_sig, expected_sig):
            return None
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        return None

    if not isinstance(payload, dict):
        return None
    sub = payload.get("sub")
    exp = payload.get("exp")
    jti = payload.get("jti")
    if not isinstance(sub, str) or not isinstance(exp, int) or not isinstance(jti, str) or not jti:
        return None
    if exp <= int(time.time()):
        return None
    if _is_jti_revoked(jti):
        return None

    if sub == "owner":
        try:
            require_auth_configured()
        except AuthConfigurationError:
            return None
        owner_row = _resolve_unambiguous_owner_row()
        if owner_row is not None:
            if not bool(owner_row["is_active"]):
                return None
            ver = payload.get("ver")
            if not isinstance(ver, int) or int(owner_row["token_version"]) != ver:
                return None
            payload["user_id"] = int(owner_row["id"])
            payload["role"] = str(owner_row["role"])
            payload["email"] = str(owner_row["email"])
            payload["display_name"] = str(owner_row["display_name"])
            return payload
        payload["user_id"] = None
        return payload

    if not sub.isdigit():
        return None
    user_id = int(sub)
    ver = payload.get("ver")
    if not isinstance(ver, int):
        return None

    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, email, display_name, role, is_active, token_version FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if row is None or not bool(row["is_active"]):
        return None
    if int(row["token_version"]) != ver:
        return None

    payload["user_id"] = int(row["id"])
    payload["role"] = str(row["role"])
    payload["email"] = str(row["email"])
    payload["display_name"] = str(row["display_name"])
    return payload


def revoke_session_token(token: str) -> None:
    """Invalidate a valid session token on logout."""
    payload = verify_session_token(token)
    if not payload:
        return
    with get_connection() as conn:
        _ensure_revoked_table(conn)
        conn.execute(
            "INSERT INTO revoked_sessions (jti, expires_at) VALUES (?, ?) ON CONFLICT (jti) DO NOTHING",
            (payload["jti"], payload["exp"]),
        )


def is_same_origin_request(
    *,
    origin_header: str | None,
    referer_header: str | None,
    host_header: str | None,
    scheme: str,
    forwarded_proto: str | None,
    forwarded_host: str | None,
    allowed_origins: list[str],
) -> bool:
    """Validate Origin/Referer on state-changing requests to prevent CSRF."""
    candidate = (origin_header or "").strip()
    if not candidate and referer_header is not None and referer_header.strip():
        parsed = urlparse(referer_header.strip())
        if not (parsed.scheme and parsed.netloc):
            return False
        candidate = f"{parsed.scheme}://{parsed.netloc}"

    if not candidate:
        return True

    effective_proto = (forwarded_proto or scheme or "http").split(",")[0].strip().lower()
    effective_host = (forwarded_host or host_header or "").split(",")[0].strip().lower()
    expected_self = f"{effective_proto}://{effective_host}" if effective_host else ""

    normalized_candidate = candidate.rstrip("/").lower()
    if expected_self and normalized_candidate == expected_self:
        return True
    if any(normalized_candidate == orig.rstrip("/").lower() for orig in allowed_origins):
        return True
    return False


def _get_login_rate_limit_config() -> tuple[int, int]:
    max_attempts = DEFAULT_LOGIN_MAX_ATTEMPTS
    window_seconds = DEFAULT_LOGIN_WINDOW_SECONDS
    try:
        raw_max = os.environ.get("DOIT_LOGIN_MAX_ATTEMPTS", "").strip()
        if raw_max and int(raw_max) > 0:
            max_attempts = int(raw_max)
    except ValueError:
        pass
    try:
        raw_win = os.environ.get("DOIT_LOGIN_WINDOW_SECONDS", "").strip()
        if raw_win and int(raw_win) > 0:
            window_seconds = int(raw_win)
    except ValueError:
        pass
    return max_attempts, window_seconds


def check_login_rate_limit(client_key: str) -> int | None:
    """Return Retry-After seconds if client_key exceeded failed login attempts, else None."""
    max_attempts, window_seconds = _get_login_rate_limit_config()
    now = time.monotonic()
    cutoff = now - window_seconds
    recent = [ts for ts in _FAILED_LOGINS.get(client_key, []) if ts > cutoff]
    if recent:
        _FAILED_LOGINS[client_key] = recent
    else:
        _FAILED_LOGINS.pop(client_key, None)
        return None

    if len(recent) >= max_attempts:
        retry_after = max(1, int(window_seconds - (now - recent[0])) + 1)
        return retry_after
    return None


def record_failed_login(client_key: str) -> None:
    """Record a failed login timestamp for sliding-window rate limiting."""
    _, window_seconds = _get_login_rate_limit_config()
    now = time.monotonic()
    cutoff = now - window_seconds
    if len(_FAILED_LOGINS) >= _MAX_TRACKED_LOGIN_KEYS and client_key not in _FAILED_LOGINS:
        for k in list(_FAILED_LOGINS.keys()):
            kept = [ts for ts in _FAILED_LOGINS[k] if ts > cutoff]
            if kept:
                _FAILED_LOGINS[k] = kept
            else:
                _FAILED_LOGINS.pop(k, None)
        if len(_FAILED_LOGINS) >= _MAX_TRACKED_LOGIN_KEYS:
            _FAILED_LOGINS.pop(next(iter(_FAILED_LOGINS)), None)

    recent = [ts for ts in _FAILED_LOGINS.get(client_key, []) if ts > cutoff]
    recent.append(now)
    _FAILED_LOGINS[client_key] = recent


def clear_login_failures(client_key: str) -> None:
    """Clear failed login history for client_key after successful authentication."""
    _FAILED_LOGINS.pop(client_key, None)


def reset_login_rate_limits() -> None:
    """Reset in-memory login rate-limit state (for tests)."""
    _FAILED_LOGINS.clear()
    _ENDPOINT_RATE_BUCKETS.clear()


def check_endpoint_rate_limit(
    bucket: str,
    client_key: str,
    *,
    max_requests: int,
    window_seconds: int = 60,
) -> int | None:
    """Sliding-window per-endpoint rate limiter; returns Retry-After seconds or None."""
    now = time.monotonic()
    cutoff = now - window_seconds
    store = _ENDPOINT_RATE_BUCKETS.setdefault(bucket, {})

    if len(store) >= _MAX_TRACKED_LOGIN_KEYS and client_key not in store:
        for k in list(store.keys()):
            kept = [ts for ts in store[k] if ts > cutoff]
            if kept:
                store[k] = kept
            else:
                store.pop(k, None)
        if len(store) >= _MAX_TRACKED_LOGIN_KEYS:
            store.pop(next(iter(store)), None)

    recent = [ts for ts in store.get(client_key, []) if ts > cutoff]
    if len(recent) >= max_requests:
        store[client_key] = recent
        return max(1, int(window_seconds - (now - recent[0])) + 1)

    recent.append(now)
    store[client_key] = recent
    return None


def is_production_mode() -> bool:
    return os.environ.get("DOIT_ENV", "").strip().lower() == "production"


def trust_proxy_headers() -> bool:
    return os.environ.get("DOIT_TRUST_PROXY_HEADERS", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def validate_startup_configuration(db_path) -> None:
    """Validate database target and fail-closed production settings on startup."""
    if db.is_postgres_configured():
        db_url = db.get_database_url()
        parsed = urlparse(db_url)
        if parsed.scheme not in {"postgresql", "postgres"} or not parsed.hostname:
            raise AuthConfigurationError(
                "Invalid DATABASE_URL configuration: PostgreSQL hostname is required."
            )
    else:
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RuntimeError(f"Database directory is not writable: {db_path.parent}") from exc

        if not os.access(db_path.parent, os.W_OK):
            raise RuntimeError(f"Database directory is not writable: {db_path.parent}")
        if db_path.exists() and not os.access(db_path, os.W_OK):
            raise RuntimeError(f"Database file is not writable: {db_path}")

    if not is_production_mode():
        return

    require_auth_configured()

    if not os.environ.get("SARVAM_API_KEY", "").strip():
        raise AuthConfigurationError(
            "Production startup blocked: SARVAM_API_KEY must be configured."
        )

    cookie_secure = os.environ.get("DOIT_COOKIE_SECURE", "").strip().lower()
    if cookie_secure in {"0", "false", "no"}:
        raise AuthConfigurationError(
            "Production startup blocked: DOIT_COOKIE_SECURE cannot be disabled in production."
        )

    raw_ttl = os.environ.get("DOIT_SESSION_TTL_SECONDS", "").strip()
    if raw_ttl:
        try:
            ttl = int(raw_ttl)
            if ttl <= 0:
                raise ValueError("must be positive")
        except ValueError as exc:
            raise AuthConfigurationError(
                "Production startup blocked: DOIT_SESSION_TTL_SECONDS must be a positive integer."
            ) from exc

    raw_origins = os.environ.get("DOIT_ALLOWED_ORIGINS", "")
    origins = [o.strip() for o in raw_origins.split(",") if o.strip()]
    if "*" in origins:
        raise AuthConfigurationError(
            "Production startup blocked: wildcard '*' is not allowed in DOIT_ALLOWED_ORIGINS."
        )


def _cli() -> int:
    print("DOIT AI — Owner Credential Generator")
    print("Your password is never logged or saved by this script.\n")
    pw1 = getpass.getpass("Enter new owner password: ")
    pw2 = getpass.getpass("Confirm owner password: ")
    if not pw1:
        print("Error: Password cannot be empty.", file=sys.stderr)
        return 1
    if pw1 != pw2:
        print("Error: Passwords do not match.", file=sys.stderr)
        return 1
    pw_hash = hash_password(pw1)
    session_secret = secrets.token_urlsafe(48)
    print("\nAdd these lines to your .env or hosting secret manager:\n")
    print(f"DOIT_OWNER_PASSWORD_HASH={pw_hash}")
    print(f"DOIT_SESSION_SECRET={session_secret}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
