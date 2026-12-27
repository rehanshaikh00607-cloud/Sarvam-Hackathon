from datetime import datetime, timezone
import json
import os
import sqlite3
from typing import Protocol
from urllib.parse import urlparse
import uuid

import httpx

from backend.app.db import get_connection
from backend.app.schemas import (
    ResearchExecuteResponse,
    ResearchFinding,
    ResearchReceiptResponse,
    ResearchRecordResponse,
    ResearchSearchStatus,
    ResearchSource,
    ResearchSynthesisStatus,
)
from backend.app.services.sarvam_service import (
    SarvamConfigurationError,
    SarvamUpstreamError,
    _load_root_dotenv,
    synthesize_research,
)

MANAGED_AGENTS_BASE_URL = "https://chat.sarvamclaw.sarvam.ai"
MANAGED_AGENT_NAME = "doit-ai-web-search"
SEARCH_TIMEOUT_SECONDS = 60.0

_cached_agent_id: str | None = None


class SearchServiceError(Exception):
    """Base error for web search provider failures."""


class SearchConfigurationError(SearchServiceError):
    """Raised when SARVAM_API_KEY is missing for Managed Agents web search."""


class SearchProviderError(SearchServiceError):
    """Raised when Sarvam Managed Agents times out, rate-limits, or fails."""


class SearchProvider(Protocol):
    """Replaceable interface for web search providers."""

    def search(self, query: str, max_results: int = 5) -> list[ResearchSource]:
        """Execute a web search and return normalized ResearchSource items."""
        ...


