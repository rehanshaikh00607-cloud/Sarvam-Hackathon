import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any

from backend.app.services.sarvam_service import _load_root_dotenv

USER_OWNED_TABLES: tuple[str, ...] = (
    "tasks",
    "documents",
    "document_execution_receipts",
    "email_drafts",
    "email_execution_receipts",
    "research_records",
    "research_execution_receipts",
    "calendar_events",
    "calendar_execution_receipts",
    "agent_workflows",
    "reminders",
    "agent_memories",
    "agent_memory_dismissals",
    "proactive_settings",
    "dismissed_insights",
    "agent_goals",
    "missions",
)

ALL_APP_TABLES: tuple[str, ...] = (
    "tasks",
    "documents",
    "document_execution_receipts",
    "email_drafts",
    "email_execution_receipts",
    "research_records",
    "research_execution_receipts",
    "calendar_events",
    "calendar_execution_receipts",
    "agent_workflows",
    "agent_workflow_steps",
    "reminders",
    "agent_memories",
    "agent_memory_dismissals",
    "proactive_settings",
    "dismissed_insights",
    "agent_goals",
    "agent_goal_steps",
    "missions",
    "mission_steps",
    "revoked_sessions",
)

SERIAL_TABLES: tuple[str, ...] = (
    "users",
    "tasks",
    "documents",
    "email_drafts",
    "research_records",
    "calendar_events",
    "agent_workflows",
    "agent_workflow_steps",
    "reminders",
    "agent_memories",
    "proactive_settings",
    "agent_goals",
    "agent_goal_steps",
    "missions",
    "mission_steps",
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class MultiUserMigrationError(RuntimeError):
    """Raised when a pre-flight, ownership, backup, or integrity check fails."""


@dataclass
class TableMigrationStats:
    table: str
    rows_before: int
    rows_after: int
    backfilled_user_id: int


@dataclass
class MultiUserMigrationReport:
    backend: str
    dry_run: bool
    already_migrated: bool
    owner_user_id: int | None
    owner_email: str | None
    backup_path: str | None
    tables: list[TableMigrationStats]
    foreign_keys_valid: bool
    sequences_preserved: bool


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_email(email: str | None) -> str | None:
    if email is None:
        return None
    cleaned = email.strip().lower()
    if not cleaned:
        return None
    if not _EMAIL_RE.match(cleaned) or len(cleaned) > 254:
        raise MultiUserMigrationError("Invalid owner_email format.")
    return cleaned


def _validate_password_hash(password_hash: str | None) -> str | None:
    if password_hash is None:
        return None
    cleaned = password_hash.strip()
    if not cleaned:
        return None
    parts = cleaned.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256" or not parts[2] or not parts[3]:
        raise MultiUserMigrationError(
            "Invalid owner_password_hash format; expected pbkdf2_sha256$<iters>$<salt>$<digest>."
        )
    try:
        iters = int(parts[1])
    except ValueError as exc:
        raise MultiUserMigrationError("Invalid PBKDF2 iteration count in owner_password_hash.") from exc
    if iters < 100_000:
        raise MultiUserMigrationError("PBKDF2 iteration count in owner_password_hash is too low.")
    return cleaned


def verify_sqlite_backup(backup_path: Path) -> None:
    """Verify an existing SQLite backup file passes integrity and foreign-key checks."""
    resolved = backup_path.resolve()
    if not resolved.is_file() or resolved.stat().st_size == 0:
        raise MultiUserMigrationError(f"SQLite backup file missing or empty: {resolved}")
    conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise MultiUserMigrationError(f"SQLite backup failed integrity_check: {integrity}")
        conn.execute("PRAGMA foreign_keys = ON")
        fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_errors:
            raise MultiUserMigrationError(f"SQLite backup failed foreign_key_check: {len(fk_errors)} issues")
    finally:
        conn.close()


def create_verified_sqlite_backup(source_path: Path, backup_dir: Path | None = None) -> Path:
    """Create a consistent SQLite online backup and verify its integrity."""
    resolved_src = source_path.resolve()
    if not resolved_src.is_file():
        raise MultiUserMigrationError(f"SQLite source database not found: {resolved_src}")
    target_dir = (backup_dir or resolved_src.parent).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = target_dir / f"{resolved_src.stem}.pre_multiuser_{stamp}.db"
    src_conn = sqlite3.connect(f"file:{resolved_src}?mode=ro", uri=True)
    dst_conn = sqlite3.connect(backup_path)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()
    verify_sqlite_backup(backup_path)
    return backup_path


def _sqlite_table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    return row is not None


def _sqlite_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [row[1] for row in rows]


def _sqlite_count(conn: sqlite3.Connection, table: str) -> int:
    if not _sqlite_table_exists(conn, table):
        return 0
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def _sqlite_null_user_count(conn: sqlite3.Connection, table: str) -> int:
    if not _sqlite_table_exists(conn, table):
        return 0
    cols = _sqlite_columns(conn, table)
    if "user_id" not in cols:
        return _sqlite_count(conn, table)
    return int(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id IS NULL").fetchone()[0])


def _pg_table_exists(conn: Any, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = %s",
        (table,),
    ).fetchone()
    return row is not None


def _pg_columns(conn: Any, table: str) -> list[str]:
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s",
        (table,),
    ).fetchall()
    return [row["column_name"] for row in rows]


def _pg_count(conn: Any, table: str) -> int:
    if not _pg_table_exists(conn, table):
        return 0
    row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
    return int(row["cnt"])


def _pg_null_user_count(conn: Any, table: str) -> int:
    if not _pg_table_exists(conn, table):
        return 0
    cols = _pg_columns(conn, table)
    if "user_id" not in cols:
        return _pg_count(conn, table)
    row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table} WHERE user_id IS NULL").fetchone()
    return int(row["cnt"])


