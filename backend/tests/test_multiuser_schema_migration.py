import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.app import db
from backend.app.services import auth_service
from backend.app.services.multiuser_migration_service import (
    ALL_APP_TABLES,
    MultiUserMigrationError,
    USER_OWNED_TABLES,
    migrate_postgres_to_multiuser,
    migrate_sqlite_to_multiuser,
)

OWNER_EMAIL = "Owner@Example.COM"
OWNER_HASH = auth_service.hash_password("CorrectHorseBatteryStaple!2026")


def _create_legacy_sqlite_db(db_path: Path) -> None:
    """Create a realistic pre-multiuser 21-table SQLite DB with synthetic data."""
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(
        """
        CREATE TABLE tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT,
            deadline TEXT,
            priority TEXT NOT NULL DEFAULT 'normal',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            content TEXT,
            document_type TEXT NOT NULL DEFAULT 'note',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE document_execution_receipts (
            execution_id TEXT PRIMARY KEY,
            instruction TEXT NOT NULL,
            generation_status TEXT NOT NULL,
            generated_title TEXT,
            document_type TEXT,
            saved_document_id INTEGER,
            save_status TEXT NOT NULL,
            error_message TEXT,
            executed_at TEXT NOT NULL
        );
        CREATE TABLE email_drafts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipient TEXT NOT NULL,
            cc TEXT,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE email_execution_receipts (
            execution_id TEXT PRIMARY KEY,
            purpose TEXT NOT NULL,
            recipient_context TEXT,
            generation_status TEXT NOT NULL,
            generated_subject TEXT,
            save_status TEXT NOT NULL,
            saved_email_id INTEGER,
            error_message TEXT,
            executed_at TEXT NOT NULL
        );
        CREATE TABLE research_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            query TEXT NOT NULL,
            summary TEXT,
            findings_json TEXT NOT NULL,
            sources_json TEXT NOT NULL,
            conflicts TEXT,
            conclusion TEXT,
            status TEXT NOT NULL,
            error_message TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE research_execution_receipts (
            execution_id TEXT PRIMARY KEY,
            query TEXT NOT NULL,
            search_status TEXT NOT NULL,
            source_count INTEGER NOT NULL DEFAULT 0,
            synthesis_status TEXT NOT NULL,
            research_record_id INTEGER,
            error_message TEXT,
            executed_at TEXT NOT NULL
        );
        CREATE TABLE calendar_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT,
            start_datetime TEXT NOT NULL,
            end_datetime TEXT NOT NULL,
            all_day INTEGER NOT NULL DEFAULT 0,
            location TEXT,
            status TEXT NOT NULL DEFAULT 'scheduled',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE calendar_execution_receipts (
            execution_id TEXT PRIMARY KEY,
            operation TEXT NOT NULL,
            summary TEXT NOT NULL,
            execution_status TEXT NOT NULL,
            event_id INTEGER,
            error_message TEXT,
            executed_at TEXT NOT NULL
        );
        CREATE TABLE agent_workflows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_instruction TEXT NOT NULL,
            goal TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            clarification_question TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT,
            final_report TEXT
        );
        CREATE TABLE agent_workflow_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workflow_id INTEGER NOT NULL REFERENCES agent_workflows(id) ON DELETE CASCADE,
            step_number INTEGER NOT NULL,
            tool_name TEXT NOT NULL,
            description TEXT NOT NULL,
            input_json TEXT NOT NULL,
            depends_on_json TEXT NOT NULL DEFAULT '[]',
            output_json TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            requires_approval INTEGER NOT NULL DEFAULT 1,
            approved_at TEXT,
            started_at TEXT,
            completed_at TEXT,
            error_message TEXT,
            retry_count INTEGER NOT NULL DEFAULT 0,
            idempotency_key TEXT NOT NULL UNIQUE
        );
        CREATE TABLE reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT,
            remind_at_utc TEXT NOT NULL,
            timezone TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT,
            source TEXT NOT NULL DEFAULT 'manual',
            idempotency_key TEXT UNIQUE
        );
        CREATE TABLE agent_memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            memory_type TEXT NOT NULL,
            content TEXT NOT NULL,
            normalized_key TEXT NOT NULL,
            language TEXT NOT NULL DEFAULT 'en-IN',
            source TEXT NOT NULL DEFAULT 'user_explicit',
            confidence REAL NOT NULL DEFAULT 1.0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_used_at TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            expires_at TEXT
        );
        CREATE TABLE agent_memory_dismissals (
            normalized_key TEXT PRIMARY KEY,
            dismissed_at TEXT NOT NULL
        );
        CREATE TABLE proactive_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            enabled INTEGER NOT NULL DEFAULT 1,
            preferred_briefing_time TEXT NOT NULL DEFAULT '09:00',
            preferred_language TEXT NOT NULL DEFAULT 'auto',
            suggestion_frequency TEXT NOT NULL DEFAULT 'balanced',
            updated_at TEXT NOT NULL
        );
        CREATE TABLE dismissed_insights (
            insight_id TEXT PRIMARY KEY,
            dismissed_at TEXT NOT NULL
        );
        CREATE TABLE agent_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            priority TEXT NOT NULL DEFAULT 'normal',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            target_date TEXT,
            completion_summary TEXT
        );
        CREATE TABLE agent_goal_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            goal_id INTEGER NOT NULL REFERENCES agent_goals(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            description TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            suggested_tool TEXT,
            linked_task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
            linked_workflow_id INTEGER REFERENCES agent_workflows(id) ON DELETE SET NULL,
            position INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT
        );
        CREATE TABLE missions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT,
            objective TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            priority TEXT NOT NULL DEFAULT 'normal',
            deadline TEXT,
            detected_language TEXT,
            clarification_question TEXT,
            linked_workflow_id INTEGER REFERENCES agent_workflows(id) ON DELETE SET NULL,
            final_report TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT
        );
        CREATE TABLE mission_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mission_id INTEGER NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
            step_number INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            input_json TEXT NOT NULL,
            depends_on_json TEXT NOT NULL DEFAULT '[]',
            requires_approval INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'pending',
            output_json TEXT,
            error_message TEXT,
            linked_workflow_step_id INTEGER REFERENCES agent_workflow_steps(id) ON DELETE SET NULL,
            linked_resource_type TEXT,
            linked_resource_id INTEGER,
            idempotency_key TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT,
            UNIQUE(mission_id, step_number)
        );
        CREATE TABLE revoked_sessions (
            jti TEXT PRIMARY KEY,
            expires_at INTEGER NOT NULL
        );
        """
    )

    ts = "2026-12-26T10:00:00+00:00"
    conn.execute(
        "INSERT INTO tasks (id, title, priority, status, created_at, updated_at) VALUES (3, 'Owner Task', 'high', 'pending', ?, ?)",
        (ts, ts),
    )
    conn.execute(
        "INSERT INTO documents (id, title, content, document_type, created_at, updated_at) VALUES (7, 'Spec', 'Body', 'document', ?, ?)",
        (ts, ts),
    )
    conn.execute(
        "INSERT INTO document_execution_receipts (execution_id, instruction, generation_status, saved_document_id, save_status, executed_at) VALUES ('doc-rcpt-1', 'Write spec', 'succeeded', 7, 'saved', ?)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO email_drafts (id, recipient, subject, body, status, created_at, updated_at) VALUES (5, 'a@b.com', 'Hi', 'Hello', 'draft', ?, ?)",
        (ts, ts),
    )
    conn.execute(
        "INSERT INTO email_execution_receipts (execution_id, purpose, generation_status, save_status, saved_email_id, executed_at) VALUES ('eml-rcpt-1', 'Update', 'succeeded', 'saved', 5, ?)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO research_records (id, query, findings_json, sources_json, status, created_at) VALUES (8, 'SQLite WAL', '[]', '[]', 'completed', ?)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO research_execution_receipts (execution_id, query, search_status, source_count, synthesis_status, research_record_id, executed_at) VALUES ('res-rcpt-1', 'SQLite WAL', 'succeeded', 0, 'succeeded', 8, ?)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO calendar_events (id, title, start_datetime, end_datetime, created_at, updated_at) VALUES (2, 'Standup', ?, ?, ?, ?)",
        (ts, ts, ts, ts),
    )
    conn.execute(
        "INSERT INTO calendar_execution_receipts (execution_id, operation, summary, execution_status, event_id, executed_at) VALUES ('cal-rcpt-1', 'create', 'Standup', 'succeeded', 2, ?)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO agent_workflows (id, user_instruction, goal, status, created_at, updated_at) VALUES (1, 'Do work', 'Goal', 'completed', ?, ?)",
        (ts, ts),
    )
    conn.execute(
        "INSERT INTO agent_workflow_steps (id, workflow_id, step_number, tool_name, description, input_json, idempotency_key) VALUES (11, 1, 1, 'create_task', 'Step 1', '{}', 'wf-step-key-1')",
    )
    conn.execute(
        "INSERT INTO reminders (id, title, remind_at_utc, timezone, status, created_at, updated_at, source, idempotency_key) VALUES (4, 'Call team', ?, 'Asia/Kolkata', 'pending', ?, ?, 'manual', 'rem-idem-1')",
        (ts, ts, ts),
    )
    conn.execute(
        "INSERT INTO agent_memories (id, memory_type, content, normalized_key, created_at, updated_at) VALUES (6, 'preference', 'Short answers', 'short answers', ?, ?)",
        (ts, ts),
    )
    conn.execute(
        "INSERT INTO agent_memory_dismissals (normalized_key, dismissed_at) VALUES ('prefer_morning', ?)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO proactive_settings (id, enabled, preferred_briefing_time, preferred_language, suggestion_frequency, updated_at) VALUES (1, 1, '08:30', 'en-IN', 'high', ?)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO dismissed_insights (insight_id, dismissed_at) VALUES ('overdue_reminders', ?)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO agent_goals (id, title, created_at, updated_at) VALUES (9, 'Launch', ?, ?)",
        (ts, ts),
    )
    conn.execute(
        "INSERT INTO agent_goal_steps (id, goal_id, title, linked_task_id, linked_workflow_id, position, created_at, updated_at) VALUES (12, 9, 'Milestone 1', 3, 1, 1, ?, ?)",
        (ts, ts),
    )
    conn.execute(
        "INSERT INTO missions (id, title, objective, linked_workflow_id, created_at, updated_at) VALUES (10, 'Hackathon', 'Win', 1, ?, ?)",
        (ts, ts),
    )
    conn.execute(
        "INSERT INTO mission_steps (id, mission_id, step_number, title, description, tool_name, input_json, linked_workflow_step_id, idempotency_key, created_at, updated_at) VALUES (13, 10, 1, 'Step 1', 'Desc', 'create_task', '{}', 11, 'm-step-1', ?, ?)",
        (ts, ts),
    )
    conn.execute(
        "INSERT INTO revoked_sessions (jti, expires_at) VALUES ('jti-1', 1999999999)"
    )
    conn.commit()
    conn.close()


class MultiUserSchemaAndMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.root = Path(self.tmp_dir.name)

    def test_fresh_sqlite_init_creates_users_and_ownership_indexes(self) -> None:
        fresh_db = self.root / "fresh.db"
        with patch.object(db, "DB_PATH", fresh_db), patch.dict(os.environ, {"DATABASE_URL": ""}):
            db.init_db()

        conn = sqlite3.connect(fresh_db)
        try:
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            self.assertIn("users", tables)
            for table in USER_OWNED_TABLES:
                cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
                self.assertIn("user_id", cols, f"Missing user_id on {table}")

            indexes = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
            }
            self.assertIn("idx_users_email", indexes)
            self.assertIn("idx_tasks_user_id", indexes)
            self.assertIn("idx_missions_user_id", indexes)
        finally:
            conn.close()

    def test_legacy_sqlite_dry_run_and_execute_migration_preserves_all_data(self) -> None:
        legacy_db = self.root / "legacy.db"
        _create_legacy_sqlite_db(legacy_db)

        # Dry-run must not create users table or alter schema
        dry = migrate_sqlite_to_multiuser(
            legacy_db,
            owner_email=OWNER_EMAIL,
            owner_password_hash=OWNER_HASH,
            execute=False,
        )
        self.assertTrue(dry.dry_run)
        self.assertFalse(dry.already_migrated)
        self.assertEqual(dry.owner_email, "owner@example.com")

        conn = sqlite3.connect(legacy_db)
        has_users = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        conn.close()
        self.assertIsNone(has_users)

        # Execute without backup must fail closed
        with self.assertRaises(MultiUserMigrationError):
            migrate_sqlite_to_multiuser(
                legacy_db,
                owner_email=OWNER_EMAIL,
                owner_password_hash=OWNER_HASH,
                execute=True,
                create_backup=False,
            )

        # Execute with verified backup creation
        report = migrate_sqlite_to_multiuser(
            legacy_db,
            owner_email=OWNER_EMAIL,
            owner_password_hash=OWNER_HASH,
            execute=True,
            create_backup=True,
            backup_dir=self.root / "backups",
        )
        self.assertFalse(report.dry_run)
        self.assertTrue(report.foreign_keys_valid)
        self.assertEqual(report.owner_user_id, 1)
        self.assertEqual(report.owner_email, "owner@example.com")
        self.assertTrue(Path(report.backup_path).is_file())
        for tstat in report.tables:
            self.assertEqual(tstat.rows_before, tstat.rows_after)

        # Verify preserved IDs, timestamps, receipt tables without id, and relationships
        conn = sqlite3.connect(legacy_db)
        conn.row_factory = sqlite3.Row
        try:
            self.assertEqual(conn.execute("SELECT id FROM tasks").fetchone()["id"], 3)
            self.assertEqual(conn.execute("SELECT user_id FROM tasks WHERE id = 3").fetchone()["user_id"], 1)
            self.assertEqual(
                conn.execute("SELECT user_id FROM document_execution_receipts WHERE execution_id='doc-rcpt-1'").fetchone()["user_id"],
                1,
            )
            self.assertEqual(
                conn.execute("SELECT linked_task_id, linked_workflow_id FROM agent_goal_steps WHERE id=12").fetchone()["linked_task_id"],
                3,
            )
            self.assertEqual(
                conn.execute("SELECT linked_workflow_step_id FROM mission_steps WHERE id=13").fetchone()["linked_workflow_step_id"],
                11,
            )

            # Verify multi-user isolation constraints work: insert User 2 and reuse keys/settings
            ts = "2026-12-26T12:00:00+00:00"
            conn.execute(
                "INSERT INTO users (id, email, display_name, password_hash, role, created_at, updated_at) VALUES (2, 'user2@example.com', 'User 2', ?, 'user', ?, ?)",
                (OWNER_HASH, ts, ts),
            )
            # proactive_settings allows user 2 row (no id = 1 singleton constraint)
            conn.execute(
                "INSERT INTO proactive_settings (user_id, enabled, preferred_briefing_time, preferred_language, suggestion_frequency, updated_at) VALUES (2, 0, '10:00', 'hi-IN', 'low', ?)",
                (ts,),
            )
            # composite PKs allow user 2 to dismiss same insight and memory key
            conn.execute(
                "INSERT INTO agent_memory_dismissals (user_id, normalized_key, dismissed_at) VALUES (2, 'prefer_morning', ?)",
                (ts,),
            )
            conn.execute(
                "INSERT INTO dismissed_insights (user_id, insight_id, dismissed_at) VALUES (2, 'overdue_reminders', ?)",
                (ts,),
            )
            # per-user uniqueness allows user 2 to reuse same reminder idempotency_key
            conn.execute(
                "INSERT INTO reminders (user_id, title, remind_at_utc, timezone, created_at, updated_at, idempotency_key) VALUES (2, 'U2 Rem', ?, 'UTC', ?, ?, 'rem-idem-1')",
                (ts, ts, ts),
            )
            # duplicate reminder idempotency_key for SAME user fails
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO reminders (user_id, title, remind_at_utc, timezone, created_at, updated_at, idempotency_key) VALUES (2, 'Dup', ?, 'UTC', ?, ?, 'rem-idem-1')",
                    (ts, ts, ts),
                )
            # workflow step idempotency_key can be reused on workflow 2, but not workflow 1
            conn.execute(
                "INSERT INTO agent_workflows (id, user_id, user_instruction, goal, created_at, updated_at) VALUES (2, 2, 'U2', 'G', ?, ?)",
                (ts, ts),
            )
            conn.execute(
                "INSERT INTO agent_workflow_steps (workflow_id, step_number, tool_name, description, input_json, idempotency_key) VALUES (2, 1, 'create_task', 'S', '{}', 'wf-step-key-1')",
            )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO agent_workflow_steps (workflow_id, step_number, tool_name, description, input_json, idempotency_key) VALUES (1, 2, 'create_task', 'Dup', '{}', 'wf-step-key-1')",
                )
            conn.commit()
        finally:
            conn.close()

        # Idempotent re-run succeeds without duplicating owner or altering counts
        rerun = migrate_sqlite_to_multiuser(
            legacy_db,
            owner_email="owner@example.com",
            owner_password_hash=OWNER_HASH,
            execute=True,
            create_backup=True,
            backup_dir=self.root / "backups",
        )
        self.assertTrue(rerun.already_migrated)

    def test_ambiguous_ownership_and_missing_owner_config_rejected(self) -> None:
        legacy_db = self.root / "no_owner.db"
        _create_legacy_sqlite_db(legacy_db)

        # Missing owner credentials when unowned records exist -> fail closed
        with self.assertRaises(MultiUserMigrationError):
            migrate_sqlite_to_multiuser(legacy_db, execute=False)

        # Multiple users alongside NULL user_id -> ambiguous ownership rejected
        mig_db = self.root / "ambiguous.db"
        _create_legacy_sqlite_db(mig_db)
        migrate_sqlite_to_multiuser(
            mig_db,
            owner_email=OWNER_EMAIL,
            owner_password_hash=OWNER_HASH,
            execute=True,
            create_backup=True,
            backup_dir=self.root / "backups",
        )
        conn = sqlite3.connect(mig_db)
        ts = "2026-12-26T12:00:00+00:00"
        conn.execute(
            "INSERT INTO users (id, email, display_name, password_hash, role, created_at, updated_at) VALUES (2, 'second@example.com', 'Second', ?, 'user', ?, ?)",
            (OWNER_HASH, ts, ts),
        )
        conn.execute(
            "INSERT INTO tasks (title, created_at, updated_at) VALUES ('Orphan', ?, ?)",
            (ts, ts),
        )
        conn.commit()
        conn.close()

        with self.assertRaises(MultiUserMigrationError):
            migrate_sqlite_to_multiuser(mig_db, execute=True, create_backup=True, backup_dir=self.root / "backups")

    def test_sqlite_migration_rollback_on_failure(self) -> None:
        legacy_db = self.root / "rollback.db"
        _create_legacy_sqlite_db(legacy_db)

        with patch(
            "backend.app.services.multiuser_migration_service._sqlite_rebuild_strict_tables",
            side_effect=RuntimeError("Simulated failure"),
        ):
            with self.assertRaises(RuntimeError):
                migrate_sqlite_to_multiuser(
                    legacy_db,
                    owner_email=OWNER_EMAIL,
                    owner_password_hash=OWNER_HASH,
                    execute=True,
                    create_backup=True,
                    backup_dir=self.root / "backups",
                )

        conn = sqlite3.connect(legacy_db)
        try:
            has_users = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'"
            ).fetchone()
            self.assertIsNone(has_users)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 1)
        finally:
            conn.close()