class SarvamManagedAgentsSearchProvider:
    """Web search provider backed by Sarvam Managed Agents built-in web_search."""

    def __init__(self, api_key: str | None = None) -> None:
        self._explicit_api_key = api_key

    def _get_api_key(self) -> str:
        if self._explicit_api_key:
            return self._explicit_api_key.strip()
        _load_root_dotenv()
        api_key = os.environ.get("SARVAM_API_KEY", "").strip()
        if not api_key:
            raise SearchConfigurationError(
                "SARVAM_API_KEY is not configured in .env."
            )
        return api_key

    def _headers(self, api_key: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {api_key}",
            "X-Panja-Origin": "managed_agents",
            "Content-Type": "application/json",
        }

    def _ensure_agent_deployed(
        self, client: httpx.Client
    ) -> str:
        """Idempotently find or create+deploy the reusable web_search agent."""
        global _cached_agent_id
        if _cached_agent_id:
            return _cached_agent_id

        list_resp = client.get("/v2/agents")
        if list_resp.status_code == 429:
            raise SearchProviderError("Sarvam Managed Agents rate limit exceeded.")
        if list_resp.status_code >= 400:
            raise SearchProviderError(
                f"Sarvam Managed Agents returned HTTP {list_resp.status_code}."
            )

        agents_data = list_resp.json().get("data", [])
        existing = next(
            (
                item
                for item in agents_data
                if isinstance(item, dict) and item.get("name") == MANAGED_AGENT_NAME
            ),
            None,
        )

        if existing is not None:
            agent_id = str(existing["id"])
            if existing.get("deployState") != "deployed":
                ver_resp = client.post(
                    f"/v2/agents/{agent_id}/versions", json={"label": "v1"}
                )
                if ver_resp.status_code >= 400 and ver_resp.status_code != 409:
                    raise SearchProviderError(
                        f"Failed to version Managed Agent (HTTP {ver_resp.status_code})."
                    )
                dep_resp = client.post(
                    f"/v2/agents/{agent_id}/deploy", json={"version": 1}
                )
                if dep_resp.status_code >= 400:
                    raise SearchProviderError(
                        f"Failed to deploy Managed Agent (HTTP {dep_resp.status_code})."
                    )
            _cached_agent_id = agent_id
            return agent_id

        create_resp = client.post(
            "/v2/agents",
            json={
                "name": MANAGED_AGENT_NAME,
                "instructions": (
                    "Use the built-in web_search tool to search the internet for "
                    "the user's query and return factual results with source URLs."
                ),
                "settings": {
                    "version": 1,
                    "model": "sarvam-105b",
                    "builtin_tools": {
                        "web_search": True,
                        "sandbox": False,
                        "code_mode": False,
                        "todo": False,
                        "schedules": False,
                        "clarify": False,
                        "subagents": False,
                    },
                },
            },
        )
        if create_resp.status_code >= 400:
            raise SearchProviderError(
                f"Failed to create Managed Agent (HTTP {create_resp.status_code})."
            )
        agent_id = str(create_resp.json()["id"])

        ver_resp = client.post(
            f"/v2/agents/{agent_id}/versions", json={"label": "v1"}
        )
        if ver_resp.status_code >= 400:
            raise SearchProviderError(
                f"Failed to save Managed Agent version (HTTP {ver_resp.status_code})."
            )

        dep_resp = client.post(
            f"/v2/agents/{agent_id}/deploy", json={"version": 1}
        )
        if dep_resp.status_code >= 400:
            raise SearchProviderError(
                f"Failed to deploy Managed Agent (HTTP {dep_resp.status_code})."
            )

        _cached_agent_id = agent_id
        return agent_id

    @staticmethod
    def _parse_sse_sources(
        sse_text: str, max_results: int
    ) -> list[ResearchSource]:
        """Extract normalized ResearchSource items from Managed Agents SSE output."""
        sources: list[ResearchSource] = []
        seen_urls: set[str] = set()

        for raw_line in sse_text.splitlines():
            line = raw_line.strip()
            if not line.startswith("data:"):
                continue
            payload_str = line[5:].strip()
            if not payload_str or payload_str == "[DONE]":
                continue
            try:
                event = json.loads(payload_str)
            except ValueError:
                continue

            if not isinstance(event, dict):
                continue
            if event.get("type") != "tool-output-available":
                continue

            output = event.get("output")
            if not isinstance(output, dict):
                continue
            raw_results = output.get("results")
            if not isinstance(raw_results, list):
                continue

            for item in raw_results:
                if len(sources) >= max_results:
                    break
                if not isinstance(item, dict):
                    continue
                raw_url = str(item.get("url") or "").strip()
                parsed_url = urlparse(raw_url)
                if (
                    parsed_url.scheme not in ("http", "https")
                    or not parsed_url.netloc
                    or raw_url in seen_urls
                ):
                    continue
                seen_urls.add(raw_url)

                raw_title = item.get("title")
                title = (
                    str(raw_title).strip()
                    if isinstance(raw_title, str) and raw_title.strip()
                    else None
                )

                highlights = item.get("highlights")
                if isinstance(highlights, list):
                    snippet_text = "\n".join(
                        str(h).strip() for h in highlights if isinstance(h, str) and h.strip()
                    )
                elif isinstance(item.get("content"), str):
                    snippet_text = str(item["content"]).strip()
                else:
                    snippet_text = ""

                raw_date = item.get("published_date") or item.get("publishedDate")
                published_date = (
                    str(raw_date).strip()
                    if isinstance(raw_date, str) and raw_date.strip()
                    else None
                )

                sources.append(
                    ResearchSource(
                        title=title,
                        url=raw_url,
                        snippet=snippet_text[:1500],
                        domain=parsed_url.netloc,
                        published_date=published_date,
                    )
                )
        return sources

    def search(self, query: str, max_results: int = 5) -> list[ResearchSource]:
        """Run a Sarvam Managed Agents turn with web_search and extract sources."""
        api_key = self._get_api_key()
        try:
            with httpx.Client(
                base_url=MANAGED_AGENTS_BASE_URL,
                headers=self._headers(api_key),
                timeout=SEARCH_TIMEOUT_SECONDS,
            ) as client:
                agent_id = self._ensure_agent_deployed(client)

                conv_resp = client.post(
                    "/v1/conversations", json={"agentId": agent_id}
                )
                if conv_resp.status_code == 429:
                    raise SearchProviderError(
                        "Sarvam Managed Agents rate limit exceeded."
                    )
                if conv_resp.status_code >= 400:
                    raise SearchProviderError(
                        f"Failed to start Managed Agent session (HTTP {conv_resp.status_code})."
                    )
                conv_id = str(conv_resp.json()["id"])

                turn_resp = client.post(
                    "/v1/responses",
                    json={
                        "id": conv_id,
                        "message": {
                            "id": str(uuid.uuid4()),
                            "role": "user",
                            "parts": [
                                {
                                    "type": "text",
                                    "text": (
                                        f"Use the web_search tool (num_results={max_results}) "
                                        f"to search for: {query}"
                                    ),
                                }
                            ],
                        },
                    },
                )
                if turn_resp.status_code == 429:
                    raise SearchProviderError(
                        "Sarvam Managed Agents rate limit exceeded."
                    )
                if turn_resp.status_code >= 400:
                    raise SearchProviderError(
                        f"Sarvam Managed Agents returned HTTP {turn_resp.status_code}."
                    )
                sse_text = turn_resp.text
        except SearchProviderError:
            raise
        except httpx.TimeoutException as exc:
            raise SearchProviderError("Sarvam web search request timed out.") from exc
        except httpx.HTTPError as exc:
            raise SearchProviderError(
                "Failed to communicate with Sarvam Managed Agents."
            ) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise SearchProviderError(
                "Sarvam Managed Agents returned an unexpected payload."
            ) from exc

        return self._parse_sse_sources(sse_text, max_results=max_results)