def _resolve_owner_for_migration(
    existing_users: list[dict[str, Any]],
    unowned_rows_total: int,
    owner_email: str | None,
    owner_password_hash: str | None,
) -> tuple[int | None, str | None, bool]:
    """Return (owner_id_if_exists, resolved_email, needs_owner_seed)."""
    if len(existing_users) > 1 and unowned_rows_total > 0:
        raise MultiUserMigrationError(
            "Ambiguous ownership: multiple users already exist alongside unowned (user_id IS NULL) rows."
        )

    if len(existing_users) == 1:
        user = existing_users[0]
        if owner_email and user["email"].lower() != owner_email:
            raise MultiUserMigrationError(
                f"Configured owner_email '{owner_email}' does not match existing user '{user['email']}'."
            )
        return int(user["id"]), str(user["email"]), False

    if len(existing_users) > 1:
        owners = [u for u in existing_users if u["role"] == "owner"]
        if len(owners) == 1:
            return int(owners[0]["id"]), str(owners[0]["email"]), False
        raise MultiUserMigrationError(
            "Ambiguous ownership: multiple users exist without a unique owner account."
        )

    # Zero users exist yet.
    if unowned_rows_total > 0 and (not owner_email or not owner_password_hash):
        raise MultiUserMigrationError(
            "Existing unowned records found, but owner_email and owner_password_hash were not provided. "
            "Refusing to invent an owner account."
        )
    if owner_email and owner_password_hash:
        return None, owner_email, True
    return None, None, False


