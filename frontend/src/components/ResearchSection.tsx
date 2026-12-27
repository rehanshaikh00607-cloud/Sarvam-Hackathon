import { FormEvent, useEffect, useState } from "react";

type ResearchStatus = "completed" | "no_results" | "failed";
type ResearchSearchStatus = "succeeded" | "empty" | "failed";
type ResearchSynthesisStatus = "succeeded" | "skipped" | "failed";

interface ResearchSource {
  title: string | null;
  url: string;
  snippet: string;
  domain: string;
  published_date: string | null;
}

interface ResearchFinding {
  statement: string;
  source_urls: string[];
  is_conflicting: boolean;
}

interface ResearchRecord {
  id: number;
  query: string;
  summary: string | null;
  findings: ResearchFinding[];
  sources: ResearchSource[];
  conflicts: string | null;
  conclusion: string | null;
  status: ResearchStatus;
  error_message: string | null;
  created_at: string;
}

interface ResearchReceipt {
  execution_id: string;
  query: string;
  search_status: ResearchSearchStatus;
  source_count: number;
  synthesis_status: ResearchSynthesisStatus;
  research_record_id: number | null;
  error_message: string | null;
  executed_at: string;
}

interface ResearchExecuteResponse {
  record: ResearchRecord;
  receipt: ResearchReceipt;
}

const EXAMPLE_QUERIES = [
  "Compare FastAPI and Flask for Python APIs",
  "SQLite WAL mode concurrency best practices",
  "Latest Python 3.15 performance improvements",
];

function extractApiError(errorBody: unknown, fallback: string): string {
  if (!errorBody || typeof errorBody !== "object") return fallback;
  const detail = (errorBody as { detail?: unknown }).detail;
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: unknown };
    if (typeof first?.msg === "string" && first.msg) return first.msg;
  }
  return fallback;
}

function formatTimestamp(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  return date.toLocaleString();
}

function isSafeHttpUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

