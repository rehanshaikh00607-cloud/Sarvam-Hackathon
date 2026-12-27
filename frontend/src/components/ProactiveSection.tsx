import { useEffect, useState } from "react";
import type { NavViewId } from "./Sidebar";
import "./ProactiveSection.css";

interface BriefingItem {
  title: string;
  detail: string;
  source_ref: string;
}

interface DailyBriefing {
  generated_at_utc: string;
  language: string;
  summary: string;
  priority_items: BriefingItem[];
  todays_events: BriefingItem[];
  upcoming_reminders: BriefingItem[];
  overdue_items: BriefingItem[];
  pending_tasks: BriefingItem[];
  recently_completed: BriefingItem[];
  project_context: BriefingItem[];
  active_goals: BriefingItem[];
  failed_workflows: BriefingItem[];
  suggested_next_actions: string[];
}

interface ProactiveInsight {
  id: string;
  category: string;
  severity: "high" | "medium" | "low";
  title: string;
  explanation: string;
  suggested_action: string;
  source_refs: string[];
  requires_approval: boolean;
}

interface ProactiveSettings {
  enabled: boolean;
  preferred_briefing_time: string;
  preferred_language: string;
  suggestion_frequency: "low" | "balanced" | "high";
  updated_at: string;
}

function pad2(v: number): string {
  return String(v).padStart(2, "0");
}

