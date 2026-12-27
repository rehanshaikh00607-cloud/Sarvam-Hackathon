from datetime import datetime, timezone
import sqlite3

from backend.app.db import get_connection
from backend.app.schemas import (
    EmailDraftCreate,
    EmailDraftResponse,
    EmailDraftUpdate,
    EmailDraftWithReceiptResponse,
)
from backend.app.services.email_receipt_service import _row_to_receipt


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _row_to_email_draft(row: sqlite3.Row) -> EmailDraftResponse:
    """Convert a SQLite row into an EmailDraftResponse model."""
    return EmailDraftResponse(
        id=row["id"],
        recipient=row["recipient"],
        cc=row["cc"],
        subject=row["subject"],
        body=row["body"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _require_valid_user_id(user_id: int) -> int:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("Valid positive user_id is required.")
    return user_id


def create_email_draft(payload: EmailDraftCreate, *, user_id: int) -> EmailDraftResponse:
    """Insert a new email draft row owned by user_id (never sends email)."""
    uid = _require_valid_user_id(user_id)
    now = _utc_now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO email_drafts (
                user_id, recipient, cc, subject, body, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                uid,
                payload.recipient,
                payload.cc,
                payload.subject,
                payload.body,
                "draft",
                now,
                now,
            ),
        )
        draft_id = cursor.lastrowid
        row = conn.execute(
            "SELECT * FROM email_drafts WHERE id = ? AND user_id = ?",
            (draft_id, uid),
        ).fetchone()
    return _row_to_email_draft(row)


def list_email_drafts(*, user_id: int) -> list[EmailDraftResponse]:
    """Return all saved email drafts owned by user_id ordered newest first."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM email_drafts WHERE user_id = ? ORDER BY id DESC",
            (uid,),
        ).fetchall()
    return [_row_to_email_draft(row) for row in rows]


def create_email_draft_with_receipt(
    payload: EmailDraftCreate, execution_id: str, *, user_id: int
) -> EmailDraftWithReceiptResponse:
    """Atomically insert an email draft and mark its user-owned execution receipt saved."""
    uid = _require_valid_user_id(user_id)
    now = _utc_now_iso()
    with get_connection() as conn:
        existing_receipt = conn.execute(
            "SELECT save_status FROM email_execution_receipts WHERE execution_id = ? AND user_id = ?",
            (execution_id, uid),
        ).fetchone()
        if existing_receipt is None:
            raise LookupError(f"Email receipt '{execution_id}' not found.")
        if existing_receipt["save_status"] == "saved":
            raise ValueError("This email execution has already been saved.")

        cursor = conn.execute(
            """
            INSERT INTO email_drafts (
                user_id, recipient, cc, subject, body, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                uid,
                payload.recipient,
                payload.cc,
                payload.subject,
                payload.body,
                "draft",
                now,
                now,
            ),
        )
        draft_id = cursor.lastrowid
        draft_row = conn.execute(
            "SELECT * FROM email_drafts WHERE id = ? AND user_id = ?",
            (draft_id, uid),
        ).fetchone()

        receipt_cursor = conn.execute(
            """
            UPDATE email_execution_receipts
            SET saved_email_id = ?,
                save_status = ?,
                generated_subject = ?,
                error_message = NULL,
                executed_at = ?
            WHERE execution_id = ? AND user_id = ? AND save_status != 'saved'
            """,
            (draft_id, "saved", payload.subject, now, execution_id, uid),
        )
        if receipt_cursor.rowcount == 0:
            raise ValueError("This email execution has already been saved.")

        receipt_row = conn.execute(
            "SELECT * FROM email_execution_receipts WHERE execution_id = ? AND user_id = ?",
            (execution_id, uid),
        ).fetchone()

    draft = _row_to_email_draft(draft_row)
    receipt = _row_to_receipt(receipt_row)
    return EmailDraftWithReceiptResponse(**draft.model_dump(), receipt=receipt)


def get_email_draft(email_id: int, *, user_id: int) -> EmailDraftResponse | None:
    """Return a single email draft owned by user_id, or None if not found."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM email_drafts WHERE id = ? AND user_id = ?",
            (email_id, uid),
        ).fetchone()
    return _row_to_email_draft(row) if row is not None else None


def update_email_draft(
    email_id: int, payload: EmailDraftUpdate, *, user_id: int
) -> EmailDraftResponse | None:
    """Update only explicitly provided fields on an existing email draft owned by user_id."""
    uid = _require_valid_user_id(user_id)
    fields_to_update: dict[str, object] = {}
    for field_name in ("recipient", "cc", "subject", "body"):
        if field_name in payload.model_fields_set:
            value = getattr(payload, field_name)
            if field_name in ("recipient", "subject", "body") and value is None:
                raise ValueError(f"{field_name} cannot be null.")
            fields_to_update[field_name] = value

    with get_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM email_drafts WHERE id = ? AND user_id = ?",
            (email_id, uid),
        ).fetchone()
        if existing is None:
            return None

        if not fields_to_update:
            return _row_to_email_draft(existing)

        fields_to_update["updated_at"] = _utc_now_iso()
        assignments = ", ".join(f"{column} = ?" for column in fields_to_update)
        values = [*fields_to_update.values(), email_id, uid]
        conn.execute(
            f"UPDATE email_drafts SET {assignments} WHERE id = ? AND user_id = ?",
            values,
        )
        updated = conn.execute(
            "SELECT * FROM email_drafts WHERE id = ? AND user_id = ?",
            (email_id, uid),
        ).fetchone()
    return _row_to_email_draft(updated)


def delete_email_draft(email_id: int, *, user_id: int) -> bool:
    """Delete an email draft owned by user_id. Returns True if a row was deleted."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM email_drafts WHERE id = ? AND user_id = ?",
            (email_id, uid),
        )
    return cursor.rowcount > 0
