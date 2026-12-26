from datetime import datetime, timezone
import sqlite3

from backend.app.db import get_connection
from backend.app.schemas import (
    ReminderCreate,
    ReminderFilter,
    ReminderInterpretRequest,
    ReminderInterpretResponse,
    ReminderResponse,
    ReminderUpdate,
    normalize_remind_at_to_utc,
    normalize_timezone_name,
)
from backend.app.services import sarvam_service


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_reminder(row: sqlite3.Row) -> ReminderResponse:
    return ReminderResponse(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        remind_at_utc=row["remind_at_utc"],
        timezone=row["timezone"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
        source=row["source"],
        idempotency_key=row["idempotency_key"],
    )


def interpret_reminder(payload: ReminderInterpretRequest) -> ReminderInterpretResponse:
    """Use Sarvam 105B to extract reminder details and validate timestamps on backend."""
    raw = sarvam_service.interpret_reminder_request(
        payload.request,
        payload.local_now,
        timezone_name=payload.timezone_name,
        preferred_language=payload.preferred_language,
    )

    if raw.is_recurring:
        return ReminderInterpretResponse(
            needs_clarification=True,
            clarification_question=(
                raw.clarification_question
                or "Recurring reminders are not yet supported. Please specify a single date and time for a one-time reminder."
            ),
            is_recurring=True,
            title=raw.title,
            description=raw.description,
            timezone=raw.timezone or payload.timezone_name,
        )

    if raw.needs_clarification or not raw.remind_at_local or not raw.title:
        return ReminderInterpretResponse(
            needs_clarification=True,
            clarification_question=(
                raw.clarification_question
                or "Please clarify what you want to be reminded about and the exact date/time."
            ),
            is_recurring=False,
            title=raw.title,
            description=raw.description,
            timezone=raw.timezone or payload.timezone_name,
        )

    tz_label = (raw.timezone or payload.timezone_name or "").strip() or "UTC"
    try:
        tz_label = normalize_timezone_name(tz_label)
        remind_at_utc = normalize_remind_at_to_utc(raw.remind_at_local, tz_label)
    except ValueError:
        return ReminderInterpretResponse(
            needs_clarification=True,
            clarification_question=(
                "I couldn't confirm the exact date/time and timezone. Please specify the date, time, and timezone."
            ),
            is_recurring=False,
            title=raw.title,
            description=raw.description,
            timezone=tz_label,
        )

    return ReminderInterpretResponse(
        needs_clarification=False,
        clarification_question=None,
        is_recurring=False,
        title=raw.title.strip(),
        description=raw.description.strip() if raw.description else None,
        remind_at_local=raw.remind_at_local,
        remind_at_utc=remind_at_utc,
        timezone=tz_label,
    )


def _require_valid_user_id(user_id: int) -> int:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("Valid positive user_id is required.")
    return user_id


def create_reminder(payload: ReminderCreate, *, user_id: int) -> ReminderResponse:
    """Persist a one-time reminder in UTC for user_id, deduplicating by (user_id, idempotency_key)."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        if payload.idempotency_key:
            existing = conn.execute(
                "SELECT * FROM reminders WHERE user_id = ? AND idempotency_key = ?",
                (uid, payload.idempotency_key),
            ).fetchone()
            if existing is not None:
                return _row_to_reminder(existing)

        now = _utc_now_iso()
        cursor = conn.execute(
            """
            INSERT INTO reminders (
                user_id, title, description, remind_at_utc, timezone, status,
                created_at, updated_at, completed_at, source, idempotency_key
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, NULL, ?, ?)
            """,
            (
                uid,
                payload.title,
                payload.description,
                payload.remind_at,
                payload.timezone,
                now,
                now,
                payload.source,
                payload.idempotency_key,
            ),
        )
        reminder_id = cursor.lastrowid
        row = conn.execute(
            "SELECT * FROM reminders WHERE id = ? AND user_id = ?", (reminder_id, uid)
        ).fetchone()
    return _row_to_reminder(row)


def list_reminders(
    filter_type: ReminderFilter = "all", now_utc: str | None = None, *, user_id: int
) -> list[ReminderResponse]:
    """List reminders owned by user_id filtered by status or due/upcoming/overdue window."""
    uid = _require_valid_user_id(user_id)
    ref_now = (
        datetime.fromisoformat(now_utc).astimezone(timezone.utc).isoformat()
        if now_utc
        else _utc_now_iso()
    )

    query = "SELECT * FROM reminders WHERE user_id = ?"
    params: list[object] = [uid]

    if filter_type == "upcoming":
        query += " AND status = 'pending' AND remind_at_utc > ?"
        params.append(ref_now)
    elif filter_type in ("overdue", "due"):
        query += " AND status = 'pending' AND remind_at_utc <= ?"
        params.append(ref_now)
    elif filter_type == "completed":
        query += " AND status = 'completed'"
    elif filter_type == "dismissed":
        query += " AND status = 'dismissed'"

    query += " ORDER BY remind_at_utc ASC, id ASC"

    with get_connection() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_row_to_reminder(row) for row in rows]


def list_due_reminders(now_utc: str | None = None, *, user_id: int) -> list[ReminderResponse]:
    """Return pending reminders owned by user_id whose scheduled UTC instant has arrived."""
    return list_reminders(filter_type="due", now_utc=now_utc, user_id=user_id)


def get_reminder(reminder_id: int, *, user_id: int) -> ReminderResponse | None:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM reminders WHERE id = ? AND user_id = ?", (reminder_id, uid)
        ).fetchone()
    return _row_to_reminder(row) if row else None


def update_reminder(
    reminder_id: int, payload: ReminderUpdate, *, user_id: int
) -> ReminderResponse | None:
    uid = _require_valid_user_id(user_id)
    existing = get_reminder(reminder_id, user_id=uid)
    if existing is None:
        return None

    updates: dict[str, object] = {}
    if payload.title is not None:
        updates["title"] = payload.title
    if "description" in payload.model_fields_set:
        desc = payload.description.strip() if payload.description else None
        updates["description"] = desc or None
    if payload.remind_at is not None or payload.timezone is not None:
        tz_val = payload.timezone or existing.timezone
        raw_dt = payload.remind_at or existing.remind_at_utc
        updates["remind_at_utc"] = normalize_remind_at_to_utc(raw_dt, tz_val)
        updates["timezone"] = tz_val

    if not updates:
        return existing

    updates["updated_at"] = _utc_now_iso()
    assignments = ", ".join(f"{col} = ?" for col in updates)
    values = list(updates.values()) + [reminder_id, uid]

    with get_connection() as conn:
        conn.execute(
            f"UPDATE reminders SET {assignments} WHERE id = ? AND user_id = ?",
            values,
        )
        row = conn.execute(
            "SELECT * FROM reminders WHERE id = ? AND user_id = ?", (reminder_id, uid)
        ).fetchone()
    return _row_to_reminder(row)


def complete_reminder(reminder_id: int, *, user_id: int) -> ReminderResponse | None:
    uid = _require_valid_user_id(user_id)
    now = _utc_now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            UPDATE reminders
            SET status = 'completed',
                completed_at = COALESCE(completed_at, ?),
                updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (now, now, reminder_id, uid),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM reminders WHERE id = ? AND user_id = ?", (reminder_id, uid)
        ).fetchone()
    return _row_to_reminder(row)


def dismiss_reminder(reminder_id: int, *, user_id: int) -> ReminderResponse | None:
    uid = _require_valid_user_id(user_id)
    now = _utc_now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            UPDATE reminders
            SET status = 'dismissed',
                updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (now, reminder_id, uid),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM reminders WHERE id = ? AND user_id = ?", (reminder_id, uid)
        ).fetchone()
    return _row_to_reminder(row)


def delete_reminder(reminder_id: int, *, user_id: int) -> bool:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM reminders WHERE id = ? AND user_id = ?", (reminder_id, uid)
        )
    return cursor.rowcount > 0