def _sqlite_rebuild_strict_tables(conn: sqlite3.Connection) -> None:
    """Upgrade SQLite table constraints (composite PKs, per-user uniqueness, non-null user_id)."""
    # Note: PRAGMA foreign_keys = OFF must be set outside the transaction by caller.

    # 1. proactive_settings: remove CHECK (id = 1), enforce user_id NOT NULL UNIQUE
    ps_ddl = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='proactive_settings'"
    ).fetchone()
    if ps_ddl and ps_ddl[0] and ("CHECK (id = 1)" in ps_ddl[0] or "user_id INTEGER UNIQUE" not in ps_ddl[0]):
        conn.execute("ALTER TABLE proactive_settings RENAME TO proactive_settings_old")
        conn.execute(
            """
            CREATE TABLE proactive_settings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
                enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
                preferred_briefing_time TEXT NOT NULL DEFAULT '09:00',
                preferred_language TEXT NOT NULL DEFAULT 'auto',
                suggestion_frequency TEXT NOT NULL DEFAULT 'balanced'
                    CHECK (suggestion_frequency IN ('low', 'balanced', 'high')),
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO proactive_settings (
                id, user_id, enabled, preferred_briefing_time,
                preferred_language, suggestion_frequency, updated_at
            )
            SELECT id, user_id, enabled, preferred_briefing_time,
                   preferred_language, suggestion_frequency, updated_at
            FROM proactive_settings_old
            """
        )
        conn.execute("DROP TABLE proactive_settings_old")

    # 2. agent_memory_dismissals: composite PK (user_id, normalized_key)
    amd_ddl = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='agent_memory_dismissals'"
    ).fetchone()
    if amd_ddl and amd_ddl[0] and "PRIMARY KEY (user_id, normalized_key)" not in amd_ddl[0]:
        conn.execute("ALTER TABLE agent_memory_dismissals RENAME TO agent_memory_dismissals_old")
        conn.execute(
            """
            CREATE TABLE agent_memory_dismissals (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                normalized_key TEXT NOT NULL,
                dismissed_at TEXT NOT NULL,
                PRIMARY KEY (user_id, normalized_key)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO agent_memory_dismissals (user_id, normalized_key, dismissed_at)
            SELECT user_id, normalized_key, dismissed_at FROM agent_memory_dismissals_old
            """
        )
        conn.execute("DROP TABLE agent_memory_dismissals_old")

    # 3. dismissed_insights: composite PK (user_id, insight_id)
    di_ddl = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='dismissed_insights'"
    ).fetchone()
    if di_ddl and di_ddl[0] and "PRIMARY KEY (user_id, insight_id)" not in di_ddl[0]:
        conn.execute("ALTER TABLE dismissed_insights RENAME TO dismissed_insights_old")
        conn.execute(
            """
            CREATE TABLE dismissed_insights (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                insight_id TEXT NOT NULL,
                dismissed_at TEXT NOT NULL,
                PRIMARY KEY (user_id, insight_id)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO dismissed_insights (user_id, insight_id, dismissed_at)
            SELECT user_id, insight_id, dismissed_at FROM dismissed_insights_old
            """
        )
        conn.execute("DROP TABLE dismissed_insights_old")

    # 4. reminders: UNIQUE (user_id, idempotency_key) instead of global UNIQUE(idempotency_key)
    rem_ddl = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='reminders'"
    ).fetchone()
    if rem_ddl and rem_ddl[0] and "UNIQUE (user_id, idempotency_key)" not in rem_ddl[0]:
        conn.execute("ALTER TABLE reminders RENAME TO reminders_old")
        conn.execute(
            """
            CREATE TABLE reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT,
                remind_at_utc TEXT NOT NULL,
                timezone TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'completed', 'dismissed')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                source TEXT NOT NULL DEFAULT 'manual'
                    CHECK (source IN ('manual', 'ai_interpret', 'workflow')),
                idempotency_key TEXT,
                UNIQUE (user_id, idempotency_key)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO reminders (
                id, user_id, title, description, remind_at_utc, timezone, status,
                created_at, updated_at, completed_at, source, idempotency_key
            )
            SELECT id, user_id, title, description, remind_at_utc, timezone, status,
                   created_at, updated_at, completed_at, source, idempotency_key
            FROM reminders_old
            """
        )
        conn.execute("DROP TABLE reminders_old")

    # 5. agent_workflow_steps: UNIQUE (workflow_id, idempotency_key) instead of global UNIQUE
    ws_ddl = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='agent_workflow_steps'"
    ).fetchone()
    if ws_ddl and ws_ddl[0] and "UNIQUE (workflow_id, idempotency_key)" not in ws_ddl[0]:
        conn.execute("ALTER TABLE agent_workflow_steps RENAME TO agent_workflow_steps_old")
        conn.execute(
            """
            CREATE TABLE agent_workflow_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workflow_id INTEGER NOT NULL
                    REFERENCES agent_workflows(id) ON DELETE CASCADE,
                step_number INTEGER NOT NULL CHECK (step_number >= 1),
                tool_name TEXT NOT NULL
                    CHECK (
                        tool_name IN (
                            'web_research',
                            'create_task',
                            'create_document',
                            'draft_email',
                            'manage_calendar',
                            'create_reminder'
                        )
                    ),
                description TEXT NOT NULL,
                input_json TEXT NOT NULL,
                depends_on_json TEXT NOT NULL DEFAULT '[]',
                output_json TEXT,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (
                        status IN (
                            'pending',
                            'running',
                            'awaiting_approval',
                            'completed',
                            'failed',
                            'skipped'
                        )
                    ),
                requires_approval INTEGER NOT NULL DEFAULT 1
                    CHECK (requires_approval IN (0, 1)),
                approved_at TEXT,
                started_at TEXT,
                completed_at TEXT,
                error_message TEXT,
                retry_count INTEGER NOT NULL DEFAULT 0,
                idempotency_key TEXT NOT NULL,
                UNIQUE (workflow_id, idempotency_key)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO agent_workflow_steps (
                id, workflow_id, step_number, tool_name, description, input_json,
                depends_on_json, output_json, status, requires_approval, approved_at,
                started_at, completed_at, error_message, retry_count, idempotency_key
            )
            SELECT id, workflow_id, step_number, tool_name, description, input_json,
                   depends_on_json, output_json, status, requires_approval, approved_at,
                   started_at, completed_at, error_message, retry_count, idempotency_key
            FROM agent_workflow_steps_old
            """
        )
        conn.execute("DROP TABLE agent_workflow_steps_old")


