from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from typing import Iterator

_DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "doit_ai.db"
DB_PATH = Path(os.environ.get("DOIT_DB_PATH", str(_DEFAULT_DB_PATH)))


def init_db() -> None:
    """Create the tasks table if it does not already exist."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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
            """
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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
            """
            CREATE TABLE IF NOT EXISTS document_execution_receipts (
                execution_id TEXT PRIMARY KEY,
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
            """
            CREATE TABLE IF NOT EXISTS email_drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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
            """
            CREATE TABLE IF NOT EXISTS email_execution_receipts (
                execution_id TEXT PRIMARY KEY,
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
            """
            CREATE TABLE IF NOT EXISTS research_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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
            """
            CREATE TABLE IF NOT EXISTS research_execution_receipts (
                execution_id TEXT PRIMARY KEY,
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
            """
            CREATE TABLE IF NOT EXISTS calendar_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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
            """
            CREATE TABLE IF NOT EXISTS agent_workflows (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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
                idempotency_key TEXT NOT NULL UNIQUE
            )
            """
        )
        # Upgrade existing agent_workflow_steps CHECK constraint if created before create_reminder.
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
                idempotency_key TEXT UNIQUE
            )
            """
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
            """
            CREATE INDEX IF NOT EXISTS idx_agent_memories_status_type
                ON agent_memories (status, memory_type)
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
                normalized_key TEXT PRIMARY KEY,
                dismissed_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS proactive_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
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
            CREATE TABLE IF NOT EXISTS dismissed_insights (
                insight_id TEXT PRIMARY KEY,
                dismissed_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_goals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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
def get_connection() -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection configured with Row access."""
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
