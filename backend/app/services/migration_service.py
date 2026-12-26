import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any

from backend.app import db
from backend.app.services.sarvam_service import _load_root_dotenv

# Strict topological order: parent tables before dependent child tables.
MIGRATION_TABLE_ORDER: tuple[str, ...] = (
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
    "revoked_sessions",
    "agent_workflow_steps",
    "agent_goal_steps",
    "missions",
    "mission_steps",
)

TABLE_PRIMARY_KEYS: dict[str, str] = {
    "tasks": "id",
    "documents": "id",
    "document_execution_receipts": "execution_id",
    "email_drafts": "id",
    "email_execution_receipts": "execution_id",
    "research_records": "id",
    "research_execution_receipts": "execution_id",
    "calendar_events": "id",
    "calendar_execution_receipts": "execution_id",
    "agent_workflows": "id",
    "reminders": "id",
    "agent_memories": "id",
    "agent_memory_dismissals": "normalized_key",
    "proactive_settings": "id",
    "dismissed_insights": "insight_id",
    "agent_goals": "id",
    "revoked_sessions": "jti",
    "agent_workflow_steps": "id",
    "agent_goal_steps": "id",
    "missions": "id",
    "mission_steps": "id",
}

SERIAL_ID_TABLES: frozenset[str] = frozenset(
    t for t, pk in TABLE_PRIMARY_KEYS.items() if pk == "id"
)

FOREIGN_KEY_CHECKS: tuple[tuple[str, str, str, str], ...] = (
    ("agent_workflow_steps", "workflow_id", "agent_workflows", "id"),
    ("agent_goal_steps", "goal_id", "agent_goals", "id"),
    ("agent_goal_steps", "linked_task_id", "tasks", "id"),
    ("agent_goal_steps", "linked_workflow_id", "agent_workflows", "id"),
    ("missions", "linked_workflow_id", "agent_workflows", "id"),
    ("mission_steps", "mission_id", "missions", "id"),
    ("mission_steps", "linked_workflow_step_id", "agent_workflow_steps", "id"),
)


class MigrationSafetyError(RuntimeError):
    """Raised when a pre-flight or integrity safeguard blocks migration."""


@dataclass
class TableMigrationSummary:
    table: str
    source_count: int
    destination_before: int
    destination_after: int
    inserted_count: int


@dataclass
class MigrationReport:
    dry_run: bool
    resume: bool
    tables: list[TableMigrationSummary]
    foreign_keys_valid: bool
    data_verified: bool


def _open_sqlite_readonly(sqlite_path: Path) -> sqlite3.Connection:
    resolved = sqlite_path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {resolved}")
    conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _get_sqlite_columns(sqlite_conn: sqlite3.Connection, table: str) -> list[str]:
    rows = sqlite_conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [row["name"] for row in rows]


def _get_count(conn: Any, table: str) -> int:
    row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
    if isinstance(row, dict):
        return int(row["cnt"])
    return int(row[0])


def _normalize_row_for_compare(row: Any, cols: list[str]) -> tuple[Any, ...]:
    return tuple(row[c] for c in cols)


def _verify_foreign_keys_in_pg(pg_conn: Any) -> bool:
    for child, fk_col, parent, pk_col in FOREIGN_KEY_CHECKS:
        row = pg_conn.execute(
            f"""
            SELECT COUNT(*) AS cnt
            FROM {child} c
            WHERE c.{fk_col} IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM {parent} p WHERE p.{pk_col} = c.{fk_col}
              )
            """
        ).fetchone()
        cnt = int(row["cnt"]) if isinstance(row, dict) else int(row[0])
        if cnt > 0:
            raise MigrationSafetyError(
                f"Foreign-key integrity check failed: {child}.{fk_col} has {cnt} orphaned reference(s) to {parent}.{pk_col}."
            )
    return True


