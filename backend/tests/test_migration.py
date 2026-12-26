from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.app import db
from backend.app.services import auth_service, migration_service


class _FakePgConnection:
    """In-memory SQLite-backed connection mimicking PostgreSQL for local unit tests."""

    def __init__(self) -> None:
        self._conn = sqlite3.connect(":memory:")
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")

    def create_schema_from(self, source_path: Path) -> None:
        src = sqlite3.connect(source_path)
        for row in src.execute(
            "SELECT sql FROM sqlite_master WHERE type IN ('table', 'index') AND name != 'sqlite_sequence' AND sql IS NOT NULL"
        ).fetchall():
            self._conn.execute(row[0])
        src.close()
        self._conn.commit()

    def execute(self, sql: str, params=()):
        if sql.strip().upper().startswith("SELECT SETVAL("):
            return self._conn.execute("SELECT 1")
        return self._conn.execute(sql, tuple(params))

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def _seed_sample_sqlite(db_path: Path) -> None:
    orig_db_path = db.DB_PATH
    try:
        db.DB_PATH = db_path
        with patch.dict(os.environ, {"DATABASE_URL": ""}, clear=False):
            db.init_db()
        with sqlite3.connect(db_path) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            now = "2026-12-26T09:30:00+05:30"
            conn.execute(
                "INSERT INTO tasks (id, title, description, deadline, priority, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (10, "मराठी टास्क 🚀", "Unicode & JSON check", "2026-12-27T10:00:00+05:30", "high", "pending", now, now),
            )
            conn.execute(
                "INSERT INTO documents (id, title, content, document_type, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (5, "Note हिंदी", "Line1\nLine2", "note", now, now),
            )
            conn.execute(
                "INSERT INTO agent_workflows (id, user_instruction, goal, status, clarification_question, created_at, updated_at, completed_at, final_report) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (3, "Plan launch", "Launch", "completed", None, now, now, now, "Done"),
            )
            conn.execute(
                "INSERT INTO agent_workflow_steps (id, workflow_id, step_number, tool_name, description, input_json, depends_on_json, output_json, status, requires_approval, approved_at, started_at, completed_at, error_message, retry_count, idempotency_key) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (7, 3, 1, "create_task", "Create task", json.dumps({"title": "T"}), "[]", json.dumps({"task_id": 10}), "completed", 1, now, now, now, None, 0, "wf-3-step-1"),
            )
            conn.execute(
                "INSERT INTO agent_goals (id, title, description, status, priority, target_date, completion_summary, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (2, "Ship DOIT", "Goal desc", "active", "high", None, None, now, now),
            )
            conn.execute(
                "INSERT INTO agent_goal_steps (id, goal_id, title, description, status, linked_task_id, linked_workflow_id, position, created_at, updated_at, completed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (4, 2, "Step 1", "Desc", "in_progress", 10, 3, 1, now, now, None),
            )
            conn.execute(
                "INSERT INTO missions (id, objective, title, description, status, priority, deadline, detected_language, clarification_question, linked_workflow_id, final_report, created_at, updated_at, completed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (8, "Mission obj", "Mission title", None, "active", "normal", None, "en", None, 3, None, now, now, None),
            )
            conn.execute(
                "INSERT INTO mission_steps (id, mission_id, step_number, title, description, tool_name, input_json, depends_on_json, requires_approval, status, output_json, error_message, linked_workflow_step_id, linked_resource_type, linked_resource_id, idempotency_key, created_at, updated_at, completed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (12, 8, 1, "MS 1", "Desc", "create_task", "{}", "[]", 1, "completed", "{}", None, 7, "task", 10, "ms-8-1", now, now, now),
            )
            conn.execute(
                "INSERT INTO reminders (id, title, description, remind_at_utc, timezone, status, source, idempotency_key, created_at, updated_at, completed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (1, "Call Rahul", None, "2026-12-27T03:30:00Z", "Asia/Kolkata", "pending", "manual", "rem-1", now, now, None),
            )
            conn.execute(
                "INSERT INTO agent_memories (id, memory_type, content, normalized_key, language, source, confidence, status, expires_at, created_at, updated_at, last_used_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (1, "preference", "Short answers", "pref:short", "en", "user_explicit", 1.0, "active", None, now, now, None),
            )
            conn.execute(
                "INSERT INTO agent_memory_dismissals (normalized_key, dismissed_at) VALUES (?, ?)",
                ("pref:declined", now),
            )
            conn.execute(
                "INSERT INTO proactive_settings (id, enabled, preferred_briefing_time, preferred_language, suggestion_frequency, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (1, 1, "08:30", "en", "balanced", now),
            )
            conn.execute(
                "INSERT INTO dismissed_insights (insight_id, dismissed_at) VALUES (?, ?)",
                ("ins-1", now),
            )
            conn.execute(
                "INSERT INTO revoked_sessions (jti, expires_at) VALUES (?, ?)",
                ("revoked-jti-1", 1893456000),
            )
            conn.commit()
    finally:
        db.DB_PATH = orig_db_path


class MigrationUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.src_db = Path(self._tmp.name) / "source.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_empty_sqlite_migration(self) -> None:
        orig = db.DB_PATH
        try:
            db.DB_PATH = self.src_db
            with patch.dict(os.environ, {"DATABASE_URL": ""}, clear=False):
                db.init_db()
        finally:
            db.DB_PATH = orig

        pg = _FakePgConnection()
        pg.create_schema_from(self.src_db)
        report = migration_service.migrate_sqlite_to_postgres(
            self.src_db, pg, dry_run=False, ensure_schema=False
        )
        self.assertTrue(report.data_verified)
        self.assertTrue(report.foreign_keys_valid)
        self.assertEqual(sum(t.inserted_count for t in report.tables), 0)
        pg.close()

    def test_full_dependency_migration_dry_run_non_empty_resume_and_rollback(self) -> None:
        _seed_sample_sqlite(self.src_db)
        pg = _FakePgConnection()
        pg.create_schema_from(self.src_db)

        # 1. Dry-run writes nothing
        dry = migration_service.migrate_sqlite_to_postgres(
            self.src_db, pg, dry_run=True, ensure_schema=False
        )
        self.assertTrue(dry.dry_run)
        self.assertEqual(pg.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 0)

        # 2. Interrupted migration rolls back cleanly
        def boom():
            raise RuntimeError("Simulated crash before commit")

        with self.assertRaises(RuntimeError):
            migration_service.migrate_sqlite_to_postgres(
                self.src_db, pg, dry_run=False, ensure_schema=False, before_commit_hook=boom
            )
        self.assertEqual(pg.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 0)
        self.assertEqual(pg.execute("SELECT COUNT(*) FROM missions").fetchone()[0], 0)

        # 3. Real migration preserves IDs, Unicode, JSON, FKs, and revoked sessions
        report = migration_service.migrate_sqlite_to_postgres(
            self.src_db, pg, dry_run=False, ensure_schema=False
        )
        self.assertTrue(report.data_verified)
        self.assertTrue(report.foreign_keys_valid)
        task_row = pg.execute("SELECT * FROM tasks WHERE id = 10").fetchone()
        self.assertEqual(task_row["title"], "मराठी टास्क 🚀")
        ms_row = pg.execute("SELECT * FROM mission_steps WHERE id = 12").fetchone()
        self.assertEqual(ms_row["linked_workflow_step_id"], 7)
        self.assertEqual(ms_row["linked_resource_id"], 10)
        self.assertEqual(
            pg.execute("SELECT COUNT(*) FROM revoked_sessions WHERE jti = 'revoked-jti-1'").fetchone()[0],
            1,
        )

        # 4. Non-empty destination is refused by default
        with self.assertRaises(migration_service.MigrationSafetyError):
            migration_service.migrate_sqlite_to_postgres(
                self.src_db, pg, dry_run=False, resume=False, ensure_schema=False
            )

        # 5. Repeat migration with resume=True creates zero duplicates
        repeat = migration_service.migrate_sqlite_to_postgres(
            self.src_db, pg, dry_run=False, resume=True, ensure_schema=False
        )
        self.assertTrue(repeat.data_verified)
        self.assertEqual(sum(t.inserted_count for t in repeat.tables), 0)
        self.assertEqual(pg.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 1)
        pg.close()

    def test_cli_requires_explicit_confirmation_and_never_prints_database_url(self) -> None:
        _seed_sample_sqlite(self.src_db)
        fake_url = "postgresql://secret_user:secret_pw_999@db.example.com/neondb?sslmode=require"
        with patch.dict(os.environ, {"DATABASE_URL": fake_url}, clear=False):
            with patch("builtins.input", return_value="NO"):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = migration_service._cli(["--sqlite-path", str(self.src_db), "--execute"])
                self.assertEqual(rc, 1)
                self.assertNotIn("secret_pw_999", buf.getvalue())


@unittest.skipUnless(db.is_postgres_configured(), "DATABASE_URL not configured for live PostgreSQL migration test")
class PostgresLiveMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.src_db = Path(self._tmp.name) / "source_live.db"
        _seed_sample_sqlite(self.src_db)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_live_postgres_migration_sequences_rollback_and_resume(self) -> None:
        db.init_db()
        with db.get_connection() as pg_conn:
            for t in reversed(migration_service.MIGRATION_TABLE_ORDER):
                pg_conn.execute(f"DELETE FROM {t}")

        # Interrupted migration leaves PostgreSQL empty
        with db.get_connection() as pg_conn:
            with self.assertRaises(RuntimeError):
                migration_service.migrate_sqlite_to_postgres(
                    self.src_db,
                    pg_conn,
                    dry_run=False,
                    before_commit_hook=lambda: (_ for _ in ()).throw(RuntimeError("abort")),
                )
        with db.get_connection() as pg_conn:
            self.assertEqual(migration_service._get_count(pg_conn, "tasks"), 0)

        # Full migration
        with db.get_connection() as pg_conn:
            report = migration_service.migrate_sqlite_to_postgres(
                self.src_db, pg_conn, dry_run=False
            )
            self.assertTrue(report.data_verified)
            self.assertTrue(report.foreign_keys_valid)

        # Sequence continuation: next inserted task gets id > 10
        with db.get_connection() as pg_conn:
            cur = pg_conn.execute(
                "INSERT INTO tasks (title, priority, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                ("Post-migration task", "normal", "pending", "2026-12-26T10:00:00Z", "2026-12-26T10:00:00Z"),
            )
            self.assertGreater(cur.lastrowid, 10)
            pg_conn.execute("DELETE FROM tasks WHERE id = ?", (cur.lastrowid,))

        # Non-empty refusal & resume idempotency
        with db.get_connection() as pg_conn:
            with self.assertRaises(migration_service.MigrationSafetyError):
                migration_service.migrate_sqlite_to_postgres(self.src_db, pg_conn, dry_run=False)
            resumed = migration_service.migrate_sqlite_to_postgres(
                self.src_db, pg_conn, dry_run=False, resume=True
            )
            self.assertEqual(sum(t.inserted_count for t in resumed.tables), 0)


if __name__ == "__main__":
    unittest.main()
