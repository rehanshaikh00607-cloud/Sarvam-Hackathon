import { useEffect, useState } from "react";
import {
  Activity,
  ArrowUpRight,
  Calendar,
  FileText,
  History,
  Mail,
  RefreshCw,
  Search,
} from "lucide-react";

interface WorkflowStepSummary {
  id: number;
  tool_name: string;
  status: string;
}

interface WorkflowSummary {
  id: number;
  user_instruction: string;
  goal: string;
  status: string;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  steps: WorkflowStepSummary[];
}

interface ReceiptItem {
  key: string;
  domain: "documents" | "email" | "research" | "calendar";
  action: string;
  status: string;
  summary: string;
  created_at: string;
}

function formatDate(value: string): string {
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString();
}

export function RecentExecutionsView({
  onOpenWorkflow,
}: {
  onOpenWorkflow: (workflowId: number) => void;
}) {
  const [workflows, setWorkflows] = useState<WorkflowSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  async function loadWorkflows() {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/workflows?limit=30");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: WorkflowSummary[] = await res.json();
      setWorkflows(data);
    } catch {
      setError("Could not load recent workflows.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadWorkflows();
  }, []);

  return (
    <section className="workspace-section" aria-label="Recent Executions">
      <div className="workspace-section-header">
        <div>
          <h1 className="workspace-page-title">Recent Executions</h1>
          <p className="workspace-page-subtitle">
            Review persisted multi-step workflows and resume or inspect their progress.
          </p>
        </div>
        <button
          type="button"
          className="edit-button btn-with-icon"
          onClick={() => void loadWorkflows()}
          disabled={loading}
        >
          <RefreshCw size={15} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="error-box" role="alert">
          {error}
        </div>
      )}

      {loading ? (
        <p className="empty-state">Loading recent executions...</p>
      ) : workflows.length === 0 ? (
        <div className="empty-state-card">
          <Activity size={24} className="empty-state-icon" />
          <p className="empty-state-title">No workflows executed yet</p>
          <p className="empty-state-desc">
            Start a multi-step request from New Chat to see persisted workflow runs here.
          </p>
        </div>
      ) : (
        <ul className="saved-tasks-list">
          {workflows.map((wf) => {
            const completedSteps = wf.steps.filter(
              (s) => s.status === "completed"
            ).length;
            return (
              <li key={wf.id} className="saved-task-item">
                <div className="saved-task-header-row">
                  <div>
                    <h3 className="saved-task-title">
                      #{wf.id} — {wf.goal}
                    </h3>
                    <p className="saved-task-desc">{wf.user_instruction}</p>
                  </div>
                  <span
                    className={`badge wf-status-badge wf-status-${wf.status}`}
                  >
                    {wf.status.replace(/_/g, " ")}
                  </span>
                </div>

                <div className="saved-task-meta">
                  <span>
                    Steps: {completedSteps}/{wf.steps.length} completed
                  </span>
                  <span>Created: {formatDate(wf.created_at)}</span>
                </div>

                <div className="saved-task-actions">
                  <button
                    type="button"
                    className="edit-button btn-with-icon"
                    onClick={() => onOpenWorkflow(wf.id)}
                  >
                    Open in Chat
                    <ArrowUpRight size={14} />
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

export function ActivityHistoryView() {
  const [receipts, setReceipts] = useState<ReceiptItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<
    "all" | "documents" | "email" | "research" | "calendar"
  >("all");

  async function loadReceipts() {
    setLoading(true);
    setError(null);
    try {
      const [docRes, emailRes, resRes, calRes] = await Promise.all([
        fetch("/api/documents/receipts"),
        fetch("/api/emails/receipts"),
        fetch("/api/research/receipts"),
        fetch("/api/calendar/receipts"),
      ]);

      const merged: ReceiptItem[] = [];
      if (docRes.ok) {
        const docs = await docRes.json();
        for (const r of docs) {
          merged.push({
            key: `doc-${r.id}`,
            domain: "documents",
            action: r.action || "document",
            status: r.status || "unknown",
            summary: r.message || r.title || `Document #${r.document_id ?? r.id}`,
            created_at: r.created_at,
          });
        }
      }
      if (emailRes.ok) {
        const emails = await emailRes.json();
        for (const r of emails) {
          merged.push({
            key: `email-${r.id}`,
            domain: "email",
            action: r.action || "email",
            status: r.status || "unknown",
            summary: r.message || r.subject || `Email Draft #${r.draft_id ?? r.id}`,
            created_at: r.created_at,
          });
        }
      }
      if (resRes.ok) {
        const research = await resRes.json();
        for (const r of research) {
          merged.push({
            key: `research-${r.id}`,
            domain: "research",
            action: r.action || "research",
            status: r.status || "unknown",
            summary: r.message || r.query || `Research #${r.research_id ?? r.id}`,
            created_at: r.created_at,
          });
        }
      }
      if (calRes.ok) {
        const cal = await calRes.json();
        for (const r of cal) {
          merged.push({
            key: `calendar-${r.id}`,
            domain: "calendar",
            action: r.action || "calendar",
            status: r.status || "unknown",
            summary: r.message || r.title || `Calendar #${r.event_id ?? r.id}`,
            created_at: r.created_at,
          });
        }
      }

      merged.sort(
        (a, b) =>
          new Date(b.created_at).getTime() - new Date(a.created_at).getTime()
      );
      setReceipts(merged);
    } catch {
      setError("Failed to load execution receipts.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadReceipts();
  }, []);

  const visible =
    filter === "all"
      ? receipts
      : receipts.filter((item) => item.domain === filter);

  const DOMAIN_ICON = {
    documents: FileText,
    email: Mail,
    research: Search,
    calendar: Calendar,
  } as const;

  return (
    <section className="workspace-section" aria-label="Activity History">
      <div className="workspace-section-header">
        <div>
          <h1 className="workspace-page-title">Activity History</h1>
          <p className="workspace-page-subtitle">
            Auditable execution receipts across Documents, Email Drafts, Research, and Calendar.
          </p>
        </div>
        <button
          type="button"
          className="edit-button btn-with-icon"
          onClick={() => void loadReceipts()}
          disabled={loading}
        >
          <RefreshCw size={15} />
          Refresh
        </button>
      </div>

      <div className="task-filters" role="tablist" aria-label="Filter activity">
        {(["all", "documents", "email", "research", "calendar"] as const).map(
          (tab) => (
            <button
              key={tab}
              type="button"
              role="tab"
              aria-selected={filter === tab}
              className={`filter-button ${
                filter === tab ? "filter-active" : ""
              }`}
              onClick={() => setFilter(tab)}
            >
              {tab.charAt(0).toUpperCase() + tab.slice(1)}
            </button>
          )
        )}
      </div>

      {error && (
        <div className="error-box" role="alert">
          {error}
        </div>
      )}

      {loading ? (
        <p className="empty-state">Loading execution receipts...</p>
      ) : visible.length === 0 ? (
        <div className="empty-state-card">
          <History size={24} className="empty-state-icon" />
          <p className="empty-state-title">No activity receipts found</p>
          <p className="empty-state-desc">
            Receipts are recorded whenever DOIT generates, saves, or updates workspace items.
          </p>
        </div>
      ) : (
        <ul className="saved-tasks-list">
          {visible.map((item) => {
            const Icon = DOMAIN_ICON[item.domain];
            return (
              <li key={item.key} className="saved-task-item">
                <div className="saved-task-header-row">
                  <div className="activity-title-row">
                    <Icon size={16} className="activity-domain-icon" />
                    <span className="badge badge-tool">{item.domain}</span>
                    <span className="saved-task-title">{item.action}</span>
                  </div>
                  <span
                    className={`badge ${
                      item.status === "failed"
                        ? "badge-priority-high"
                        : item.status === "pending"
                        ? "badge-approval-required"
                        : "badge-approval-auto"
                    }`}
                  >
                    {item.status}
                  </span>
                </div>
                <p className="saved-task-desc">{item.summary}</p>
                <div className="saved-task-meta">
                  <span>{formatDate(item.created_at)}</span>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
