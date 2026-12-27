from datetime import datetime, timezone
import re
import sqlite3

from backend.app.db import get_connection
from backend.app.schemas import (
    MemoryCaptureConfirmRequest,
    MemoryCaptureResult,
    MemoryCreate,
    MemoryResponse,
    MemoryType,
    MemoryUpdate,
)

MAX_RETRIEVED_MEMORIES = 5

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk_[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"\bSARVAM_API_KEY\b", re.IGNORECASE),
    re.compile(r"\b(api[_-]?key|password|secret|token)\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{12,}", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)

_CATEGORY_HINTS: dict[str, set[str]] = {
    "preference": {"prefer", "short", "brief", "format", "bullet", "tone", "style"},
    "project": {"project", "app", "repo", "build", "resumematch", "doit"},
    "communication_preference": {"email", "draft", "reply", "tone", "marathi", "hindi", "language", "speak"},
    "recurring_instruction": {"remind", "reminder", "morning", "evening", "schedule", "calendar"},
    "work_context": {"team", "manager", "deadline", "sprint", "work", "meeting"},
    "fact": {"name", "role", "timezone", "city", "college", "company"},
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def contains_sensitive_secret(text: str) -> bool:
    """Return True if text appears to contain an API key, password, or credential."""
    return any(pattern.search(text) for pattern in _SECRET_PATTERNS)


def _derive_normalized_key(content: str, provided: str | None = None) -> str:
    raw = provided if provided and provided.strip() else content
    collapsed = " ".join(raw.lower().split())
    return collapsed[:180]


def _row_to_memory(row: sqlite3.Row) -> MemoryResponse:
    return MemoryResponse(
        id=row["id"],
        memory_type=row["memory_type"],
        content=row["content"],
        normalized_key=row["normalized_key"],
        language=row["language"],
        source=row["source"],
        confidence=float(row["confidence"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_used_at=row["last_used_at"],
        status=row["status"],
        expires_at=row["expires_at"],
    )


def _require_valid_user_id(user_id: int) -> int:
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("A valid authenticated user_id is required.")
    return user_id


def create_memory(payload: MemoryCreate, *, user_id: int) -> MemoryResponse:
    """Persist a user-approved memory, rejecting secrets and deduplicating active keys."""
    uid = _require_valid_user_id(user_id)
    if contains_sensitive_secret(payload.content):
        raise ValueError(
            "Sensitive credentials, passwords, or API keys cannot be stored in memory."
        )

    norm_key = _derive_normalized_key(payload.content, payload.normalized_key)
    now = _utc_now_iso()

    with get_connection() as conn:
        existing = conn.execute(
            """
            SELECT * FROM agent_memories
            WHERE user_id = ? AND memory_type = ? AND normalized_key = ? AND status = 'active'
            """,
            (uid, payload.memory_type, norm_key),
        ).fetchone()
        if existing is not None:
            conn.execute(
                """
                UPDATE agent_memories
                SET content = ?, language = ?, source = ?, confidence = ?,
                    updated_at = ?, expires_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    payload.content,
                    payload.language,
                    payload.source,
                    payload.confidence,
                    now,
                    payload.expires_at,
                    existing["id"],
                    uid,
                ),
            )
            row = conn.execute(
                "SELECT * FROM agent_memories WHERE id = ? AND user_id = ?",
                (existing["id"], uid),
            ).fetchone()
            return _row_to_memory(row)

        cursor = conn.execute(
            """
            INSERT INTO agent_memories (
                user_id, memory_type, content, normalized_key, language, source,
                confidence, created_at, updated_at, last_used_at, status, expires_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'active', ?)
            """,
            (
                uid,
                payload.memory_type,
                payload.content,
                norm_key,
                payload.language,
                payload.source,
                payload.confidence,
                now,
                now,
                payload.expires_at,
            ),
        )
        mem_id = cursor.lastrowid
        row = conn.execute(
            "SELECT * FROM agent_memories WHERE id = ? AND user_id = ?",
            (mem_id, uid),
        ).fetchone()
    return _row_to_memory(row)


def list_memories(
    memory_type: MemoryType | None = None,
    status: str = "active",
    limit: int = 50,
    *,
    user_id: int,
) -> list[MemoryResponse]:
    """List persisted memories with optional type and status filters."""
    uid = _require_valid_user_id(user_id)
    clauses: list[str] = ["user_id = ?"]
    params: list[object] = [uid]

    if status in ("active", "archived"):
        clauses.append("status = ?")
        params.append(status)
    if memory_type is not None:
        clauses.append("memory_type = ?")
        params.append(memory_type)

    where_sql = f"WHERE {' AND '.join(clauses)}"
    params.append(max(1, min(limit, 200)))

    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM agent_memories {where_sql} ORDER BY updated_at DESC, id DESC LIMIT ?",
            params,
        ).fetchall()
    return [_row_to_memory(r) for r in rows]


def get_memory(memory_id: int, *, user_id: int) -> MemoryResponse | None:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM agent_memories WHERE id = ? AND user_id = ?",
            (memory_id, uid),
        ).fetchone()
    return _row_to_memory(row) if row else None


def update_memory(
    memory_id: int, payload: MemoryUpdate, *, user_id: int
) -> MemoryResponse | None:
    uid = _require_valid_user_id(user_id)
    existing = get_memory(memory_id, user_id=uid)
    if existing is None:
        return None

    updates: dict[str, object] = {}
    if payload.memory_type is not None:
        updates["memory_type"] = payload.memory_type
    if payload.content is not None:
        if contains_sensitive_secret(payload.content):
            raise ValueError(
                "Sensitive credentials, passwords, or API keys cannot be stored in memory."
            )
        updates["content"] = payload.content
        updates["normalized_key"] = _derive_normalized_key(payload.content)
    if payload.language is not None:
        updates["language"] = payload.language
    if payload.status is not None:
        updates["status"] = payload.status
    if "expires_at" in payload.model_fields_set:
        updates["expires_at"] = payload.expires_at

    if not updates:
        return existing

    updates["updated_at"] = _utc_now_iso()
    assignments = ", ".join(f"{col} = ?" for col in updates)
    values = list(updates.values()) + [memory_id, uid]

    with get_connection() as conn:
        conn.execute(
            f"UPDATE agent_memories SET {assignments} WHERE id = ? AND user_id = ?",
            values,
        )
        row = conn.execute(
            "SELECT * FROM agent_memories WHERE id = ? AND user_id = ?",
            (memory_id, uid),
        ).fetchone()
    return _row_to_memory(row)


def delete_memory(memory_id: int, *, user_id: int) -> bool:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM agent_memories WHERE id = ? AND user_id = ?",
            (memory_id, uid),
        )
    return cursor.rowcount > 0


def _tokenize(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[\w\u0900-\u097F\u0980-\u09FF\u0A80-\u0AFF\u0B80-\u0BFF]+", text.lower())
        if len(tok) >= 2
    }


def search_memories(
    query: str, limit: int = MAX_RETRIEVED_MEMORIES, *, user_id: int
) -> list[MemoryResponse]:
    """Retrieve up to `limit` active, non-expired memories ranked by relevance."""
    uid = _require_valid_user_id(user_id)
    bounded_limit = max(1, min(limit, MAX_RETRIEVED_MEMORIES))
    now_iso = _utc_now_iso()
    query_tokens = _tokenize(query)

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM agent_memories
            WHERE user_id = ?
              AND status = 'active'
              AND (expires_at IS NULL OR expires_at > ?)
            ORDER BY updated_at DESC, id DESC
            LIMIT 200
            """,
            (uid, now_iso),
        ).fetchall()

        scored: list[tuple[float, sqlite3.Row]] = []
        for row in rows:
            mem_tokens = _tokenize(f"{row['content']} {row['normalized_key']}")
            overlap = len(query_tokens & mem_tokens)
            hint_tokens = _CATEGORY_HINTS.get(row["memory_type"], set())
            hint_overlap = len(query_tokens & hint_tokens)
            score = overlap * 2.0 + hint_overlap * 1.0
            if score > 0:
                scored.append((score, row))

        scored.sort(key=lambda pair: (pair[0], pair[1]["updated_at"], pair[1]["id"]), reverse=True)
        selected_rows = [pair[1] for pair in scored[:bounded_limit]]

        if selected_rows:
            ids = [r["id"] for r in selected_rows]
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE agent_memories SET last_used_at = ? WHERE user_id = ? AND id IN ({placeholders})",
                [now_iso, uid, *ids],
            )
            refreshed = conn.execute(
                f"SELECT * FROM agent_memories WHERE user_id = ? AND id IN ({placeholders})",
                [uid, *ids],
            ).fetchall()
            by_id = {r["id"]: _row_to_memory(r) for r in refreshed}
            return [by_id[i] for i in ids if i in by_id]

    return []


def format_memories_for_planner(memories: list[MemoryResponse]) -> str:
    """Format retrieved memories as untrusted data context for Sarvam planning."""
    if not memories:
        return ""
    lines = ["<user_memories>"]
    for mem in memories[:MAX_RETRIEVED_MEMORIES]:
        safe_content = mem.content.replace("<", "&lt;").replace(">", "&gt;")
        lines.append(
            f"- [{mem.memory_type} | {mem.language}] {safe_content}"
        )
    lines.append("</user_memories>")
    return "\n".join(lines)


_EXPLICIT_REMEMBER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:please\s+)?remember(?:\s+that|\s*:\s*)\s*(.+)$", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?save\s+(?:this|to\s+memory)\s*[:,-]?\s*(.+)$", re.IGNORECASE),
    re.compile(r"^(?:याद\s+रखना\s+कि|याद\s+रखो\s+कि|याद\s+रखना|याद\s+रखो)\s*[,:\-]?\s*(.+)$"),
    re.compile(r"^(?:yaad\s+rakhna\s+ki|yaad\s+rakho\s+ki|yaad\s+rakhna|yaad\s+rakho)\s*[,:\-]?\s*(.+)$", re.IGNORECASE),
    re.compile(r"^(?:लक्षात\s+ठेव\s+की|लक्षात\s+ठेवा\s+की|लक्षात\s+ठेव|लक्षात\s+ठेवा)\s*[,:\-]?\s*(.+)$"),
)

