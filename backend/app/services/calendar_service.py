from datetime import datetime, timedelta, timezone
import sqlite3
import uuid

from backend.app.db import get_connection
from backend.app.schemas import (
    AvailableTimeSlot,
    CalendarAvailabilityResponse,
    CalendarEventCreate,
    CalendarEventResponse,
    CalendarEventStatus,
    CalendarEventUpdate,
    CalendarOperation,
    CalendarReceiptResponse,
    CalendarReceiptStatus,
    parse_tz_aware_iso,
    validate_event_time_range,
)


class CalendarConflictError(Exception):
    """Raised when a proposed event overlaps existing scheduled events."""

    def __init__(self, conflicts: list[CalendarEventResponse]) -> None:
        super().__init__("Scheduling conflict detected.")
        self.conflicts = conflicts


def _effective_interval(
    start_iso: str, end_iso: str, all_day: bool
) -> tuple[datetime, datetime]:
    """Return a half-open [start, end) interval in UTC for overlap checks."""
    start_dt = datetime.fromisoformat(start_iso).astimezone(timezone.utc)
    end_dt = datetime.fromisoformat(end_iso).astimezone(timezone.utc)
    if all_day:
        if end_dt <= start_dt:
            end_dt = start_dt + timedelta(days=1)
        elif end_dt.second == 59:
            end_dt = end_dt + timedelta(seconds=1)
    return start_dt, end_dt


def _require_valid_user_id(user_id: int) -> int:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("Valid positive user_id is required.")
    return user_id