class PostgresMultiUserMigrationTests(unittest.TestCase):
    """Live PostgreSQL migration tests (skipped when DATABASE_URL is not Postgres)."""

    def setUp(self) -> None:
        self.db_url = os.environ.get("DATABASE_URL", "").strip()
        if not self.db_url.lower().startswith(("postgresql://", "postgres://")):
            self.skipTest("PostgreSQL DATABASE_URL not configured.")

    def test_postgres_multiuser_migration_sequences_and_constraints(self) -> None:
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(self.db_url, row_factory=dict_row)
        try:
            for tbl in ("users",) + ALL_APP_TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {tbl} CASCADE")
            conn.commit()
        finally:
            conn.close()

        # Initialize fresh multi-user schema via db.init_db() and seed sample records
        db.init_db()
        conn = psycopg.connect(self.db_url, row_factory=dict_row)
        try:
            ts = "2026-12-26T10:00:00+00:00"
            conn.execute(
                "INSERT INTO tasks (id, title, created_at, updated_at) VALUES (5, 'PG Task', %s, %s)",
                (ts, ts),
            )
            conn.execute(
                "INSERT INTO proactive_settings (id, enabled, updated_at) VALUES (1, 1, %s)",
                (ts,),
            )
            conn.execute(
                "INSERT INTO reminders (id, title, remind_at_utc, timezone, created_at, updated_at, idempotency_key) VALUES (4, 'PG Rem', %s, 'UTC', %s, %s, 'pg-rem-1')",
                (ts, ts, ts),
            )
            conn.commit()
        finally:
            conn.close()

        report = migrate_postgres_to_multiuser(
            self.db_url,
            owner_email=OWNER_EMAIL,
            owner_password_hash=OWNER_HASH,
            execute=True,
            backup_verified=True,
        )
        self.assertEqual(report.owner_user_id, 1)
        self.assertTrue(report.sequences_preserved)

        # Verify sequence continuation, composite PKs, and per-user uniqueness in Postgres
        conn = psycopg.connect(self.db_url, row_factory=dict_row)
        try:
            row = conn.execute(
                "INSERT INTO tasks (user_id, title, created_at, updated_at) VALUES (1, 'Next Task', %s, %s) RETURNING id",
                ("2026-12-26T11:00:00+00:00", "2026-12-26T11:00:00+00:00"),
            ).fetchone()
            self.assertGreater(row["id"], 5)

            u2 = conn.execute(
                "INSERT INTO users (email, display_name, password_hash, role, created_at, updated_at) VALUES ('u2@example.com', 'U2', %s, 'user', %s, %s) RETURNING id",
                (OWNER_HASH, "2026-12-26T11:00:00+00:00", "2026-12-26T11:00:00+00:00"),
            ).fetchone()["id"]
            conn.execute(
                "INSERT INTO reminders (user_id, title, remind_at_utc, timezone, created_at, updated_at, idempotency_key) VALUES (%s, 'U2 Rem', %s, 'UTC', %s, %s, 'pg-rem-1')",
                (u2, "2026-12-26T11:00:00+00:00", "2026-12-26T11:00:00+00:00", "2026-12-26T11:00:00+00:00"),
            )
            conn.commit()
        finally:
            conn.close()

        # Idempotent re-run
        rerun = migrate_postgres_to_multiuser(
            self.db_url,
            owner_email="owner@example.com",
            owner_password_hash=OWNER_HASH,
            execute=True,
            backup_verified=True,
        )
        self.assertTrue(rerun.already_migrated)


if __name__ == "__main__":
    unittest.main()