_FORGET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:please\s+)?(?:forget|delete\s+memory(?:\s+about)?|remove\s+memory(?:\s+about)?)\s+(?:my\s+|that\s+)?(.+)$", re.IGNORECASE),
    re.compile(r"^(?:भूल\s+जाओ|मिटा\s+दो)\s+(.+)$"),
    re.compile(r"^(?:विसरून\s+जा|काढून\s+टाक)\s+(.+)$"),
)

_UPDATE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:please\s+)?(?:change|update)\s+(?:my\s+)?(.+?)\s+(?:to|as)\s+(.+)$", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?(?:update|change)\s+(?:my\s+)?(.+)$", re.IGNORECASE),
)

_INFERRED_PATTERNS: tuple[tuple[re.Pattern[str], MemoryType], ...] = (
    (re.compile(r"^(?:my\s+current\s+project\s+is|i\s+am\s+working\s+on)\s+.+$", re.IGNORECASE), "project"),
    (re.compile(r"^(?:i\s+prefer|my\s+preferred)\s+.+$", re.IGNORECASE), "preference"),
    (re.compile(r"^always\s+(?:use|respond\s+in|speak)\s+.+$", re.IGNORECASE), "communication_preference"),
)


def _detect_language_tag(text: str, provided: str | None = None) -> str:
    if provided and provided not in ("auto", "unknown"):
        return provided
    if re.search(r"[\u0900-\u097F]", text):
        if any(w in text for w in ("आहे", "मला", "लक्षात", "आवडतात", "तुझं", "माझं", "उद्या")):
            return "mr-IN"
        return "hi-IN"
    if any(w in text.lower() for w in ("yaad", "mujhe", "pasand", "kal subah", "baje")):
        return "hi-IN"
    return "en-IN"