export default function ResearchSection() {
  const [query, setQuery] = useState("");
  const [isResearching, setIsResearching] = useState(false);
  const [researchError, setResearchError] = useState<string | null>(null);
  const [activeResult, setActiveResult] = useState<ResearchRecord | null>(null);

  const [history, setHistory] = useState<ResearchRecord[]>([]);
  const [receipts, setReceipts] = useState<ResearchReceipt[]>([]);
  const [loadingInitial, setLoadingInitial] = useState(true);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [pendingActionIds, setPendingActionIds] = useState<
    Record<number, "opening" | "deleting">
  >({});

  async function refreshReceipts() {
    try {
      const res = await fetch("/api/research/receipts");
      if (res.ok) {
        setReceipts(await res.json());
      }
    } catch {
      // Ignore secondary refresh errors.
    }
  }

  useEffect(() => {
    let isMounted = true;

    async function loadInitialData() {
      try {
        const [historyRes, receiptsRes] = await Promise.all([
          fetch("/api/research/history"),
          fetch("/api/research/receipts"),
        ]);
        if (!historyRes.ok) {
          throw new Error(`HTTP ${historyRes.status}`);
        }
        const historyData: ResearchRecord[] = await historyRes.json();
        const receiptsData: ResearchReceipt[] = receiptsRes.ok
          ? await receiptsRes.json()
          : [];
        if (isMounted) {
          setHistory(historyData);
          setReceipts(receiptsData);
          setHistoryError(null);
        }
      } catch (err) {
        if (isMounted) {
          setHistoryError(
            err instanceof Error && err.message
              ? err.message
              : "Unable to load research history."
          );
        }
      } finally {
        if (isMounted) {
          setLoadingInitial(false);
        }
      }
    }

    loadInitialData();
    return () => {
      isMounted = false;
    };
  }, []);

  async function handleResearchSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isResearching) return;

    const trimmed = query.trim();
    if (!trimmed) {
      setResearchError("Please enter a research query.");
      return;
    }

    setIsResearching(true);
    setResearchError(null);

    try {
      const response = await fetch("/api/research", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: trimmed, max_results: 5 }),
      });

      if (!response.ok) {
        let detail = `Research request failed (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback status message.
        }
        if (response.status === 503 && !detail.includes("SARVAM_API_KEY")) {
          detail =
            "Sarvam AI is not configured. Set SARVAM_API_KEY in backend .env.";
        }
        throw new Error(detail);
      }

      const data: ResearchExecuteResponse = await response.json();
      setActiveResult(data.record);
      setHistory((prev) => [
        data.record,
        ...prev.filter((item) => item.id !== data.record.id),
      ]);
      setReceipts((prev) => [
        data.receipt,
        ...prev.filter(
          (item) => item.execution_id !== data.receipt.execution_id
        ),
      ]);
    } catch (err) {
      setResearchError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to complete web research."
      );
      await refreshReceipts();
    } finally {
      setIsResearching(false);
    }
  }

  async function handleOpenRecord(recordId: number) {
    if (pendingActionIds[recordId]) return;

    setPendingActionIds((prev) => ({ ...prev, [recordId]: "opening" }));
    setHistoryError(null);

    try {
      const response = await fetch(`/api/research/${recordId}`);
      if (!response.ok) {
        let detail = `Failed to load research record (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback status message.
        }
        throw new Error(detail);
      }

      const record: ResearchRecord = await response.json();
      setActiveResult(record);
    } catch (err) {
      setHistoryError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to open research record."
      );
    } finally {
      setPendingActionIds((prev) => {
        const next = { ...prev };
        delete next[recordId];
        return next;
      });
    }
  }

  async function handleDeleteRecord(recordId: number) {
    if (pendingActionIds[recordId]) return;

    setPendingActionIds((prev) => ({ ...prev, [recordId]: "deleting" }));
    setHistoryError(null);

    try {
      const response = await fetch(`/api/research/${recordId}`, {
        method: "DELETE",
      });
      if (!response.ok) {
        let detail = `Failed to delete research record (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback status message.
        }
        throw new Error(detail);
      }

      setHistory((prev) => prev.filter((item) => item.id !== recordId));
      if (confirmDeleteId === recordId) setConfirmDeleteId(null);
      if (activeResult?.id === recordId) setActiveResult(null);
    } catch (err) {
      setHistoryError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to delete research record."
      );
    } finally {
      setPendingActionIds((prev) => {
        const next = { ...prev };
        delete next[recordId];
        return next;
      });
    }
  }

  return (
    <section
      id="research-section"
      className="saved-tasks-section"
      aria-label="Web research"
    >
      <div className="saved-tasks-header">
        <div className="docs-header-left">
          <h2 className="plan-title">Web Research</h2>
          <span className="saved-count">{history.length} saved</span>
        </div>
      </div>

      <p className="welcome research-intro">
        Search the web for evidence-based answers synthesized by Sarvam 105B
        with verifiable source links.
      </p>

      <form onSubmit={handleResearchSubmit} noValidate>
        <label className="field" htmlFor="research-query">
          <span className="field-label">Research query</span>
          <textarea
            id="research-query"
            name="query"
            className="field-input field-textarea"
            rows={3}
            placeholder="Ask a research question or topic to investigate..."
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              if (researchError) setResearchError(null);
            }}
            disabled={isResearching}
          />
        </label>

        <div className="research-suggestions" aria-label="Example queries">
          {EXAMPLE_QUERIES.map((example) => (
            <button
              key={example}
              type="button"
              className="suggestion-chip"
              onClick={() => {
                setQuery(example);
                if (researchError) setResearchError(null);
              }}
              disabled={isResearching}
            >
              {example}
            </button>
          ))}
        </div>

        <div className="saved-task-actions">
          <button
            type="submit"
            className="submit-button"
            disabled={isResearching}
          >
            {isResearching ? "Researching..." : "Research"}
          </button>
        </div>
      </form>

      {isResearching && (
        <div className="loading-banner" role="status" aria-live="polite">
          <span className="spinner" aria-hidden="true" />
          <span>
            Searching web sources and synthesizing findings with Sarvam 105B...
          </span>
        </div>
      )}

      {researchError && (
        <div className="error-banner" role="alert">
          <strong>Research error:</strong> {researchError}
        </div>
      )}

      {activeResult && !isResearching && (
        <article className="research-result-panel" aria-label="Research result">
          <div className="saved-task-header-row">
            <div className="saved-task-top">
              <span className="doc-id">#{activeResult.id}</span>
              <h3 className="step-title">{activeResult.query}</h3>
            </div>
            <span
              className={`badge ${
                activeResult.status === "completed"
                  ? "badge-status-completed"
                  : activeResult.status === "no_results"
                    ? "badge-status-pending"
                    : "badge-receipt-failed"
              }`}
            >
              {activeResult.status}
            </span>
          </div>

          <p className="doc-timestamp">
            Sources: <strong>{activeResult.sources.length}</strong> ·{" "}
            {formatTimestamp(activeResult.created_at)}
          </p>

          {activeResult.summary && (
            <div className="research-block">
              <h4 className="research-subheading">Summary</h4>
              <p className="plan-summary research-summary">
                {activeResult.summary}
              </p>
            </div>
          )}

          {activeResult.findings.length > 0 && (
            <div className="research-block">
              <h4 className="research-subheading">Key Findings</h4>
              <ul className="research-findings-list">
                {activeResult.findings.map((finding, idx) => (
                  <li key={`${idx}-${finding.statement.slice(0, 24)}`} className="research-finding-item">
                    <div className="saved-task-header-row">
                      <p className="step-description">{finding.statement}</p>
                      {finding.is_conflicting && (
                        <span className="badge badge-approval-required">
                          Conflicting
                        </span>
                      )}
                    </div>
                    {finding.source_urls.length > 0 ? (
                      <div className="research-citations">
                        {finding.source_urls.map((url, urlIdx) =>
                          isSafeHttpUrl(url) ? (
                            <a
                              key={`${urlIdx}-${url}`}
                              href={url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="citation-link"
                            >
                              {url}
                            </a>
                          ) : (
                            <span key={`${urlIdx}-${url}`} className="citation-text">
                              {url}
                            </span>
                          )
                        )}
                      </div>
                    ) : (
                      <div className="research-citations">
                        <span className="badge badge-approval-required">
                          Unverified — no source citation
                        </span>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {activeResult.conflicts && (
            <div className="research-block">
              <h4 className="research-subheading">Conflicting Evidence</h4>
              <p className="step-description">{activeResult.conflicts}</p>
            </div>
          )}

          {activeResult.conclusion && (
            <div className="research-block">
              <h4 className="research-subheading">Conclusion</h4>
              <p className="step-description">{activeResult.conclusion}</p>
            </div>
          )}

          <div className="research-block">
            <h4 className="research-subheading">
              Sources ({activeResult.sources.length})
            </h4>
            {activeResult.sources.length === 0 ? (
              <p className="saved-empty">
                No external sources were returned for this query.
              </p>
            ) : (
              <ul className="saved-tasks-list">
                {activeResult.sources.map((src) => (
                  <li key={src.url} className="research-source-card">
                    <div className="saved-task-header-row">
                      <strong className="research-source-title">
                        {src.title ?? src.domain}
                      </strong>
                      <span className="badge badge-tool">{src.domain}</span>
                    </div>
                    {src.published_date && (
                      <p className="doc-timestamp">
                        Published: {src.published_date}
                      </p>
                    )}
                    {src.snippet && (
                      <p className="step-description">{src.snippet}</p>
                    )}
                    {isSafeHttpUrl(src.url) ? (
                      <a
                        href={src.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="source-url-link"
                      >
                        {src.url}
                      </a>
                    ) : (
                      <span className="citation-text">{src.url}</span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </article>
      )}

      <div className="doc-receipts-section">
        <div className="saved-tasks-header">
          <h3 className="doc-receipts-title">Research History</h3>
          <span className="saved-count">{history.length} saved</span>
        </div>

        {loadingInitial && (
          <p className="saved-empty">Loading research history from SQLite...</p>
        )}

        {historyError && (
          <div className="error-banner" role="alert">
            <strong>Research history error:</strong> {historyError}
          </div>
        )}

        {!loadingInitial && history.length === 0 && (
          <div className="empty-state-card">
            <p className="empty-state-title">Start your first AI research</p>
            <p className="empty-state-desc">
              Enter a question above to run web research and synthesize cited findings.
            </p>
          </div>
        )}

        {!loadingInitial && history.length > 0 && (
          <ul className="saved-tasks-list">
            {history.map((item) => {
              const pendingAction = pendingActionIds[item.id];
              const isBusy = Boolean(pendingAction);
              const isConfirmingDelete = confirmDeleteId === item.id;

              return (
                <li key={item.id} className="doc-card">
                  <div className="saved-task-header-row">
                    <div className="saved-task-top">
                      <span className="doc-id">#{item.id}</span>
                      <h4 className="step-title">{item.query}</h4>
                    </div>
                    <span
                      className={`badge ${
                        item.status === "completed"
                          ? "badge-status-completed"
                          : item.status === "no_results"
                            ? "badge-status-pending"
                            : "badge-receipt-failed"
                      }`}
                    >
                      {item.status}
                    </span>
                  </div>

                  <p className="doc-timestamp">
                    Sources: {item.sources.length} ·{" "}
                    {formatTimestamp(item.created_at)}
                  </p>

                  {item.summary && (
                    <p className="step-description">{item.summary}</p>
                  )}

                  <div className="saved-task-actions">
                    <button
                      type="button"
                      className="view-button"
                      onClick={() => handleOpenRecord(item.id)}
                      disabled={isBusy}
                    >
                      {pendingAction === "opening" ? "Opening..." : "Open"}
                    </button>

                    {!isConfirmingDelete ? (
                      <button
                        type="button"
                        className="delete-button"
                        onClick={() => setConfirmDeleteId(item.id)}
                        disabled={isBusy}
                      >
                        Delete
                      </button>
                    ) : (
                      <div className="delete-confirm">
                        <span className="delete-confirm-text">
                          Delete this research record?
                        </span>
                        <button
                          type="button"
                          className="delete-confirm-yes"
                          onClick={() => handleDeleteRecord(item.id)}
                          disabled={isBusy}
                        >
                          {pendingAction === "deleting"
                            ? "Deleting..."
                            : "Yes, delete"}
                        </button>
                        <button
                          type="button"
                          className="delete-confirm-cancel"
                          onClick={() => setConfirmDeleteId(null)}
                          disabled={isBusy}
                        >
                          Cancel
                        </button>
                      </div>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {receipts.length > 0 && (
        <div className="doc-receipts-section">
          <div className="saved-tasks-header">
            <h3 className="doc-receipts-title">Research Execution Receipts</h3>
            <span className="saved-count">{receipts.length} recorded</span>
          </div>
          <ul className="saved-tasks-list">
            {receipts.map((receipt) => {
              const receiptClass =
                receipt.search_status === "failed" ||
                receipt.synthesis_status === "failed"
                  ? "doc-receipt-failed"
                  : receipt.search_status === "succeeded" &&
                      receipt.synthesis_status === "succeeded"
                    ? "doc-receipt-saved"
                    : "doc-receipt-pending";

              return (
                <li
                  key={receipt.execution_id}
                  className={`doc-receipt-card ${receiptClass}`}
                >
                  <div className="saved-task-header-row">
                    <span className="doc-receipt-id">
                      Exec: {receipt.execution_id}
                    </span>
                    <div className="step-badges">
                      <span
                        className={`badge ${
                          receipt.search_status === "succeeded"
                            ? "badge-status-completed"
                            : receipt.search_status === "empty"
                              ? "badge-status-pending"
                              : "badge-receipt-failed"
                        }`}
                      >
                        Search: {receipt.search_status}
                      </span>
                      <span
                        className={`badge ${
                          receipt.synthesis_status === "succeeded"
                            ? "badge-status-completed"
                            : receipt.synthesis_status === "skipped"
                              ? "badge-status-pending"
                              : "badge-receipt-failed"
                        }`}
                      >
                        Synthesis: {receipt.synthesis_status}
                      </span>
                    </div>
                  </div>

                  <dl className="receipt-details doc-receipt-meta">
                    <div>
                      <dt>Query</dt>
                      <dd>{receipt.query}</dd>
                    </div>
                    <div>
                      <dt>Sources Retrieved</dt>
                      <dd>{receipt.source_count}</dd>
                    </div>
                    <div>
                      <dt>Research Record ID</dt>
                      <dd>
                        {receipt.research_record_id !== null
                          ? `#${receipt.research_record_id}`
                          : "None"}
                      </dd>
                    </div>
                    <div>
                      <dt>Timestamp</dt>
                      <dd>{formatTimestamp(receipt.executed_at)}</dd>
                    </div>
                  </dl>

                  {receipt.error_message && (
                    <div className="step-error" role="alert">
                      {receipt.error_message}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </section>
  );
}
