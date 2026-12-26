from datetime import datetime, timezone
import sqlite3
import uuid

from backend.app.db import get_connection
from backend.app.schemas import (
    EmailReceiptResponse,
    GenerationStatus,
    SaveStatus,
)


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _row_to_receipt(row: sqlite3.Row) -> EmailReceiptResponse:
    """Convert a SQLite row into an EmailReceiptResponse."""
    return EmailReceiptResponse(
        execution_id=row["execution_id"],
        purpose=row["purpose"],
        recipient_context=row["recipient_context"],
        generation_status=row["generation_status"],
        generated_subject=row["generated_subject"],
        save_status=row["save_status"],
        saved_email_id=row["saved_email_id"],
        error_message=row["error_message"],
        executed_at=row["executed_at"],
    )


def create_receipt(
    *,
    purpose: str,
    recipient_context: str | None,
    generation_status: GenerationStatus,
    generated_subject: str | None = None,
    save_status: SaveStatus = "pending",
    error_message: str | None = None,
) -> EmailReceiptResponse:
    """Persist a new email execution receipt in SQLite."""
    execution_id = str(uuid.uuid4())
    executed_at = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO email_execution_receipts (
                execution_id,
                purpose,
                recipient_context,
                generation_status,
                generated_subject,
                save_status,
                saved_email_id,
                error_message,
                executed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)
            """,
            (
                execution_id,
                purpose,
                recipient_context,
                generation_status,
                generated_subject,
                save_status,
                error_message,
                executed_at,
            ),
        )
        row = conn.execute(
            "SELECT * FROM email_execution_receipts WHERE execution_id = ?",
            (execution_id,),
        ).fetchone()
    return _row_to_receipt(row)


def get_receipt(execution_id: str) -> EmailReceiptResponse | None:
    """Fetch a single email execution receipt by execution_id."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM email_execution_receipts WHERE execution_id = ?",
            (execution_id,),
        ).fetchone()
    return _row_to_receipt(row) if row is not None else None


def list_receipts() -> list[EmailReceiptResponse]:
    """List all email execution receipts ordered newest first."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM email_execution_receipts ORDER BY executed_at DESC"
        ).fetchall()
    return [_row_to_receipt(row) for row in rows]


def update_receipt_save_result(
    execution_id: str,
    *,
    saved_email_id: int | None,
    save_status: SaveStatus,
    generated_subject: str,
    error_message: str | None = None,
) -> EmailReceiptResponse | None:
    """Update an email execution receipt after a save attempt."""
    executed_at = _utc_now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            UPDATE email_execution_receipts
            SET saved_email_id = ?,
                save_status = ?,
                generated_subject = ?,
                error_message = ?,
                executed_at = ?
            WHERE execution_id = ?
            """,
            (
                saved_email_id,
                save_status,
                generated_subject,
                error_message,
                executed_at,
                execution_id,
            ),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM email_execution_receipts WHERE execution_id = ?",
            (execution_id,),
        ).fetchone()
    return _row_to_receipt(row)