function getLocalNowIso(): string {
  const d = new Date();
  const offset = -d.getTimezoneOffset();
  const sign = offset >= 0 ? "+" : "-";
  const abs = Math.abs(offset);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(
    d.getDate()
  )}T${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(
    d.getSeconds()
  )}${sign}${pad2(Math.floor(abs / 60))}:${pad2(abs % 60)}`;
}

interface ProactiveSectionProps {
  onNavigate?: (view: NavViewId) => void;
  onOpenWorkflow?: (workflowId: number) => void;
}

export default function ProactiveSection({
  onNavigate,
  onOpenWorkflow,
}: ProactiveSectionProps) {
  const [briefing, setBriefing] = useState<DailyBriefing | null>(null);
  const [insights, setInsights] = useState<ProactiveInsight[]>([]);
  const [settings, setSettings] = useState<ProactiveSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function loadAll(isManualRefresh = false) {
    if (isManualRefresh) setRefreshing(true);
    setError(null);
    try {
      const localNow = encodeURIComponent(getLocalNowIso());
      const [bRes, iRes, sRes] = await Promise.all([
        fetch(`/api/agent/briefing?local_now=${localNow}`),
        fetch(`/api/agent/insights?local_now=${localNow}`),
        fetch("/api/agent/proactive/settings"),
      ]);
      if (!bRes.ok) throw new Error(`HTTP ${bRes.status}`);
      setBriefing(await bRes.json());
      if (iRes.ok) setInsights(await iRes.json());
      if (sRes.ok) setSettings(await sRes.json());
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to load daily briefing."
      );
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }

  function resolveSourceAction(
    sourceRef: string | undefined
  ): { label: string; run: () => void } | null {
    if (!sourceRef) return null;
    if (sourceRef.startsWith("task:#") && onNavigate) {
      return { label: "Open Tasks", run: () => onNavigate("tasks") };
    }
    if (sourceRef.startsWith("goal:#") && onNavigate) {
      return { label: "Open Goals", run: () => onNavigate("goals") };
    }
    if (sourceRef.startsWith("calendar_event:#") && onNavigate) {
      return { label: "Open Calendar", run: () => onNavigate("calendar") };
    }
    if (sourceRef.startsWith("reminder:#") && onNavigate) {
      return { label: "Open Reminders", run: () => onNavigate("reminders") };
    }
    if (sourceRef.startsWith("memory:#") && onNavigate) {
      return { label: "Open Settings", run: () => onNavigate("settings") };
    }
    if (sourceRef.startsWith("workflow:#") && onOpenWorkflow) {
      const wfId = Number(sourceRef.split("#")[1]);
      if (Number.isFinite(wfId) && wfId > 0) {
        return { label: "Open Workflow", run: () => onOpenWorkflow(wfId) };
      }
    }
    return null;
  }

  useEffect(() => {
    loadAll(false);
  }, []);

  async function handleDismissInsight(insightId: string) {
    setError(null);
    try {
      const res = await fetch(
        `/api/agent/insights/${encodeURIComponent(insightId)}/dismiss`,
        { method: "POST" }
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setInsights((prev) => prev.filter((i) => i.id !== insightId));
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to dismiss insight."
      );
    }
  }

  async function handleUpdateSettings(patch: Partial<ProactiveSettings>) {
    setError(null);
    try {
      const res = await fetch("/api/agent/proactive/settings", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const updated: ProactiveSettings = await res.json();
      setSettings(updated);
      await loadAll(false);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to update proactive settings."
      );
    }
  }

  return (
    <section
      id="proactive-section"
      className="saved-tasks-section"
      aria-label="Daily Briefing and Proactive Insights"
    >
      <div className="saved-tasks-header">
        <div>
          <h2 className="plan-title">Daily Briefing & Proactive Insights</h2>
          <p className="execution-subtitle">
            On-demand summary and reviewable suggestions grounded in your saved records.
          </p>
        </div>
        <div className="step-badges">
          <button
            type="button"
            className="edit-button"
            onClick={() => setShowSettings((prev) => !prev)}
          >
            {showSettings ? "Hide Settings" : "Settings"}
          </button>
          <button
            type="button"
            className="submit-button"
            onClick={() => loadAll(true)}
            disabled={refreshing}
          >
            {refreshing ? "Refreshing..." : "Refresh Briefing"}
          </button>
        </div>
      </div>

      {showSettings && settings && (
        <div className="approval-panel proactive-settings-panel">
          <p className="approval-heading">
            Proactive Assistant Preferences (on-demand while DOIT is open)
          </p>
          <div className="approval-row">
            <label className="field">
              <span className="field-label">Proactive Suggestions</span>
              <select
                className="field-input"
                value={settings.enabled ? "enabled" : "disabled"}
                onChange={(e) =>
                  handleUpdateSettings({
                    enabled: e.target.value === "enabled",
                  })
                }
              >
                <option value="enabled">Enabled</option>
                <option value="disabled">Disabled</option>
              </select>
            </label>
            <label className="field">
              <span className="field-label">Frequency</span>
              <select
                className="field-input"
                value={settings.suggestion_frequency}
                onChange={(e) =>
                  handleUpdateSettings({
                    suggestion_frequency: e.target.value as
                      | "low"
                      | "balanced"
                      | "high",
                  })
                }
              >
                <option value="low">Low (up to 3)</option>
                <option value="balanced">Balanced (up to 6)</option>
                <option value="high">High (up to 12)</option>
              </select>
            </label>
          </div>
          <div className="approval-row">
            <label className="field">
              <span className="field-label">Preferred Briefing Time</span>
              <input
                type="time"
                className="field-input"
                value={settings.preferred_briefing_time}
                onChange={(e) =>
                  handleUpdateSettings({
                    preferred_briefing_time: e.target.value,
                  })
                }
              />
            </label>
            <label className="field">
              <span className="field-label">Preferred Language</span>
              <select
                className="field-input"
                value={settings.preferred_language}
                onChange={(e) =>
                  handleUpdateSettings({ preferred_language: e.target.value })
                }
              >
                <option value="auto">Auto / English</option>
                <option value="en-IN">English (en-IN)</option>
                <option value="hi-IN">Hindi (hi-IN)</option>
                <option value="mr-IN">Marathi (mr-IN)</option>
              </select>
            </label>
          </div>
        </div>
      )}

      {error && (
        <div className="error-banner" role="alert">
          <strong>Briefing error:</strong> {error}
        </div>
      )}

      {loading ? (
        <p className="saved-empty">Loading daily briefing...</p>
      ) : (
        briefing && (
          <div className="proactive-grid">
            {briefing.overdue_items.length === 0 &&
              briefing.priority_items.length === 0 &&
              briefing.pending_tasks.length === 0 &&
              briefing.todays_events.length === 0 &&
              briefing.upcoming_reminders.length === 0 &&
              briefing.active_goals.length === 0 && (
                <div className="empty-state-card">
                  <p className="empty-state-title">No tasks scheduled yet.</p>
                  <p className="empty-state-desc">
                    Your daily briefing will highlight priorities, events, reminders, and goals as you add them.
                  </p>
                  {onNavigate && (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: "8px", marginTop: "6px" }}>
                      <button
                        type="button"
                        className="create-doc-button"
                        onClick={() => onNavigate("tasks")}
                      >
                        Create your first task
                      </button>
                      <button
                        type="button"
                        className="edit-button"
                        onClick={() => onNavigate("missions")}
                      >
                        Plan your first mission
                      </button>
                    </div>
                  )}
                </div>
              )}

            <div className="proactive-summary-card">
              <p className="plan-summary">{briefing.summary}</p>
              {briefing.suggested_next_actions.length > 0 && (
                <div className="proactive-actions-box">
                  <strong>Suggested Next Actions (review before acting):</strong>
                  <ul className="proactive-list">
                    {briefing.suggested_next_actions.map((act, idx) => (
                      <li key={idx}>{act}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            {briefing.overdue_items.length > 0 && (
              <div className="proactive-block proactive-overdue">
                <h3 className="doc-receipts-title">
                  Overdue Items ({briefing.overdue_items.length})
                </h3>
                <ul className="proactive-list">
                  {briefing.overdue_items.map((item) => {
                    const action = resolveSourceAction(item.source_ref);
                    return (
                      <li key={item.source_ref} className="proactive-item-row">
                        <span>
                          <strong>{item.title}</strong> — {item.detail}{" "}
                          <span className="badge badge-tool">{item.source_ref}</span>
                        </span>
                        {action && (
                          <button
                            type="button"
                            className="step-nav-button"
                            onClick={action.run}
                          >
                            {action.label}
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}

            {briefing.failed_workflows.length > 0 && (
              <div className="proactive-block proactive-overdue">
                <h3 className="doc-receipts-title">
                  Failed Workflows ({briefing.failed_workflows.length})
                </h3>
                <ul className="proactive-list">
                  {briefing.failed_workflows.map((wf) => {
                    const action = resolveSourceAction(wf.source_ref);
                    return (
                      <li key={wf.source_ref} className="proactive-item-row">
                        <span>
                          <strong>{wf.title}</strong> — {wf.detail}{" "}
                          <span className="badge badge-tool">{wf.source_ref}</span>
                        </span>
                        {action && (
                          <button
                            type="button"
                            className="step-nav-button"
                            onClick={action.run}
                          >
                            {action.label}
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}

            <div className="proactive-columns">
              <div className="proactive-block">
                <h3 className="doc-receipts-title">
                  Today&apos;s Priorities ({briefing.priority_items.length})
                </h3>
                {briefing.priority_items.length === 0 ? (
                  <p className="saved-empty">No urgent priorities right now.</p>
                ) : (
                  <ul className="proactive-list">
                    {briefing.priority_items.map((item) => {
                      const action = resolveSourceAction(item.source_ref);
                      return (
                        <li
                          key={`${item.source_ref}-${item.title}`}
                          className="proactive-item-row"
                        >
                          <span>
                            <strong>{item.title}</strong> — {item.detail}{" "}
                            <span className="badge badge-tool">{item.source_ref}</span>
                          </span>
                          {action && (
                            <button
                              type="button"
                              className="step-nav-button"
                              onClick={action.run}
                            >
                              {action.label}
                            </button>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>

              <div className="proactive-block">
                <h3 className="doc-receipts-title">
                  Today&apos;s Events ({briefing.todays_events.length}) &amp; Upcoming Reminders ({briefing.upcoming_reminders.length})
                </h3>
                {briefing.todays_events.length === 0 &&
                briefing.upcoming_reminders.length === 0 ? (
                  <p className="saved-empty">No events or upcoming reminders.</p>
                ) : (
                  <ul className="proactive-list">
                    {briefing.todays_events.map((ev) => {
                      const action = resolveSourceAction(ev.source_ref);
                      return (
                        <li key={ev.source_ref} className="proactive-item-row">
                          <span>
                            <strong>{ev.title}</strong> — {ev.detail}{" "}
                            <span className="badge badge-tool">{ev.source_ref}</span>
                          </span>
                          {action && (
                            <button
                              type="button"
                              className="step-nav-button"
                              onClick={action.run}
                            >
                              {action.label}
                            </button>
                          )}
                        </li>
                      );
                    })}
                    {briefing.upcoming_reminders.map((rem) => {
                      const action = resolveSourceAction(rem.source_ref);
                      return (
                        <li key={rem.source_ref} className="proactive-item-row">
                          <span>
                            <strong>{rem.title}</strong> — {rem.detail}{" "}
                            <span className="badge badge-tool">{rem.source_ref}</span>
                          </span>
                          {action && (
                            <button
                              type="button"
                              className="step-nav-button"
                              onClick={action.run}
                            >
                              {action.label}
                            </button>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            </div>

            <div className="proactive-block">
              <div className="saved-task-header-row">
                <h3 className="doc-receipts-title">
                  Active Goals &amp; Progress ({briefing.active_goals.length})
                </h3>
                {onNavigate && (
                  <button
                    type="button"
                    className="step-nav-button"
                    onClick={() => onNavigate("goals")}
                  >
                    Open Goals
                  </button>
                )}
              </div>
              {briefing.active_goals.length === 0 ? (
                <p className="saved-empty">No active goals right now.</p>
              ) : (
                <ul className="proactive-list">
                  {briefing.active_goals.map((g) => (
                    <li key={g.source_ref} className="proactive-item-row">
                      <span>
                        <strong>{g.title}</strong> — {g.detail}{" "}
                        <span className="badge badge-tool">{g.source_ref}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {insights.length > 0 && (
              <div className="proactive-block">
                <h3 className="doc-receipts-title">
                  Proactive Suggestions ({insights.length})
                </h3>
                <ul className="saved-tasks-list">
                  {insights.map((ins) => {
                    const action = resolveSourceAction(ins.source_refs[0]);
                    return (
                      <li key={ins.id} className="saved-task-card">
                        <div className="saved-task-header-row">
                          <div className="saved-task-top">
                            <span
                              className={`badge ${
                                ins.severity === "high"
                                  ? "badge-approval-required"
                                  : "badge-tool"
                              }`}
                            >
                              {ins.severity}
                            </span>
                            <strong className="step-title">{ins.title}</strong>
                          </div>
                          <div className="step-badges">
                            {action && (
                              <button
                                type="button"
                                className="step-nav-button"
                                onClick={action.run}
                              >
                                {action.label}
                              </button>
                            )}
                            <button
                              type="button"
                              className="delete-confirm-cancel"
                              onClick={() => handleDismissInsight(ins.id)}
                            >
                              Dismiss
                            </button>
                          </div>
                        </div>
                        <p className="step-description">{ins.explanation}</p>
                        <p className="doc-timestamp">
                          Suggested: {ins.suggested_action} (
                          {ins.source_refs.join(", ")})
                        </p>
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
          </div>
        )
      )}
    </section>
  );
}
