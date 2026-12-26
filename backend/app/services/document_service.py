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


def create_document(payload: DocumentCreate) -> DocumentResponse:
    """Insert a new note or document row and return the created record."""
    now = _utc_now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO documents (
                title, content, document_type, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                payload.title,
                payload.content,
                payload.document_type,
                now,
                now,
            ),
        )
        document_id = cursor.lastrowid
        row = conn.execute(
            "SELECT * FROM documents WHERE id = ?",
            (document_id,),
        ).fetchone()
    return _row_to_document(row)


def list_documents() -> list[DocumentResponse]:
    """Return all notes and documents ordered newest first."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM documents ORDER BY id DESC"
        ).fetchall()
    return [_row_to_document(row) for row in rows]


def get_document(document_id: int) -> DocumentResponse | None:
    """Return a single document by ID, or None if not found."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM documents WHERE id = ?",
            (document_id,),
        ).fetchone()
    return _row_to_document(row) if row is not None else None


def update_document(
    document_id: int, payload: DocumentUpdate
) -> DocumentResponse | None:
    """Update only explicitly provided fields on an existing document."""
    fields_to_update: dict[str, object] = {}
    for field_name in ("title", "content", "document_type"):
        if field_name in payload.model_fields_set:
            value = getattr(payload, field_name)
            if field_name in ("title", "document_type") and value is None:
                raise ValueError(f"{field_name} cannot be null.")
            fields_to_update[field_name] = value

    with get_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM documents WHERE id = ?",
            (document_id,),
        ).fetchone()
        if existing is None:
            return None

        if not fields_to_update:
            return _row_to_document(existing)

        fields_to_update["updated_at"] = _utc_now_iso()
        assignments = ", ".join(f"{column} = ?" for column in fields_to_update)
        values = [*fields_to_update.values(), document_id]
        conn.execute(
            f"UPDATE documents SET {assignments} WHERE id = ?",
            values,
        )
        updated = conn.execute(
            "SELECT * FROM documents WHERE id = ?",
            (document_id,),
        ).fetchone()
    return _row_to_document(updated)


def delete_document(document_id: int) -> bool:
    """Delete a document by ID. Returns True if a row was deleted."""
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM documents WHERE id = ?",
            (document_id,),
        )
    return cursor.rowcount > 0
