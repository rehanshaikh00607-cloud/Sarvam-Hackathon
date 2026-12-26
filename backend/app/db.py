from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterator

_DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "doit_ai.db"
DB_PATH = Path(os.environ.get("DOIT_DB_PATH", str(_DEFAULT_DB_PATH)))
_TABLES_WITHOUT_ID = frozenset(
    {
        "revoked_sessions",
        "dismissed_insights",
        "agent_memory_dismissals",
        "document_execution_receipts",
        "email_execution_receipts",
        "research_execution_receipts",
        "calendar_execution_receipts",
    }
)
_INSERT_TABLE_RE = re.compile(r"^\s*INSERT\s+INTO\s+([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)


def get_database_url() -> str:
    """Return DATABASE_URL from the environment without logging or caching secrets."""
    return os.environ.get("DATABASE_URL", "").strip()


def is_postgres_configured() -> bool:
    """Return True when DATABASE_URL points to a PostgreSQL database."""
    url = get_database_url().lower()
    return url.startswith("postgresql://") or url.startswith("postgres://")


def _translate_qmark_to_pyformat(sql: str) -> str:
    """Translate SQLite '?' placeholders outside string literals to psycopg '%s'."""
    out: list[str] = []
    in_quote = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_quote and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_quote = not in_quote
        elif ch == "%" :
            out.append("%%")
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class _PostgresCursorWrapper:
    def __init__(self, cursor: Any, lastrowid: int | None = None) -> None:
        self._cursor = cursor
        self.lastrowid = lastrowid

    def fetchone(self) -> Any:
        return self._cursor.fetchone()

    def fetchall(self) -> list[Any]:
        return self._cursor.fetchall()

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount

    def __iter__(self):
        return iter(self._cursor)


class _PostgresConnectionWrapper:
    def __init__(self, raw_conn: Any) -> None:
        self._conn = raw_conn

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> _PostgresCursorWrapper:
        translated = sql
        if "CREATE TABLE" in sql.upper():
            translated = translated.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
        translated = _translate_qmark_to_pyformat(translated)

        lastrowid: int | None = None
        match = _INSERT_TABLE_RE.match(translated)
        if match and "RETURNING" not in translated.upper():
            table_name = match.group(1).lower()
            if table_name not in _TABLES_WITHOUT_ID:
                translated = f"{translated.rstrip().rstrip(';')} RETURNING id"
                cur = self._conn.execute(translated, tuple(params))
                row = cur.fetchone()
                if row and "id" in row:
                    lastrowid = row["id"]
                return _PostgresCursorWrapper(cur, lastrowid=lastrowid)

        cur = self._conn.execute(translated, tuple(params))
        return _PostgresCursorWrapper(cur, lastrowid=lastrowid)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def init_db() -> None:
    """Create database tables if they do not already exist (SQLite or PostgreSQL)."""
    use_postgres = is_postgres_configured()
    if not use_postgres:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    ctx = get_connection() if use_postgres else sqlite3.connect(DB_PATH)
    with ctx as conn:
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
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_users_email
                ON users (email)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_users_role_active
                ON users (role, is_active)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT,
                deadline TEXT,
                priority TEXT NOT NULL DEFAULT 'normal'
                    CHECK (priority IN ('low', 'normal', 'high')),
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'completed')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tasks_user_id ON tasks (user_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                content TEXT,
                document_type TEXT NOT NULL DEFAULT 'note'
                    CHECK (document_type IN ('note', 'document')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_user_id ON documents (user_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS document_execution_receipts (
                execution_id TEXT PRIMARY KEY,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                instruction TEXT NOT NULL,
                generation_status TEXT NOT NULL
                    CHECK (generation_status IN ('succeeded', 'failed')),
                generated_title TEXT,
                document_type TEXT
                    CHECK (document_type IN ('note', 'document') OR document_type IS NULL),
                saved_document_id INTEGER,
                save_status TEXT NOT NULL
                    CHECK (save_status IN ('pending', 'saved', 'failed', 'not_attempted')),
                error_message TEXT,
                executed_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_document_receipts_user_id ON document_execution_receipts (user_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS email_drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                recipient TEXT NOT NULL,
                cc TEXT,
                subject TEXT NOT NULL,
                body TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_email_drafts_user_id ON email_drafts (user_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS email_execution_receipts (
                execution_id TEXT PRIMARY KEY,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                purpose TEXT NOT NULL,
                recipient_context TEXT,
                generation_status TEXT NOT NULL
                    CHECK (generation_status IN ('succeeded', 'failed')),
                generated_subject TEXT,
                save_status TEXT NOT NULL
                    CHECK (save_status IN ('pending', 'saved', 'failed', 'not_attempted')),
                saved_email_id INTEGER,
                error_message TEXT,
                executed_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_email_receipts_user_id ON email_execution_receipts (user_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS research_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                query TEXT NOT NULL,
                summary TEXT,
                findings_json TEXT NOT NULL,
                sources_json TEXT NOT NULL,
                conflicts TEXT,
                conclusion TEXT,
                status TEXT NOT NULL
                    CHECK (status IN ('completed', 'no_results', 'failed')),
                error_message TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_research_records_user_id ON research_records (user_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS research_execution_receipts (
                execution_id TEXT PRIMARY KEY,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                query TEXT NOT NULL,
                search_status TEXT NOT NULL
                    CHECK (search_status IN ('succeeded', 'empty', 'failed')),
                source_count INTEGER NOT NULL DEFAULT 0,
                synthesis_status TEXT NOT NULL
                    CHECK (synthesis_status IN ('succeeded', 'skipped', 'failed')),
                research_record_id INTEGER,
                error_message TEXT,
                executed_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_research_receipts_user_id ON research_execution_receipts (user_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS calendar_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT,
                start_datetime TEXT NOT NULL,
                end_datetime TEXT NOT NULL,
                all_day INTEGER NOT NULL DEFAULT 0
                    CHECK (all_day IN (0, 1)),
                location TEXT,
                status TEXT NOT NULL DEFAULT 'scheduled'
                    CHECK (status IN ('scheduled', 'cancelled')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_calendar_events_user_id ON calendar_events (user_id)"
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_calendar_events_range
                ON calendar_events (start_datetime, end_datetime)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_calendar_events_status
                ON calendar_events (status)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS calendar_execution_receipts (
                execution_id TEXT PRIMARY KEY,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                operation TEXT NOT NULL
                    CHECK (operation IN ('create', 'update', 'cancel', 'delete')),
                summary TEXT NOT NULL,
                execution_status TEXT NOT NULL
                    CHECK (execution_status IN ('succeeded', 'failed')),
                event_id INTEGER,
                error_message TEXT,
                executed_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_calendar_receipts_user_id ON calendar_execution_receipts (user_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_workflows (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                user_instruction TEXT NOT NULL,
                goal TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (
                        status IN (
                            'pending',
                            'running',
                            'awaiting_approval',
                            'completed',
                            'partially_completed',
                            'failed',
                            'cancelled'
                        )
                    ),
                clarification_question TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                final_report TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_workflows_user_id ON agent_workflows (user_id)"
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_agent_workflows_status
                ON agent_workflows (status)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_workflow_steps (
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
        # Upgrade existing agent_workflow_steps CHECK constraint if created before create_reminder (SQLite only).
        if not use_postgres:
            steps_ddl = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='agent_workflow_steps'"
            ).fetchone()
            if steps_ddl and steps_ddl[0] and "create_reminder" not in steps_ddl[0]:
                conn.execute("PRAGMA foreign_keys = OFF")
                conn.execute(
                    "ALTER TABLE agent_workflow_steps RENAME TO agent_workflow_steps_old"
                )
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
                        idempotency_key TEXT NOT NULL UNIQUE
                    )
                    """
                )
                conn.execute(
                    "INSERT INTO agent_workflow_steps SELECT * FROM agent_workflow_steps_old"
                )
                conn.execute("DROP TABLE agent_workflow_steps_old")
                conn.execute("PRAGMA foreign_keys = ON")

        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_agent_workflow_steps_workflow_step
                ON agent_workflow_steps (workflow_id, step_number)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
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
            "CREATE INDEX IF NOT EXISTS idx_reminders_user_id ON reminders (user_id)"
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_reminders_status_remind_at
                ON reminders (status, remind_at_utc)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                memory_type TEXT NOT NULL
                    CHECK (
                        memory_type IN (
                            'preference',
                            'fact',
                            'project',
                            'work_context',
                            'recurring_instruction',
                            'communication_preference'
                        )
                    ),
                content TEXT NOT NULL,
                normalized_key TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'en-IN',
                source TEXT NOT NULL DEFAULT 'user_explicit'
                    CHECK (source IN ('user_explicit', 'user_confirmed', 'manual')),
                confidence REAL NOT NULL DEFAULT 1.0
                    CHECK (confidence >= 0.0 AND confidence <= 1.0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_used_at TEXT,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'archived')),
                expires_at TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_memories_user_id ON agent_memories (user_id)"
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_agent_memories_status_type
                ON agent_memories (status, memory_type)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_agent_memories_user_type_key
                ON agent_memories (user_id, status, memory_type, normalized_key)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_agent_memories_key
                ON agent_memories (normalized_key)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_memory_dismissals (
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                normalized_key TEXT NOT NULL,
                dismissed_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_memory_dismissals_user_id ON agent_memory_dismissals (user_id)"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_memory_dismissals_user_key ON agent_memory_dismissals (COALESCE(user_id, 0), normalized_key)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS proactive_settings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER UNIQUE REFERENCES users(id) ON DELETE CASCADE,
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
            "CREATE INDEX IF NOT EXISTS idx_proactive_settings_user_id ON proactive_settings (user_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS dismissed_insights (
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                insight_id TEXT NOT NULL,
                dismissed_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_dismissed_insights_user_id ON dismissed_insights (user_id)"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_dismissed_insights_user_insight ON dismissed_insights (COALESCE(user_id, 0), insight_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_goals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'paused', 'completed', 'cancelled')),
                priority TEXT NOT NULL DEFAULT 'normal'
                    CHECK (priority IN ('low', 'normal', 'high')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                target_date TEXT,
                completion_summary TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_goals_user_id ON agent_goals (user_id)"
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_agent_goals_status
                ON agent_goals (status)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_goal_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                goal_id INTEGER NOT NULL
                    REFERENCES agent_goals(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'in_progress', 'completed', 'blocked')),
                suggested_tool TEXT,
                linked_task_id INTEGER
                    REFERENCES tasks(id) ON DELETE SET NULL,
                linked_workflow_id INTEGER
                    REFERENCES agent_workflows(id) ON DELETE SET NULL,
                position INTEGER NOT NULL CHECK (position >= 1),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_agent_goal_steps_goal_pos
                ON agent_goal_steps (goal_id, position)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS missions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT,
                objective TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'awaiting_approval', 'active', 'paused', 'completed', 'failed', 'cancelled')),
                priority TEXT NOT NULL DEFAULT 'normal'
                    CHECK (priority IN ('low', 'normal', 'high')),
                deadline TEXT,
                detected_language TEXT,
                clarification_question TEXT,
                linked_workflow_id INTEGER
                    REFERENCES agent_workflows(id) ON DELETE SET NULL,
                final_report TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_missions_user_id ON missions (user_id)"
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_missions_status
                ON missions (status, id DESC)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS mission_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mission_id INTEGER NOT NULL
                    REFERENCES missions(id) ON DELETE CASCADE,
                step_number INTEGER NOT NULL CHECK (step_number >= 1),
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                input_json TEXT NOT NULL,
                depends_on_json TEXT NOT NULL DEFAULT '[]',
                requires_approval INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'awaiting_approval', 'running', 'completed', 'failed', 'skipped')),
                output_json TEXT,
                error_message TEXT,
                linked_workflow_step_id INTEGER
                    REFERENCES agent_workflow_steps(id) ON DELETE SET NULL,
                linked_resource_type TEXT,
                linked_resource_id INTEGER,
                idempotency_key TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                UNIQUE(mission_id, step_number)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_mission_steps_mission_num
                ON mission_steps (mission_id, step_number)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS revoked_sessions (
                jti TEXT PRIMARY KEY,
                expires_at INTEGER NOT NULL
            )
            """
        )
        conn.commit()


@contextmanager
def get_connection() -> Iterator[Any]:
    """Yield a database connection configured with dict-like row access (PostgreSQL or SQLite)."""
    if is_postgres_configured():
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError(
                "psycopg is required when DATABASE_URL is configured."
            ) from exc

        raw_conn = psycopg.connect(get_database_url(), row_factory=dict_row)
        conn = _PostgresConnectionWrapper(raw_conn)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
