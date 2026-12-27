from datetime import datetime, timezone
import sqlite3

from backend.app.db import get_connection
from backend.app.schemas import DocumentCreate, DocumentResponse, DocumentUpdate


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _row_to_document(row: sqlite3.Row) -> DocumentResponse:
    """Convert a SQLite row into a DocumentResponse model."""
    return DocumentResponse(
        id=row["id"],
        title=row["title"],
        content=row["content"],
        document_type=row["document_type"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _require_valid_user_id(user_id: int) -> int:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("Valid positive user_id is required.")
    return user_id


def create_document(payload: DocumentCreate, *, user_id: int) -> DocumentResponse:
    """Insert a new note or document row owned by user_id and return the created record."""
    uid = _require_valid_user_id(user_id)
    now = _utc_now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO documents (
                user_id, title, content, document_type, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                uid,
                payload.title,
                payload.content,
                payload.document_type,
                now,
                now,
            ),
        )
        document_id = cursor.lastrowid
        row = conn.execute(
            "SELECT * FROM documents WHERE id = ? AND user_id = ?",
            (document_id, uid),
        ).fetchone()
    return _row_to_document(row)


def list_documents(*, user_id: int) -> list[DocumentResponse]:
    """Return all notes and documents owned by user_id ordered newest first."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM documents WHERE user_id = ? ORDER BY id DESC",
            (uid,),
        ).fetchall()
    return [_row_to_document(row) for row in rows]


def get_document(document_id: int, *, user_id: int) -> DocumentResponse | None:
    """Return a single document owned by user_id, or None if not found."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM documents WHERE id = ? AND user_id = ?",
            (document_id, uid),
        ).fetchone()
    return _row_to_document(row) if row is not None else None


def update_document(
    document_id: int, payload: DocumentUpdate, *, user_id: int
) -> DocumentResponse | None:
    """Update only explicitly provided fields on an existing document owned by user_id."""
    uid = _require_valid_user_id(user_id)
    fields_to_update: dict[str, object] = {}
    for field_name in ("title", "content", "document_type"):
        if field_name in payload.model_fields_set:
            value = getattr(payload, field_name)
            if field_name in ("title", "document_type") and value is None:
                raise ValueError(f"{field_name} cannot be null.")
            fields_to_update[field_name] = value

    with get_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM documents WHERE id = ? AND user_id = ?",
            (document_id, uid),
        ).fetchone()
        if existing is None:
            return None

        if not fields_to_update:
            return _row_to_document(existing)

        fields_to_update["updated_at"] = _utc_now_iso()
        assignments = ", ".join(f"{column} = ?" for column in fields_to_update)
        values = [*fields_to_update.values(), document_id, uid]
        conn.execute(
            f"UPDATE documents SET {assignments} WHERE id = ? AND user_id = ?",
            values,
        )
        updated = conn.execute(
            "SELECT * FROM documents WHERE id = ? AND user_id = ?",
            (document_id, uid),
        ).fetchone()
    return _row_to_document(updated)


def delete_document(document_id: int, *, user_id: int) -> bool:
    """Delete a document owned by user_id. Returns True if a row was deleted."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM documents WHERE id = ? AND user_id = ?",
            (document_id, uid),
        )
    return cursor.rowcount > 0
