from datetime import datetime, timezone
import sqlite3

from backend.app.db import get_connection
from backend.app.schemas import TaskCreate, TaskResponse, TaskUpdate


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _row_to_task(row: sqlite3.Row) -> TaskResponse:
    """Convert a SQLite row into a TaskResponse model."""
    return TaskResponse(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        deadline=row["deadline"],
        priority=row["priority"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def create_task(payload: TaskCreate) -> TaskResponse:
    """Insert a new task row and return the created record."""
    now = _utc_now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO tasks (
                title, description, deadline, priority, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.title,
                payload.description,
                payload.deadline,
                payload.priority,
                payload.status,
                now,
                now,
            ),
        )
        task_id = cursor.lastrowid
        row = conn.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
    return _row_to_task(row)


def list_tasks() -> list[TaskResponse]:
    """Return all tasks ordered newest first."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM tasks ORDER BY id DESC"
        ).fetchall()
    return [_row_to_task(row) for row in rows]


def get_task(task_id: int) -> TaskResponse | None:
    """Return a single task by ID, or None if not found."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
    return _row_to_task(row) if row is not None else None


def update_task(task_id: int, payload: TaskUpdate) -> TaskResponse | None:
    """Update only explicitly provided fields on an existing task."""
    fields_to_update: dict[str, object] = {}
    for field_name in ("title", "description", "deadline", "priority", "status"):
        if field_name in payload.model_fields_set:
            value = getattr(payload, field_name)
            if field_name in ("title", "priority", "status") and value is None:
                raise ValueError(f"{field_name} cannot be null.")
            fields_to_update[field_name] = value

    with get_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        if existing is None:
            return None

        if not fields_to_update:
            return _row_to_task(existing)

        fields_to_update["updated_at"] = _utc_now_iso()
        assignments = ", ".join(f"{column} = ?" for column in fields_to_update)
        values = [*fields_to_update.values(), task_id]
        conn.execute(
            f"UPDATE tasks SET {assignments} WHERE id = ?",
            values,
        )
        updated = conn.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
    return _row_to_task(updated)


def complete_task(task_id: int) -> TaskResponse | None:
    """Mark an existing task as completed."""
    now = _utc_now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
            ("completed", now, task_id),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
    return _row_to_task(row)


def delete_task(task_id: int) -> bool:
    """Delete a task by ID. Returns True if a row was deleted."""
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM tasks WHERE id = ?",
            (task_id,),
        )
    return cursor.rowcount > 0
