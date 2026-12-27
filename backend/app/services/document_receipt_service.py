from datetime import datetime, timezone
import sqlite3
import uuid

from backend.app.db import get_connection
from backend.app.schemas import (
    DocumentReceiptResponse,
    DocumentType,
    GenerationStatus,
    SaveStatus,
)


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _row_to_receipt(row: sqlite3.Row) -> DocumentReceiptResponse:
    """Convert a SQLite row into a DocumentReceiptResponse."""
    return DocumentReceiptResponse(
        execution_id=row["execution_id"],
        instruction=row["instruction"],
        generation_status=row["generation_status"],
        generated_title=row["generated_title"],
        document_type=row["document_type"],
        saved_document_id=row["saved_document_id"],
        save_status=row["save_status"],
        error_message=row["error_message"],
        executed_at=row["executed_at"],
    )


def _require_valid_user_id(user_id: int) -> int:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("Valid positive user_id is required.")
    return user_id


def create_receipt(
    *,
    user_id: int,
    instruction: str,
    generation_status: GenerationStatus,
    generated_title: str | None = None,
    document_type: DocumentType | None = None,
    save_status: SaveStatus = "pending",
    error_message: str | None = None,
) -> DocumentReceiptResponse:
    """Persist a new document execution receipt owned by user_id."""
    uid = _require_valid_user_id(user_id)
    execution_id = str(uuid.uuid4())
    executed_at = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO document_execution_receipts (
                execution_id,
                user_id,
                instruction,
                generation_status,
                generated_title,
                document_type,
                saved_document_id,
                save_status,
                error_message,
                executed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
            """,
            (
                execution_id,
                uid,
                instruction,
                generation_status,
                generated_title,
                document_type,
                save_status,
                error_message,
                executed_at,
            ),
        )
        row = conn.execute(
            "SELECT * FROM document_execution_receipts WHERE execution_id = ? AND user_id = ?",
            (execution_id, uid),
        ).fetchone()
    return _row_to_receipt(row)


def get_receipt(execution_id: str, *, user_id: int) -> DocumentReceiptResponse | None:
    """Fetch a single receipt by execution_id owned by user_id."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM document_execution_receipts WHERE execution_id = ? AND user_id = ?",
            (execution_id, uid),
        ).fetchone()
    return _row_to_receipt(row) if row is not None else None


def list_receipts(*, user_id: int) -> list[DocumentReceiptResponse]:
    """List all document execution receipts owned by user_id ordered newest first."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM document_execution_receipts WHERE user_id = ? ORDER BY executed_at DESC",
            (uid,),
        ).fetchall()
    return [_row_to_receipt(row) for row in rows]


def update_receipt_save_result(
    execution_id: str,
    *,
    user_id: int,
    saved_document_id: int | None,
    save_status: SaveStatus,
    generated_title: str,
    document_type: DocumentType,
    error_message: str | None = None,
) -> DocumentReceiptResponse | None:
    """Update a receipt owned by user_id after an explicit document save attempt."""
    uid = _require_valid_user_id(user_id)
    executed_at = _utc_now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            UPDATE document_execution_receipts
            SET saved_document_id = ?,
                save_status = ?,
                generated_title = ?,
                document_type = ?,
                error_message = ?,
                executed_at = ?
            WHERE execution_id = ? AND user_id = ?
            """,
            (
                saved_document_id,
                save_status,
                generated_title,
                document_type,
                error_message,
                executed_at,
                execution_id,
                uid,
            ),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM document_execution_receipts WHERE execution_id = ? AND user_id = ?",
            (execution_id, uid),
        ).fetchone()
    return _row_to_receipt(row)