def get_search_provider() -> SearchProvider:
    """Return the configured Sarvam Managed Agents search provider."""
    return SarvamManagedAgentsSearchProvider()


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _row_to_record(row: sqlite3.Row) -> ResearchRecordResponse:
    """Convert a SQLite row into a ResearchRecordResponse."""
    findings_data = json.loads(row["findings_json"])
    sources_data = json.loads(row["sources_json"])
    return ResearchRecordResponse(
        id=row["id"],
        query=row["query"],
        summary=row["summary"],
        findings=[ResearchFinding.model_validate(f) for f in findings_data],
        sources=[ResearchSource.model_validate(s) for s in sources_data],
        conflicts=row["conflicts"],
        conclusion=row["conclusion"],
        status=row["status"],
        error_message=row["error_message"],
        created_at=row["created_at"],
    )


def _row_to_receipt(row: sqlite3.Row) -> ResearchReceiptResponse:
    """Convert a SQLite row into a ResearchReceiptResponse."""
    return ResearchReceiptResponse(
        execution_id=row["execution_id"],
        query=row["query"],
        search_status=row["search_status"],
        source_count=row["source_count"],
        synthesis_status=row["synthesis_status"],
        research_record_id=row["research_record_id"],
        error_message=row["error_message"],
        executed_at=row["executed_at"],
    )


def _require_valid_user_id(user_id: int) -> int:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("Valid positive user_id is required.")
    return user_id