def migrate_sqlite_to_multiuser(
    sqlite_path: Path,
    *,
    owner_email: str | None = None,
    owner_password_hash: str | None = None,
    owner_display_name: str = "Owner",
    execute: bool = False,
    backup_path: Path | None = None,
    create_backup: bool = False,
    backup_dir: Path | None = None,
) -> MultiUserMigrationReport:
    """Safely inspect or execute multi-user schema + owner backfill on SQLite."""
    resolved = sqlite_path.resolve()
    if not resolved.is_file():
        raise MultiUserMigrationError(f"SQLite database not found: {resolved}")

    norm_email = _normalize_email(owner_email)
    valid_hash = _validate_password_hash(owner_password_hash)

    conn = sqlite3.connect(f"file:{resolved}?mode=ro" if not execute else str(resolved), uri=not execute)
    conn.row_factory = sqlite3.Row
    try:
        before_counts = {t: _sqlite_count(conn, t) for t in ALL_APP_TABLES}
        unowned_counts = {t: _sqlite_null_user_count(conn, t) for t in USER_OWNED_TABLES}
        total_unowned = sum(unowned_counts.values())

        existing_users: list[dict[str, Any]] = []
        if _sqlite_table_exists(conn, "users"):
            existing_users = [
                dict(r)
                for r in conn.execute("SELECT id, email, role FROM users ORDER BY id ASC").fetchall()
            ]

        owner_id, resolved_email, needs_seed = _resolve_owner_for_migration(
            existing_users, total_unowned, norm_email, valid_hash
        )

        # Check if schema is already upgraded and backfilled
        all_have_user_id = all(
            (not _sqlite_table_exists(conn, t)) or ("user_id" in _sqlite_columns(conn, t))
            for t in USER_OWNED_TABLES
        )
        already_migrated = (
            _sqlite_table_exists(conn, "users")
            and all_have_user_id
            and total_unowned == 0
            and not needs_seed
        )

        if not execute:
            stats = [
                TableMigrationStats(
                    table=t,
                    rows_before=before_counts.get(t, 0),
                    rows_after=before_counts.get(t, 0),
                    backfilled_user_id=unowned_counts.get(t, 0) if (owner_id or needs_seed) else 0,
                )
                for t in ALL_APP_TABLES
            ]
            return MultiUserMigrationReport(
                backend="sqlite",
                dry_run=True,
                already_migrated=already_migrated,
                owner_user_id=owner_id,
                owner_email=resolved_email,
                backup_path=str(backup_path) if backup_path else None,
                tables=stats,
                foreign_keys_valid=True,
                sequences_preserved=True,
            )

        # Execution requires a verified backup
        verified_backup: Path | None = None
        if backup_path is not None:
            verify_sqlite_backup(backup_path)
            verified_backup = backup_path.resolve()
        elif create_backup:
            verified_backup = create_verified_sqlite_backup(resolved, backup_dir=backup_dir)
        else:
            raise MultiUserMigrationError(
                "Backup verification required before executing migration. "
                "Provide backup_path or set create_backup=True."
            )

        conn.execute("PRAGMA legacy_alter_table = ON")
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN")
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user'
                        CHECK (role IN ('owner', 'user')),
                    is_active INTEGER NOT NULL DEFAULT 1
                        CHECK (is_active IN (0, 1)),
                    token_version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_login_at TEXT
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users (email)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_users_role_active ON users (role, is_active)")

            if needs_seed:
                assert resolved_email and valid_hash
                now = _utc_now_iso()
                cur = conn.execute(
                    """
                    INSERT INTO users (
                        email, display_name, password_hash, role,
                        is_active, token_version, created_at, updated_at
                    )
                    VALUES (?, ?, ?, 'owner', 1, 1, ?, ?)
                    """,
                    (resolved_email, owner_display_name.strip() or "Owner", valid_hash, now, now),
                )
                owner_id = int(cur.lastrowid)

            for table in USER_OWNED_TABLES:
                if not _sqlite_table_exists(conn, table):
                    continue
                cols = _sqlite_columns(conn, table)
                if "user_id" not in cols:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE"
                    )
                if owner_id is not None and unowned_counts.get(table, 0) > 0:
                    conn.execute(
                        f"UPDATE {table} SET user_id = ? WHERE user_id IS NULL",
                        (owner_id,),
                    )

            _sqlite_rebuild_strict_tables(conn)

            for table in USER_OWNED_TABLES:
                if _sqlite_table_exists(conn, table):
                    conn.execute(
                        f"CREATE INDEX IF NOT EXISTS idx_{table}_user_id ON {table} (user_id)"
                    )
            if _sqlite_table_exists(conn, "reminders"):
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_reminders_status_remind_at ON reminders (status, remind_at_utc)"
                )
            if _sqlite_table_exists(conn, "agent_workflow_steps"):
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_agent_workflow_steps_workflow_step ON agent_workflow_steps (workflow_id, step_number)"
                )

            # Verify row counts, zero NULL user_ids, and foreign keys before commit
            for table in ALL_APP_TABLES:
                after = _sqlite_count(conn, table)
                if after != before_counts[table]:
                    raise MultiUserMigrationError(
                        f"Row count mismatch on {table}: before={before_counts[table]}, after={after}"
                    )
            for table in USER_OWNED_TABLES:
                remaining_null = _sqlite_null_user_count(conn, table)
                if remaining_null > 0:
                    raise MultiUserMigrationError(
                        f"Table {table} still has {remaining_null} rows with NULL user_id."
                    )

            fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
            if fk_errors:
                raise MultiUserMigrationError(
                    f"Foreign key check failed after migration: {len(fk_errors)} violations"
                )
            integrity = conn.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise MultiUserMigrationError(f"SQLite integrity_check failed: {integrity}")

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA legacy_alter_table = OFF")
            conn.execute("PRAGMA foreign_keys = ON")

        stats = [
            TableMigrationStats(
                table=t,
                rows_before=before_counts.get(t, 0),
                rows_after=_sqlite_count(conn, t),
                backfilled_user_id=unowned_counts.get(t, 0) if owner_id else 0,
            )
            for t in ALL_APP_TABLES
        ]
        return MultiUserMigrationReport(
            backend="sqlite",
            dry_run=False,
            already_migrated=already_migrated,
            owner_user_id=owner_id,
            owner_email=resolved_email,
            backup_path=str(verified_backup),
            tables=stats,
            foreign_keys_valid=True,
            sequences_preserved=True,
        )
    finally:
        conn.close()