def find_conflicts(
    start_datetime: str,
    end_datetime: str,
    *,
    user_id: int,
    all_day: bool = False,
    exclude_event_id: int | None = None,
) -> list[CalendarEventResponse]:
    """Return all scheduled events owned by user_id that overlap the proposed interval."""
    uid = _require_valid_user_id(user_id)
    target_start, target_end = _effective_interval(
        start_datetime, end_datetime, all_day
    )
    with get_connection() as conn:
        if exclude_event_id is not None:
            rows = conn.execute(
                """
                SELECT * FROM calendar_events
                WHERE user_id = ? AND status = 'scheduled' AND id != ?
                ORDER BY start_datetime ASC, id ASC
                """,
                (uid, exclude_event_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM calendar_events
                WHERE user_id = ? AND status = 'scheduled'
                ORDER BY start_datetime ASC, id ASC
                """,
                (uid,),
            ).fetchall()

    conflicts: list[CalendarEventResponse] = []
    for row in rows:
        ev_start, ev_end = _effective_interval(
            row["start_datetime"], row["end_datetime"], bool(row["all_day"])
        )
        if target_start < ev_end and target_end > ev_start:
            conflicts.append(_row_to_event(row))
    return conflicts


def find_available_slots(
    range_start: str,
    range_end: str,
    duration_minutes: int = 30,
    *,
    user_id: int,
) -> CalendarAvailabilityResponse:
    """Compute actual available intervals within [range_start, range_end) for user_id."""
    uid = _require_valid_user_id(user_id)
    window_start = datetime.fromisoformat(range_start).astimezone(timezone.utc)
    window_end = datetime.fromisoformat(range_end).astimezone(timezone.utc)
    min_delta = timedelta(minutes=duration_minutes)

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT start_datetime, end_datetime, all_day
            FROM calendar_events
            WHERE user_id = ? AND status = 'scheduled'
            ORDER BY start_datetime ASC, id ASC
            """,
            (uid,),
        ).fetchall()

    busy_intervals: list[tuple[datetime, datetime]] = []
    for row in rows:
        ev_start, ev_end = _effective_interval(
            row["start_datetime"], row["end_datetime"], bool(row["all_day"])
        )
        clamped_start = max(ev_start, window_start)
        clamped_end = min(ev_end, window_end)
        if clamped_start < clamped_end:
            busy_intervals.append((clamped_start, clamped_end))

    busy_intervals.sort(key=lambda pair: pair[0])
    merged_busy: list[tuple[datetime, datetime]] = []
    for start_dt, end_dt in busy_intervals:
        if not merged_busy or start_dt > merged_busy[-1][1]:
            merged_busy.append((start_dt, end_dt))
        else:
            prev_start, prev_end = merged_busy[-1]
            merged_busy[-1] = (prev_start, max(prev_end, end_dt))

    available: list[AvailableTimeSlot] = []
    cursor = window_start
    for busy_start, busy_end in merged_busy:
        if busy_start - cursor >= min_delta:
            mins = int((busy_start - cursor).total_seconds() // 60)
            available.append(
                AvailableTimeSlot(
                    start_datetime=cursor.isoformat(),
                    end_datetime=busy_start.isoformat(),
                    duration_minutes=mins,
                )
            )
        cursor = max(cursor, busy_end)

    if window_end - cursor >= min_delta:
        mins = int((window_end - cursor).total_seconds() // 60)
        available.append(
            AvailableTimeSlot(
                start_datetime=cursor.isoformat(),
                end_datetime=window_end.isoformat(),
                duration_minutes=mins,
            )
        )

    return CalendarAvailabilityResponse(
        range_start=window_start.isoformat(),
        range_end=window_end.isoformat(),
        duration_minutes=duration_minutes,
        available_slots=available,
    )


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _row_to_event(row: sqlite3.Row) -> CalendarEventResponse:
    """Convert a SQLite row into a CalendarEventResponse."""
    return CalendarEventResponse(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        start_datetime=row["start_datetime"],
        end_datetime=row["end_datetime"],
        all_day=bool(row["all_day"]),
        location=row["location"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_receipt(row: sqlite3.Row) -> CalendarReceiptResponse:
    """Convert a SQLite row into a CalendarReceiptResponse."""
    return CalendarReceiptResponse(
        execution_id=row["execution_id"],
        operation=row["operation"],
        summary=row["summary"],
        execution_status=row["execution_status"],
        event_id=row["event_id"],
        error_message=row["error_message"],
        executed_at=row["executed_at"],
    )


def _insert_receipt(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    operation: CalendarOperation,
    summary: str,
    execution_status: CalendarReceiptStatus,
    event_id: int | None,
    error_message: str | None,
    executed_at: str,
) -> None:
    """Insert a calendar execution receipt owned by user_id inside an active connection."""
    conn.execute(
        """
        INSERT INTO calendar_execution_receipts (
            execution_id, user_id, operation, summary, execution_status,
            event_id, error_message, executed_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            user_id,
            operation,
            summary,
            execution_status,
            event_id,
            error_message,
            executed_at,
        ),
    )


def _record_failed_receipt(
    *,
    user_id: int,
    operation: CalendarOperation,
    summary: str,
    event_id: int | None,
    error_message: str,
) -> None:
    """Persist a failed calendar execution receipt in its own transaction."""
    with get_connection() as conn:
        _insert_receipt(
            conn,
            user_id=user_id,
            operation=operation,
            summary=summary,
            execution_status="failed",
            event_id=event_id,
            error_message=error_message,
            executed_at=_utc_now_iso(),
        )


def create_event(payload: CalendarEventCreate, *, user_id: int) -> CalendarEventResponse:
    """Insert a calendar event owned by user_id and record its execution receipt atomically."""
    uid = _require_valid_user_id(user_id)
    if not payload.allow_conflict:
        conflicts = find_conflicts(
            payload.start_datetime,
            payload.end_datetime,
            user_id=uid,
            all_day=payload.all_day,
        )
        if conflicts:
            _record_failed_receipt(
                user_id=uid,
                operation="create",
                summary=f"Create event: {payload.title}",
                event_id=None,
                error_message="Scheduling conflict detected.",
            )
            raise CalendarConflictError(conflicts)

    now = _utc_now_iso()
    try:
        with get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO calendar_events (
                    user_id, title, description, start_datetime, end_datetime,
                    all_day, location, status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    payload.title,
                    payload.description,
                    payload.start_datetime,
                    payload.end_datetime,
                    1 if payload.all_day else 0,
                    payload.location,
                    "scheduled",
                    now,
                    now,
                ),
            )
            event_id = cursor.lastrowid
            _insert_receipt(
                conn,
                user_id=uid,
                operation="create",
                summary=f"Created event: {payload.title}",
                execution_status="succeeded",
                event_id=event_id,
                error_message=None,
                executed_at=now,
            )
            row = conn.execute(
                "SELECT * FROM calendar_events WHERE id = ? AND user_id = ?",
                (event_id, uid),
            ).fetchone()
        return _row_to_event(row)
    except Exception:
        _record_failed_receipt(
            user_id=uid,
            operation="create",
            summary=f"Create event: {payload.title}",
            event_id=None,
            error_message="Failed to create calendar event in database.",
        )
        raise


def list_events(
    *,
    user_id: int,
    start_after: str | None = None,
    end_before: str | None = None,
    status: CalendarEventStatus | None = None,
) -> list[CalendarEventResponse]:
    """List calendar events owned by user_id with optional date-range and status filters."""
    uid = _require_valid_user_id(user_id)
    clauses: list[str] = ["user_id = ?"]
    params: list[object] = [uid]

    if start_after is not None:
        normalized_start = parse_tz_aware_iso(start_after, "start_after").isoformat()
        clauses.append("end_datetime >= ?")
        params.append(normalized_start)

    if end_before is not None:
        normalized_end = parse_tz_aware_iso(end_before, "end_before").isoformat()
        clauses.append("start_datetime <= ?")
        params.append(normalized_end)

    if status is not None:
        clauses.append("status = ?")
        params.append(status)

    where_sql = f"WHERE {' AND '.join(clauses)}"
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM calendar_events {where_sql} ORDER BY start_datetime ASC, id ASC",
            params,
        ).fetchall()
    return [_row_to_event(row) for row in rows]


def get_event(event_id: int, *, user_id: int) -> CalendarEventResponse | None:
    """Return a single calendar event owned by user_id, or None if not found."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM calendar_events WHERE id = ? AND user_id = ?",
            (event_id, uid),
        ).fetchone()
    return _row_to_event(row) if row is not None else None


def update_event(
    event_id: int, payload: CalendarEventUpdate, *, user_id: int
) -> CalendarEventResponse | None:
    """Update only explicitly provided fields on an existing event owned by user_id."""
    uid = _require_valid_user_id(user_id)
    fields_to_update: dict[str, object] = {}
    for field_name in (
        "title",
        "description",
        "start_datetime",
        "end_datetime",
        "all_day",
        "location",
    ):
        if field_name in payload.model_fields_set:
            value = getattr(payload, field_name)
            if (
                field_name in ("title", "start_datetime", "end_datetime", "all_day")
                and value is None
            ):
                raise ValueError(f"{field_name} cannot be null.")
            fields_to_update[field_name] = value

    with get_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM calendar_events WHERE id = ? AND user_id = ?",
            (event_id, uid),
        ).fetchone()
        if existing is None:
            return None

        if not fields_to_update:
            return _row_to_event(existing)

        merged_start = str(
            fields_to_update.get("start_datetime", existing["start_datetime"])
        )
        merged_end = str(
            fields_to_update.get("end_datetime", existing["end_datetime"])
        )
        merged_all_day = bool(
            fields_to_update.get("all_day", bool(existing["all_day"]))
        )
        validate_event_time_range(
            datetime.fromisoformat(merged_start),
            datetime.fromisoformat(merged_end),
            merged_all_day,
        )

        if not payload.allow_conflict:
            conflicts = find_conflicts(
                merged_start,
                merged_end,
                user_id=uid,
                all_day=merged_all_day,
                exclude_event_id=event_id,
            )
            if conflicts:
                _insert_receipt(
                    conn,
                    user_id=uid,
                    operation="update",
                    summary=f"Update event: {existing['title']}",
                    execution_status="failed",
                    event_id=event_id,
                    error_message="Scheduling conflict detected.",
                    executed_at=_utc_now_iso(),
                )
                conn.commit()
                raise CalendarConflictError(conflicts)

        if "all_day" in fields_to_update:
            fields_to_update["all_day"] = 1 if fields_to_update["all_day"] else 0

        now = _utc_now_iso()
        fields_to_update["updated_at"] = now
        assignments = ", ".join(f"{column} = ?" for column in fields_to_update)
        values = [*fields_to_update.values(), event_id, uid]
        conn.execute(
            f"UPDATE calendar_events SET {assignments} WHERE id = ? AND user_id = ?",
            values,
        )
        updated = conn.execute(
            "SELECT * FROM calendar_events WHERE id = ? AND user_id = ?",
            (event_id, uid),
        ).fetchone()
        _insert_receipt(
            conn,
            user_id=uid,
            operation="update",
            summary=f"Updated event: {updated['title']}",
            execution_status="succeeded",
            event_id=event_id,
            error_message=None,
            executed_at=now,
        )
    return _row_to_event(updated)


def cancel_event(event_id: int, *, user_id: int) -> CalendarEventResponse | None:
    """Mark an existing event owned by user_id as cancelled without deleting its record."""
    uid = _require_valid_user_id(user_id)
    now = _utc_now_iso()
    with get_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM calendar_events WHERE id = ? AND user_id = ?",
            (event_id, uid),
        ).fetchone()
        if existing is None:
            return None

        conn.execute(
            "UPDATE calendar_events SET status = ?, updated_at = ? WHERE id = ? AND user_id = ?",
            ("cancelled", now, event_id, uid),
        )
        updated = conn.execute(
            "SELECT * FROM calendar_events WHERE id = ? AND user_id = ?",
            (event_id, uid),
        ).fetchone()
        _insert_receipt(
            conn,
            user_id=uid,
            operation="cancel",
            summary=f"Cancelled event: {updated['title']}",
            execution_status="succeeded",
            event_id=event_id,
            error_message=None,
            executed_at=now,
        )
    return _row_to_event(updated)


def delete_event(event_id: int, *, user_id: int) -> bool:
    """Delete an event owned by user_id while retaining its execution receipt."""
    uid = _require_valid_user_id(user_id)
    now = _utc_now_iso()
    with get_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM calendar_events WHERE id = ? AND user_id = ?",
            (event_id, uid),
        ).fetchone()
        if existing is None:
            return False

        conn.execute(
            "DELETE FROM calendar_events WHERE id = ? AND user_id = ?",
            (event_id, uid),
        )
        _insert_receipt(
            conn,
            user_id=uid,
            operation="delete",
            summary=f"Deleted event: {existing['title']}",
            execution_status="succeeded",
            event_id=event_id,
            error_message=None,
            executed_at=now,
        )
    return True


def list_receipts(*, user_id: int) -> list[CalendarReceiptResponse]:
    """Return all calendar execution receipts owned by user_id ordered newest first."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM calendar_execution_receipts WHERE user_id = ? ORDER BY executed_at DESC",
            (uid,),
        ).fetchall()
    return [_row_to_receipt(row) for row in rows]