def migrate_sqlite_to_postgres(
    sqlite_path: Path,
    pg_conn: Any,
    *,
    dry_run: bool = True,
    resume: bool = False,
    ensure_schema: bool = True,
    before_commit_hook: Any = None,
) -> MigrationReport:
    """Safely migrate DOIT AI data from a read-only SQLite DB into PostgreSQL."""
    if ensure_schema and not dry_run:
        db.init_db()

    sqlite_conn = _open_sqlite_readonly(sqlite_path)
    try:
        fk_violations = sqlite_conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            raise MigrationSafetyError(
                f"Source SQLite database has {len(fk_violations)} foreign-key violation(s)."
            )

        existing_sqlite_tables = {
            r["name"]
            for r in sqlite_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }

        summaries: list[TableMigrationSummary] = []
        non_empty_dest: list[str] = []

        for table in MIGRATION_TABLE_ORDER:
            src_cnt = (
                _get_count(sqlite_conn, table)
                if table in existing_sqlite_tables
                else 0
            )
            try:
                dest_cnt = _get_count(pg_conn, table)
            except Exception:
                pg_conn.rollback()
                dest_cnt = 0
            if dest_cnt > 0:
                non_empty_dest.append(f"{table} ({dest_cnt} rows)")
            summaries.append(
                TableMigrationSummary(
                    table=table,
                    source_count=src_cnt,
                    destination_before=dest_cnt,
                    destination_after=dest_cnt,
                    inserted_count=0,
                )
            )

        if non_empty_dest and not resume and not dry_run:
            raise MigrationSafetyError(
                "Destination PostgreSQL database is not empty ("
                + ", ".join(non_empty_dest)
                + "). Refusing migration to prevent overwriting or duplicating data. "
                "Use an empty database or pass --resume for idempotent ON CONFLICT DO NOTHING."
            )

        if dry_run:
            return MigrationReport(
                dry_run=True,
                resume=resume,
                tables=summaries,
                foreign_keys_valid=True,
                data_verified=False,
            )

        try:
            for summary in summaries:
                table = summary.table
                if table not in existing_sqlite_tables or summary.source_count == 0:
                    summary.destination_after = _get_count(pg_conn, table)
                    continue

                cols = _get_sqlite_columns(sqlite_conn, table)
                pk = TABLE_PRIMARY_KEYS[table]
                src_rows = sqlite_conn.execute(
                    f"SELECT {', '.join(cols)} FROM {table} ORDER BY {pk}"
                ).fetchall()

                placeholders = ", ".join(["?"] * len(cols))
                col_list = ", ".join(cols)
                if resume:
                    insert_sql = (
                        f"INSERT INTO {table} ({col_list}) VALUES ({placeholders}) "
                        f"ON CONFLICT ({pk}) DO NOTHING"
                    )
                else:
                    insert_sql = f"INSERT INTO {table} ({col_list}) VALUES ({placeholders})"

                before_cnt = _get_count(pg_conn, table)
                for row in src_rows:
                    values = tuple(row[c] for c in cols)
                    pg_conn.execute(insert_sql, values)
                after_cnt = _get_count(pg_conn, table)

                summary.destination_after = after_cnt
                summary.inserted_count = max(0, after_cnt - before_cnt)

                if table in SERIAL_ID_TABLES:
                    pg_conn.execute(
                        f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM {table}), 1), "
                        f"(SELECT MAX(id) IS NOT NULL FROM {table}))"
                    )

            # Verify counts and row-by-row equality before committing.
            for summary in summaries:
                table = summary.table
                if table not in existing_sqlite_tables:
                    continue
                if not resume and summary.destination_after != summary.source_count:
                    raise MigrationSafetyError(
                        f"Count mismatch on {table}: SQLite={summary.source_count}, PostgreSQL={summary.destination_after}."
                    )
                if resume and summary.destination_after < summary.source_count:
                    raise MigrationSafetyError(
                        f"Count check failed on {table}: PostgreSQL={summary.destination_after} < SQLite={summary.source_count}."
                    )

                cols = _get_sqlite_columns(sqlite_conn, table)
                pk = TABLE_PRIMARY_KEYS[table]
                src_rows = sqlite_conn.execute(
                    f"SELECT {', '.join(cols)} FROM {table} ORDER BY {pk}"
                ).fetchall()
                dest_rows = pg_conn.execute(
                    f"SELECT {', '.join(cols)} FROM {table} ORDER BY {pk}"
                ).fetchall()

                dest_by_pk = {r[pk]: _normalize_row_for_compare(r, cols) for r in dest_rows}
                for src_row in src_rows:
                    pk_val = src_row[pk]
                    if pk_val not in dest_by_pk:
                        raise MigrationSafetyError(
                            f"Missing migrated record in {table} for {pk}={pk_val!r}."
                        )
                    if not resume and dest_by_pk[pk_val] != _normalize_row_for_compare(src_row, cols):
                        raise MigrationSafetyError(
                            f"Data mismatch in {table} for {pk}={pk_val!r}."
                        )

            fk_ok = _verify_foreign_keys_in_pg(pg_conn)
            if before_commit_hook is not None:
                before_commit_hook()
            pg_conn.commit()
        except Exception:
            pg_conn.rollback()
            raise

        return MigrationReport(
            dry_run=False,
            resume=resume,
            tables=summaries,
            foreign_keys_valid=fk_ok,
            data_verified=True,
        )
    finally:
        sqlite_conn.close()


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Safely migrate DOIT AI SQLite data to PostgreSQL (DATABASE_URL)."
    )
    parser.add_argument(
        "--sqlite-path",
        default=str(db.DB_PATH),
        help="Path to source SQLite database (opened read-only).",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Perform actual migration (default is dry-run).",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Allow non-empty destination using idempotent ON CONFLICT DO NOTHING.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip interactive confirmation prompt when --execute is set.",
    )
    args = parser.parse_args(argv)
    _load_root_dotenv()

    if not db.is_postgres_configured():
        print(
            "Error: DATABASE_URL is not configured with a PostgreSQL connection string.",
            file=sys.stderr,
        )
        return 1

    dry_run = not args.execute
    if not dry_run and not args.yes:
        print(
            "WARNING: Take a PostgreSQL backup before migrating (e.g. pg_dump).\n"
            f"Source SQLite (read-only): {args.sqlite_path}\n"
            "Target: DATABASE_URL (from environment)"
        )
        confirm = input("Type MIGRATE to proceed: ").strip()
        if confirm != "MIGRATE":
            print("Migration cancelled.")
            return 1

    with db.get_connection() as pg_conn:
        report = migrate_sqlite_to_postgres(
            Path(args.sqlite_path),
            pg_conn,
            dry_run=dry_run,
            resume=args.resume,
            ensure_schema=not dry_run,
        )

    mode = "DRY-RUN" if report.dry_run else ("RESUME" if report.resume else "MIGRATED")
    print(f"\nDOIT AI SQLite -> PostgreSQL ({mode})")
    print(f"{'Table':<32} {'SQLite':>8} {'PG Before':>10} {'PG After':>10} {'Inserted':>10}")
    print("-" * 74)
    for t in report.tables:
        print(
            f"{t.table:<32} {t.source_count:>8} {t.destination_before:>10} "
            f"{t.destination_after:>10} {t.inserted_count:>10}"
        )
    print(
        f"\nForeign keys valid: {report.foreign_keys_valid} | Data verified: {report.data_verified}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