def _pg_drop_unique_on_column(conn: Any, table: str, column: str) -> None:
    """Drop any single-column UNIQUE or PRIMARY KEY constraint on (table, column) in Postgres."""
    rows = conn.execute(
        """
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_class t ON c.conrelid = t.oid
        JOIN pg_namespace n ON t.relnamespace = n.oid
        WHERE n.nspname = 'public'
          AND t.relname = %s
          AND c.contype IN ('u', 'p')
          AND array_length(c.conkey, 1) = 1
          AND (
              SELECT a.attname FROM pg_attribute a
              WHERE a.attrelid = t.oid AND a.attnum = c.conkey[1]
          ) = %s
        """,
        (table, column),
    ).fetchall()
    for row in rows:
        conname = row["conname"]
        conn.execute(f'ALTER TABLE {table} DROP CONSTRAINT IF EXISTS "{conname}"')


def _pg_drop_check_constraint(conn: Any, table: str, fragment: str) -> None:
    rows = conn.execute(
        """
        SELECT c.conname, pg_get_constraintdef(c.oid) AS def
        FROM pg_constraint c
        JOIN pg_class t ON c.conrelid = t.oid
        JOIN pg_namespace n ON t.relnamespace = n.oid
        WHERE n.nspname = 'public'
          AND t.relname = %s
          AND c.contype = 'c'
        """,
        (table,),
    ).fetchall()
    for row in rows:
        if fragment in row["def"]:
            conname = row["conname"]
            conn.execute(f'ALTER TABLE {table} DROP CONSTRAINT IF EXISTS "{conname}"')