def _save_failed_receipt(
    *,
    user_id: int,
    query: str,
    search_status: ResearchSearchStatus,
    source_count: int,
    synthesis_status: ResearchSynthesisStatus,
    error_message: str,
) -> ResearchReceiptResponse:
    """Persist a failed research execution receipt owned by user_id."""
    uid = _require_valid_user_id(user_id)
    execution_id = str(uuid.uuid4())
    executed_at = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO research_execution_receipts (
                execution_id,
                user_id,
                query,
                search_status,
                source_count,
                synthesis_status,
                research_record_id,
                error_message,
                executed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)
            """,
            (
                execution_id,
                uid,
                query,
                search_status,
                source_count,
                synthesis_status,
                error_message,
                executed_at,
            ),
        )
        row = conn.execute(
            "SELECT * FROM research_execution_receipts WHERE execution_id = ? AND user_id = ?",
            (execution_id, uid),
        ).fetchone()
    return _row_to_receipt(row)


def execute_research(
    query: str,
    max_results: int = 5,
    provider: SearchProvider | None = None,
    *,
    user_id: int,
) -> ResearchExecuteResponse:
    """Run web search, synthesize retrieved sources with Sarvam, and persist record + receipt."""
    uid = _require_valid_user_id(user_id)
    normalized_query = " ".join(query.split())
    active_provider = provider or get_search_provider()

    try:
        sources = active_provider.search(normalized_query, max_results=max_results)
    except SearchConfigurationError as exc:
        _save_failed_receipt(
            user_id=uid,
            query=normalized_query,
            search_status="failed",
            source_count=0,
            synthesis_status="skipped",
            error_message=str(exc),
        )
        raise
    except SearchProviderError as exc:
        _save_failed_receipt(
            user_id=uid,
            query=normalized_query,
            search_status="failed",
            source_count=0,
            synthesis_status="skipped",
            error_message=str(exc),
        )
        raise

    if not sources:
        now = _utc_now_iso()
        execution_id = str(uuid.uuid4())
        with get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO research_records (
                    user_id, query, summary, findings_json, sources_json,
                    conflicts, conclusion, status, error_message, created_at
                )
                VALUES (?, ?, ?, ?, ?, NULL, NULL, ?, NULL, ?)
                """,
                (
                    uid,
                    normalized_query,
                    "No web search results were found for this query.",
                    "[]",
                    "[]",
                    "no_results",
                    now,
                ),
            )
            record_id = cursor.lastrowid
            conn.execute(
                """
                INSERT INTO research_execution_receipts (
                    execution_id, user_id, query, search_status, source_count,
                    synthesis_status, research_record_id, error_message, executed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    execution_id,
                    uid,
                    normalized_query,
                    "empty",
                    0,
                    "skipped",
                    record_id,
                    now,
                ),
            )
            record_row = conn.execute(
                "SELECT * FROM research_records WHERE id = ? AND user_id = ?",
                (record_id, uid),
            ).fetchone()
            receipt_row = conn.execute(
                "SELECT * FROM research_execution_receipts WHERE execution_id = ? AND user_id = ?",
                (execution_id, uid),
            ).fetchone()
        return ResearchExecuteResponse(
            record=_row_to_record(record_row),
            receipt=_row_to_receipt(receipt_row),
        )

    try:
        synthesis = synthesize_research(normalized_query, sources)
    except (SarvamConfigurationError, SarvamUpstreamError) as exc:
        _save_failed_receipt(
            user_id=uid,
            query=normalized_query,
            search_status="succeeded",
            source_count=len(sources),
            synthesis_status="failed",
            error_message=str(exc),
        )
        raise

    now = _utc_now_iso()
    execution_id = str(uuid.uuid4())
    findings_json = json.dumps([f.model_dump() for f in synthesis.findings])
    sources_json = json.dumps([s.model_dump() for s in sources])

    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO research_records (
                user_id, query, summary, findings_json, sources_json,
                conflicts, conclusion, status, error_message, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
            """,
            (
                uid,
                normalized_query,
                synthesis.summary,
                findings_json,
                sources_json,
                synthesis.conflicts,
                synthesis.conclusion,
                "completed",
                now,
            ),
        )
        record_id = cursor.lastrowid
        conn.execute(
            """
            INSERT INTO research_execution_receipts (
                execution_id, user_id, query, search_status, source_count,
                synthesis_status, research_record_id, error_message, executed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)
            """,
            (
                execution_id,
                uid,
                normalized_query,
                "succeeded",
                len(sources),
                "succeeded",
                record_id,
                now,
            ),
        )
        record_row = conn.execute(
            "SELECT * FROM research_records WHERE id = ? AND user_id = ?",
            (record_id, uid),
        ).fetchone()
        receipt_row = conn.execute(
            "SELECT * FROM research_execution_receipts WHERE execution_id = ? AND user_id = ?",
            (execution_id, uid),
        ).fetchone()

    return ResearchExecuteResponse(
        record=_row_to_record(record_row),
        receipt=_row_to_receipt(receipt_row),
    )


def list_research_records(*, user_id: int) -> list[ResearchRecordResponse]:
    """Return all saved research records owned by user_id ordered newest first."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM research_records WHERE user_id = ? ORDER BY id DESC",
            (uid,),
        ).fetchall()
    return [_row_to_record(row) for row in rows]


def get_research_record(research_id: int, *, user_id: int) -> ResearchRecordResponse | None:
    """Return a single research record owned by user_id, or None if not found."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM research_records WHERE id = ? AND user_id = ?",
            (research_id, uid),
        ).fetchone()
    return _row_to_record(row) if row is not None else None


def delete_research_record(research_id: int, *, user_id: int) -> bool:
    """Delete a research record owned by user_id. Returns True if a row was deleted."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM research_records WHERE id = ? AND user_id = ?",
            (research_id, uid),
        )
    return cursor.rowcount > 0


def list_research_receipts(*, user_id: int) -> list[ResearchReceiptResponse]:
    """Return all research execution receipts owned by user_id ordered newest first."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM research_execution_receipts WHERE user_id = ? ORDER BY executed_at DESC",
            (uid,),
        ).fetchall()
    return [_row_to_receipt(row) for row in rows]