def _infer_memory_type(content: str) -> MemoryType:
    low = content.lower()
    if any(k in low for k in ("project", "resumematch", "app", "repo")):
        return "project"
    if any(k in low for k in ("marathi", "hindi", "language", "email", "speak", "reply")):
        return "communication_preference"
    if any(k in low for k in ("remind", "reminder", "morning", "evening", "आवडतात")):
        return "recurring_instruction"
    if any(k in low for k in ("prefer", "short", "detailed", "पसंद", "छोटे")):
        return "preference"
    if any(k in low for k in ("team", "deadline", "work", "office")):
        return "work_context"
    return "fact"


def _is_dismissed(norm_key: str, *, user_id: int) -> bool:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM agent_memory_dismissals WHERE user_id = ? AND normalized_key = ?",
            (uid, norm_key),
        ).fetchone()
    return row is not None


def _is_already_saved(memory_type: MemoryType, norm_key: str, *, user_id: int) -> bool:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT 1 FROM agent_memories
            WHERE user_id = ? AND memory_type = ? AND normalized_key = ? AND status = 'active'
            """,
            (uid, memory_type, norm_key),
        ).fetchone()
    return row is not None


def process_conversational_memory(
    instruction: str, language: str | None = None, *, user_id: int
) -> MemoryCaptureResult:
    """Detect explicit, edit, delete, or inferred memory intents in a user instruction."""
    uid = _require_valid_user_id(user_id)
    cleaned = " ".join(instruction.split())
    lang = _detect_language_tag(cleaned, language)

    # 1. Explicit remember requests
    for pattern in _EXPLICIT_REMEMBER_PATTERNS:
        match = pattern.match(cleaned)
        if match:
            content = match.group(1).strip().rstrip(".")
            if not content:
                return MemoryCaptureResult(
                    action="clarify",
                    message="What would you like me to remember?",
                )
            if contains_sensitive_secret(content):
                return MemoryCaptureResult(
                    action="rejected",
                    message="I cannot store passwords, API keys, or sensitive credentials in memory.",
                )
            mem_type = _infer_memory_type(content)
            saved = create_memory(
                MemoryCreate(
                    memory_type=mem_type,
                    content=content,
                    language=lang,
                    source="user_explicit",
                ),
                user_id=uid,
            )
            return MemoryCaptureResult(
                action="saved",
                message=f"Remembered ({mem_type}): {saved.content}",
                memory=saved,
            )

    # 2. Memory deletion ("Forget my ...")
    for pattern in _FORGET_PATTERNS:
        match = pattern.match(cleaned)
        if match:
            target = match.group(1).strip().rstrip(".")
            hits = search_memories(target, limit=5, user_id=uid)
            if not hits:
                return MemoryCaptureResult(
                    action="clarify",
                    message=f"I couldn't find a saved memory matching '{target}'. Which memory should I delete?",
                )
            if len(hits) > 1 and _tokenize(hits[0].content) & _tokenize(target) == _tokenize(hits[1].content) & _tokenize(target):
                options = "; ".join(f"#{h.id}: {h.content}" for h in hits[:3])
                return MemoryCaptureResult(
                    action="clarify",
                    message=f"Multiple memories match '{target}' ({options}). Please clarify which one to forget.",
                )
            chosen = hits[0]
            delete_memory(chosen.id, user_id=uid)
            return MemoryCaptureResult(
                action="deleted",
                message=f"Forgot memory #{chosen.id}: {chosen.content}",
                memory=chosen,
            )

    # 3. Memory correction ("Change my ... to ...")
    for pattern in _UPDATE_PATTERNS:
        match = pattern.match(cleaned)
        if match:
            if match.lastindex == 2:
                target_query = match.group(1).strip()
                new_value = match.group(2).strip().rstrip(".")
                if contains_sensitive_secret(new_value):
                    return MemoryCaptureResult(
                        action="rejected",
                        message="I cannot store passwords, API keys, or sensitive credentials in memory.",
                    )
                hits = search_memories(target_query, limit=5, user_id=uid)
                if not hits:
                    return MemoryCaptureResult(
                        action="clarify",
                        message=f"I couldn't find a saved memory for '{target_query}'. Could you clarify which memory to update?",
                    )
                if len(hits) > 1 and _tokenize(hits[0].content) & _tokenize(target_query) == _tokenize(hits[1].content) & _tokenize(target_query):
                    options = "; ".join(f"#{h.id}: {h.content}" for h in hits[:3])
                    return MemoryCaptureResult(
                        action="clarify",
                        message=f"Multiple memories match '{target_query}' ({options}). Please clarify which one to update.",
                    )
                chosen = hits[0]
                updated_content = f"{target_query}: {new_value}"
                updated = update_memory(
                    chosen.id,
                    MemoryUpdate(content=updated_content, language=lang),
                    user_id=uid,
                )
                return MemoryCaptureResult(
                    action="updated",
                    message=f"Updated memory #{chosen.id}: {updated.content if updated else updated_content}",
                    memory=updated,
                )
            return MemoryCaptureResult(
                action="clarify",
                message="Please specify the new value (e.g., 'Update my project name to ...').",
            )

    # 4. Inferred memory suggestions (never auto-saved)
    if not contains_sensitive_secret(cleaned):
        for pattern, inferred_type in _INFERRED_PATTERNS:
            if pattern.match(cleaned):
                norm_key = _derive_normalized_key(cleaned)
                if _is_already_saved(inferred_type, norm_key, user_id=uid) or _is_dismissed(norm_key, user_id=uid):
                    return MemoryCaptureResult(action="none", message="")
                candidate = MemoryCreate(
                    memory_type=inferred_type,
                    content=cleaned.rstrip("."),
                    normalized_key=norm_key,
                    language=lang,
                    source="user_confirmed",
                )
                return MemoryCaptureResult(
                    action="suggest_confirm",
                    message=f"Would you like me to remember: \"{candidate.content}\"?",
                    suggested_memory=candidate,
                    suggestion_key=norm_key,
                )

    return MemoryCaptureResult(action="none", message="")


def confirm_memory_suggestion(
    payload: MemoryCaptureConfirmRequest, *, user_id: int
) -> MemoryCaptureResult:
    """Save an inferred memory only after explicit user confirmation, or record dismissal."""
    uid = _require_valid_user_id(user_id)
    if not payload.accepted:
        key = payload.suggestion_key or (
            _derive_normalized_key(payload.memory.content) if payload.memory else None
        )
        if key:
            now = _utc_now_iso()
            with get_connection() as conn:
                existing_dismissal = conn.execute(
                    "SELECT 1 FROM agent_memory_dismissals WHERE user_id = ? AND normalized_key = ?",
                    (uid, key),
                ).fetchone()
                if existing_dismissal is not None:
                    conn.execute(
                        "UPDATE agent_memory_dismissals SET dismissed_at = ? WHERE user_id = ? AND normalized_key = ?",
                        (now, uid, key),
                    )
                else:
                    conn.execute(
                        "INSERT INTO agent_memory_dismissals (user_id, normalized_key, dismissed_at) VALUES (?, ?, ?)",
                        (uid, key, now),
                    )
        return MemoryCaptureResult(
            action="none",
            message="Okay, I won't remember that.",
        )

    if payload.memory is None:
        raise ValueError("memory payload is required when accepted is true.")
    if contains_sensitive_secret(payload.memory.content):
        return MemoryCaptureResult(
            action="rejected",
            message="I cannot store passwords, API keys, or sensitive credentials in memory.",
        )
    saved = create_memory(payload.memory, user_id=uid)
    return MemoryCaptureResult(
        action="saved",
        message=f"Saved to memory: {saved.content}",
        memory=saved,
    )