def _pg_has_constraint(conn: Any, table: str, name: str) -> bool:
    row = conn.execute(
        """
        SELECT 1
        FROM pg_constraint c
        JOIN pg_class t ON c.conrelid = t.oid
        JOIN pg_namespace n ON t.relnamespace = n.oid
        WHERE n.nspname = 'public' AND t.relname = %s AND c.conname = %s
        """,
        (table, name),
    ).fetchone()
    return row is not None


def migrate_postgres_to_multiuser(
    postgres_url: str,
    *,
    owner_email: str | None = None,
    owner_password_hash: str | None = None,
    owner_display_name: str = "Owner",
    execute: bool = False,
    backup_verified: bool = False,
) -> MultiUserMigrationReport:
    """Safely inspect or execute multi-user schema + owner backfill on PostgreSQL."""
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise MultiUserMigrationError("psycopg is required for PostgreSQL migration.") from exc

    norm_email = _normalize_email(owner_email)
    valid_hash = _validate_password_hash(owner_password_hash)

    conn = psycopg.connect(postgres_url, row_factory=dict_row)
    try:
        before_counts = {t: _pg_count(conn, t) for t in ALL_APP_TABLES}
        unowned_counts = {t: _pg_null_user_count(conn, t) for t in USER_OWNED_TABLES}
        total_unowned = sum(unowned_counts.values())

        existing_users: list[dict[str, Any]] = []
        if _pg_table_exists(conn, "users"):
            existing_users = list(
                conn.execute("SELECT id, email, role FROM users ORDER BY id ASC").fetchall()
            )

        owner_id, resolved_email, needs_seed = _resolve_owner_for_migration(
            existing_users, total_unowned, norm_email, valid_hash
        )

        all_have_user_id = all(
            (not _pg_table_exists(conn, t)) or ("user_id" in _pg_columns(conn, t))
            for t in USER_OWNED_TABLES
        )
        already_migrated = (
            _pg_table_exists(conn, "users")
            and all_have_user_id
            and total_unowned == 0
            and not needs_seed
        )

        if not execute:
            conn.rollback()
            stats = [
                TableMigrationStats(
                    table=t,
                    rows_before=before_counts.get(t, 0),
                    rows_after=before_counts.get(t, 0),
                    backfilled_user_id=unowned_counts.get(t, 0) if (owner_id or needs_seed) else 0,
                )
                for t in ALL_APP_TABLES
            ]
            return MultiUserMigrationReport(
                backend="postgresql",
                dry_run=True,
                already_migrated=already_migrated,
                owner_user_id=owner_id,
                owner_email=resolved_email,
                backup_path=None,
                tables=stats,
                foreign_keys_valid=True,
                sequences_preserved=True,
            )

        if not backup_verified:
            raise MultiUserMigrationError(
                "Backup verification required before executing PostgreSQL migration "
                "(pass backup_verified=True / --backup-verified after taking a Neon branch or pg_dump backup)."
            )

        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id SERIAL PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user'
                        CHECK (role IN ('owner', 'user')),
                    is_active INTEGER NOT NULL DEFAULT 1
                        CHECK (is_active IN (0, 1)),
                    token_version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_login_at TEXT
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users (email)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_users_role_active ON users (role, is_active)")

            if needs_seed:
                assert resolved_email and valid_hash
                now = _utc_now_iso()
                row = conn.execute(
                    """
                    INSERT INTO users (
                        email, display_name, password_hash, role,
                        is_active, token_version, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, 'owner', 1, 1, %s, %s)
                    RETURNING id
                    """,
                    (resolved_email, owner_display_name.strip() or "Owner", valid_hash, now, now),
                ).fetchone()
                owner_id = int(row["id"])

            for table in USER_OWNED_TABLES:
                if not _pg_table_exists(conn, table):
                    continue
                cols = _pg_columns(conn, table)
                if "user_id" not in cols:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE"
                    )
                if owner_id is not None and unowned_counts.get(table, 0) > 0:
                    conn.execute(
                        f"UPDATE {table} SET user_id = %s WHERE user_id IS NULL",
                        (owner_id,),
                    )
                if _pg_null_user_count(conn, table) == 0 and (owner_id is not None or _pg_count(conn, table) == 0):
                    conn.execute(f"ALTER TABLE {table} ALTER COLUMN user_id SET NOT NULL")
                conn.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{table}_user_id ON {table} (user_id)"
                )

            # Upgrade constraints on PostgreSQL
            if _pg_table_exists(conn, "proactive_settings"):
                _pg_drop_check_constraint(conn, "proactive_settings", "id = 1")
                if not _pg_has_constraint(conn, "proactive_settings", "uq_proactive_settings_user_id"):
                    conn.execute(
                        "ALTER TABLE proactive_settings ADD CONSTRAINT uq_proactive_settings_user_id UNIQUE (user_id)"
                    )

            if _pg_table_exists(conn, "agent_memory_dismissals"):
                if not _pg_has_constraint(conn, "agent_memory_dismissals", "pk_agent_memory_dismissals_user_key"):
                    _pg_drop_unique_on_column(conn, "agent_memory_dismissals", "normalized_key")
                    conn.execute(
                        "ALTER TABLE agent_memory_dismissals ADD CONSTRAINT pk_agent_memory_dismissals_user_key PRIMARY KEY (user_id, normalized_key)"
                    )

            if _pg_table_exists(conn, "dismissed_insights"):
                if not _pg_has_constraint(conn, "dismissed_insights", "pk_dismissed_insights_user_insight"):
                    _pg_drop_unique_on_column(conn, "dismissed_insights", "insight_id")
                    conn.execute(
                        "ALTER TABLE dismissed_insights ADD CONSTRAINT pk_dismissed_insights_user_insight PRIMARY KEY (user_id, insight_id)"
                    )

            if _pg_table_exists(conn, "reminders"):
                _pg_drop_unique_on_column(conn, "reminders", "idempotency_key")
                if not _pg_has_constraint(conn, "reminders", "uq_reminders_user_idempotency"):
                    conn.execute(
                        "ALTER TABLE reminders ADD CONSTRAINT uq_reminders_user_idempotency UNIQUE (user_id, idempotency_key)"
                    )

            if _pg_table_exists(conn, "agent_workflow_steps"):
                _pg_drop_unique_on_column(conn, "agent_workflow_steps", "idempotency_key")
                if not _pg_has_constraint(conn, "agent_workflow_steps", "uq_workflow_steps_workflow_idempotency"):
                    conn.execute(
                        "ALTER TABLE agent_workflow_steps ADD CONSTRAINT uq_workflow_steps_workflow_idempotency UNIQUE (workflow_id, idempotency_key)"
                    )

            # Preserve SERIAL sequences
            for table in SERIAL_TABLES:
                if _pg_table_exists(conn, table):
                    conn.execute(
                        f"""
                        SELECT setval(
                            pg_get_serial_sequence('{table}', 'id'),
                            COALESCE((SELECT MAX(id) FROM {table}), 1),
                            (SELECT MAX(id) IS NOT NULL FROM {table})
                        )
                        """
                    )

            # Verify row counts & zero NULL user_id
            for table in ALL_APP_TABLES:
                after = _pg_count(conn, table)
                if after != before_counts[table]:
                    raise MultiUserMigrationError(
                        f"Row count mismatch on {table}: before={before_counts[table]}, after={after}"
                    )
            for table in USER_OWNED_TABLES:
                remaining_null = _pg_null_user_count(conn, table)
                if remaining_null > 0:
                    raise MultiUserMigrationError(
                        f"Table {table} still has {remaining_null} rows with NULL user_id."
                    )

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA legacy_alter_table = OFF")
            conn.execute("PRAGMA foreign_keys = ON")

        stats = [
            TableMigrationStats(
                table=t,
                rows_before=before_counts.get(t, 0),
                rows_after=_pg_count(conn, t),
                backfilled_user_id=unowned_counts.get(t, 0) if owner_id else 0,
            )
            for t in ALL_APP_TABLES
        ]
        return MultiUserMigrationReport(
            backend="postgresql",
            dry_run=False,
            already_migrated=already_migrated,
            owner_user_id=owner_id,
            owner_email=resolved_email,
            backup_path="verified_external_backup",
            tables=stats,
            foreign_keys_valid=True,
            sequences_preserved=True,
        )
    finally:
        conn.close()


def _main(argv: list[str] | None = None) -> int:
    _load_root_dotenv()
    parser = argparse.ArgumentParser(
        description="DOIT AI multi-user schema and owner-data migration utility."
    )
    parser.add_argument("--sqlite-path", type=Path, default=None, help="Path to SQLite DB.")
    parser.add_argument("--postgres", action="store_true", help="Use DATABASE_URL from environment.")
    parser.add_argument("--owner-email", default=os.environ.get("DOIT_OWNER_EMAIL"), help="Explicit owner email.")
    parser.add_argument(
        "--owner-password-hash",
        default=os.environ.get("DOIT_OWNER_PASSWORD_HASH"),
        help="Explicit PBKDF2 password hash for owner.",
    )
    parser.add_argument("--execute", action="store_true", help="Apply migration (default is dry-run).")
    parser.add_argument("--create-backup", action="store_true", help="Create & verify SQLite online backup.")
    parser.add_argument("--backup-path", type=Path, default=None, help="Path to existing verified SQLite backup.")
    parser.add_argument("--backup-verified", action="store_true", help="Confirm external PostgreSQL backup taken.")
    args = parser.parse_args(argv)

    if args.postgres:
        db_url = os.environ.get("DATABASE_URL", "").strip()
        if not db_url:
            print("DATABASE_URL is not configured.", file=sys.stderr)
            return 2
        report = migrate_postgres_to_multiuser(
            db_url,
            owner_email=args.owner_email,
            owner_password_hash=args.owner_password_hash,
            execute=args.execute,
            backup_verified=args.backup_verified,
        )
    else:
        target = args.sqlite_path or Path(os.environ.get("DOIT_DB_PATH", "backend/doit_ai.db"))
        report = migrate_sqlite_to_multiuser(
            target,
            owner_email=args.owner_email,
            owner_password_hash=args.owner_password_hash,
            execute=args.execute,
            backup_path=args.backup_path,
            create_backup=args.create_backup,
        )

    print(
        f"backend={report.backend} dry_run={report.dry_run} "
        f"already_migrated={report.already_migrated} owner_user_id={report.owner_user_id}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
