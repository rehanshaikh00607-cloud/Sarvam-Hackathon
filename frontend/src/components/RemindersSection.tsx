import { FormEvent, useEffect, useRef, useState } from "react";
import {
  dispatchDueReminderNotifications,
  getNotificationSupportState,
  NotificationCtorLike,
  NotificationSupportState,
  requestReminderNotificationPermission,
  startDueReminderPolling,
} from "../utils/reminderNotifications";

type ReminderStatus = "pending" | "completed" | "dismissed";
type ReminderFilter = "all" | "upcoming" | "overdue" | "completed" | "dismissed";

interface ReminderRecord {
  id: number;
  title: string;
  description: string | null;
  remind_at_utc: string;
  timezone: string;
  status: ReminderStatus;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  source: string;
}

interface ReminderInterpretResponse {
  needs_clarification: boolean;
  clarification_question: string | null;
  is_recurring: boolean;
  title: string | null;
  description: string | null;
  remind_at_local: string | null;
  remind_at_utc: string | null;
  timezone: string | null;
}

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

function getBrowserTimezone(): string {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
    return tz === "Asia/Calcutta" ? "Asia/Kolkata" : tz;
  } catch {
    return "UTC";
  }
}

function getLocalNowIso(): string {
  const d = new Date();
  const offsetMinutes = -d.getTimezoneOffset();
  const sign = offsetMinutes >= 0 ? "+" : "-";
  const abs = Math.abs(offsetMinutes);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(
    d.getDate()
  )}T${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(
    d.getSeconds()
  )}${sign}${pad2(Math.floor(abs / 60))}:${pad2(abs % 60)}`;
}

function toLocalDatetimeInput(isoString: string): string {
  const d = new Date(isoString);
  if (Number.isNaN(d.getTime())) return "";
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(
    d.getDate()
  )}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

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

export default function RemindersSection() {
  const [reminders, setReminders] = useState<ReminderRecord[]>([]);
  const [dueReminders, setDueReminders] = useState<ReminderRecord[]>([]);
  const [filter, setFilter] = useState<ReminderFilter>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [nlInput, setNlInput] = useState("");
  const [interpreting, setInterpreting] = useState(false);
  const [interpretError, setInterpretError] = useState<string | null>(null);
  const [clarification, setClarification] = useState<string | null>(null);

  const [draftTitle, setDraftTitle] = useState("");
  const [draftDescription, setDraftDescription] = useState("");
  const [draftRemindAt, setDraftRemindAt] = useState("");
  const [draftSource, setDraftSource] = useState<"manual" | "ai_interpret">(
    "manual"
  );
  const [showForm, setShowForm] = useState(false);
  const [saving, setSaving] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const notifiedIdsRef = useRef<Set<number>>(new Set());
  const [notificationState, setNotificationState] =
    useState<NotificationSupportState>(() =>
      getNotificationSupportState(
        typeof window !== "undefined"
          ? (window.Notification as unknown as NotificationCtorLike | undefined)
          : undefined
      )
    );

  function notifyIfPermitted(dueList: ReminderRecord[], perm: NotificationSupportState) {
    const ctor =
      typeof window !== "undefined"
        ? (window.Notification as unknown as NotificationCtorLike | undefined)
        : undefined;
    dispatchDueReminderNotifications({
      dueReminders: dueList,
      notifiedIds: notifiedIdsRef.current,
      notificationCtor: ctor,
      permission: perm,
    });
  }

  async function handleEnableNotifications() {
    const ctor =
      typeof window !== "undefined"
        ? (window.Notification as unknown as NotificationCtorLike | undefined)
        : undefined;
    const result = await requestReminderNotificationPermission(ctor);
    setNotificationState(result);
    if (result === "granted" && dueReminders.length > 0) {
      notifyIfPermitted(dueReminders, result);
    }
  }

  async function refreshReminders(activeFilter: ReminderFilter = filter) {
    try {
      const [listRes, dueRes] = await Promise.all([
        fetch(`/api/reminders?filter=${activeFilter}`),
        fetch("/api/reminders/due"),
      ]);
      if (!listRes.ok) throw new Error(`HTTP ${listRes.status}`);
      const listData: ReminderRecord[] = await listRes.json();
      const dueData: ReminderRecord[] = dueRes.ok ? await dueRes.json() : [];
      setReminders(listData);
      setDueReminders(dueData);
      notifyIfPermitted(dueData, notificationState);
      setError(null);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to load reminders."
      );
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    refreshReminders(filter);
  }, [filter]);

  useEffect(() => {
    const stopPolling = startDueReminderPolling({
      intervalMs: 30000,
      onPoll: async () => {
        try {
          const dueRes = await fetch("/api/reminders/due");
          if (!dueRes.ok) return;
          const dueData: ReminderRecord[] = await dueRes.json();
          setDueReminders(dueData);
          notifyIfPermitted(dueData, notificationState);
        } catch {
          // Keep existing state on transient poll error.
        }
      },
    });
    return stopPolling;
  }, [notificationState]);

  async function handleInterpret(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (interpreting) return;
    const trimmed = nlInput.trim();
    if (!trimmed) {
      setInterpretError("Please enter a reminder request.");
      return;
    }

    setInterpreting(true);
    setInterpretError(null);
    setClarification(null);

    try {
      const res = await fetch("/api/reminders/interpret", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          request: trimmed,
          local_now: getLocalNowIso(),
          timezone_name: getBrowserTimezone(),
        }),
      });
      if (!res.ok) {
        let msg = "Unable to interpret reminder.";
        try {
          msg = extractApiError(await res.json(), msg);
        } catch {
          // Keep fallback.
        }
        throw new Error(msg);
      }
      const data: ReminderInterpretResponse = await res.json();
      if (data.needs_clarification) {
        setClarification(
          data.clarification_question ||
            "Please clarify the date and time for this reminder."
        );
        return;
      }

      setDraftTitle(data.title || "");
      setDraftDescription(data.description || "");
      setDraftRemindAt(
        data.remind_at_utc ? toLocalDatetimeInput(data.remind_at_utc) : ""
      );
      setDraftSource("ai_interpret");
      setShowForm(true);
    } catch (err) {
      setInterpretError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to interpret reminder."
      );
    } finally {
      setInterpreting(false);
    }
  }

  async function handleSaveReminder(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    if (!draftTitle.trim() || !draftRemindAt) {
      setError("Title and date/time are required.");
      return;
    }

    setSaving(true);
    setError(null);
    try {
      const res = await fetch("/api/reminders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: draftTitle.trim(),
          description: draftDescription.trim() || null,
          remind_at: `${draftRemindAt}:00`,
          timezone: getBrowserTimezone(),
          source: draftSource,
        }),
      });
      if (!res.ok) {
        let msg = "Unable to save reminder.";
        try {
          msg = extractApiError(await res.json(), msg);
        } catch {
          // Keep fallback.
        }
        throw new Error(msg);
      }
      setShowForm(false);
      setDraftTitle("");
      setDraftDescription("");
      setDraftRemindAt("");
      setNlInput("");
      await refreshReminders(filter);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to save reminder."
      );
    } finally {
      setSaving(false);
    }
  }

  async function handleReminderAction(
    id: number,
    action: "complete" | "dismiss" | "delete"
  ) {
    setError(null);
    try {
      const url =
        action === "delete"
          ? `/api/reminders/${id}`
          : `/api/reminders/${id}/${action}`;
      const res = await fetch(url, {
        method: action === "delete" ? "DELETE" : "POST",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setConfirmDeleteId(null);
      await refreshReminders(filter);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : `Unable to ${action} reminder.`
      );
    }
  }

  return (
    <section
      id="reminders-section"
      className="saved-tasks-section"
      aria-label="Smart Reminders"
    >
      <div className="saved-tasks-header">
        <div>
          <h2 className="plan-title">Smart Reminders</h2>
          <p className="execution-subtitle">
            English, Hindi/Hinglish, and Marathi one-time reminders stored in UTC.
          </p>
        </div>
        <div className="step-badges">
          {notificationState === "default" && (
            <button
              type="button"
              className="step-nav-button"
              onClick={handleEnableNotifications}
            >
              Enable browser notifications
            </button>
          )}
          {notificationState === "granted" && (
            <span className="badge wf-status-completed">
              Notifications enabled
            </span>
          )}
          {notificationState === "denied" && (
            <span className="badge badge-approval-required">
              Notifications blocked (in-app active)
            </span>
          )}
          {notificationState === "unsupported" && (
            <span className="badge badge-approval-auto">
              In-app notifications only
            </span>
          )}
          <button
            type="button"
            className="edit-button"
            onClick={() => {
              setDraftSource("manual");
              setShowForm((prev) => !prev);
            }}
          >
            {showForm ? "Close Form" : "New Reminder"}
          </button>
        </div>
      </div>

      {dueReminders.length > 0 && (
        <div className="step-clarification" role="status">
          <strong>Due / Overdue Reminders ({dueReminders.length}):</strong>{" "}
          {dueReminders.map((r) => r.title).join(", ")}
        </div>
      )}

      <form className="task-form" onSubmit={handleInterpret} noValidate>
        <label htmlFor="reminder-nl-input" className="sr-only">
          Natural-language reminder
        </label>
        <input
          id="reminder-nl-input"
          type="text"
          className="task-input"
          placeholder='e.g. "Remind me tomorrow at 9 AM to finish my project" or "kal subah 9 baje..."'
          value={nlInput}
          onChange={(e) => {
            setNlInput(e.target.value);
            if (interpretError) setInterpretError(null);
          }}
          disabled={interpreting}
        />
        <button
          type="submit"
          className="submit-button"
          disabled={interpreting || !nlInput.trim()}
        >
          {interpreting ? "Interpreting..." : "Interpret Reminder"}
        </button>
      </form>

      {interpretError && (
        <div className="error-banner" role="alert">
          <strong>Reminder error:</strong> {interpretError}
        </div>
      )}

      {clarification && (
        <div className="step-clarification" role="note">
          <strong>Clarification needed:</strong> {clarification}
        </div>
      )}

      {showForm && (
        <form className="approval-panel" onSubmit={handleSaveReminder}>
          <p className="approval-heading">Review & Save Reminder</p>
          <div className="approval-grid">
            <label className="field">
              <span className="field-label">Title</span>
              <input
                type="text"
                className="field-input"
                value={draftTitle}
                onChange={(e) => setDraftTitle(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span className="field-label">Date & Time ({getBrowserTimezone()})</span>
              <input
                type="datetime-local"
                className="field-input"
                value={draftRemindAt}
                onChange={(e) => setDraftRemindAt(e.target.value)}
                required
              />
            </label>
            <label className="field">
              <span className="field-label">Description (optional)</span>
              <input
                type="text"
                className="field-input"
                value={draftDescription}
                onChange={(e) => setDraftDescription(e.target.value)}
              />
            </label>
          </div>
          <button type="submit" className="approve-button" disabled={saving}>
            {saving ? "Saving..." : "Save Reminder"}
          </button>
        </form>
      )}

      <div className="task-filters" role="tablist" aria-label="Filter reminders">
        {(["all", "upcoming", "overdue", "completed", "dismissed"] as ReminderFilter[]).map(
          (f) => (
            <button
              key={f}
              type="button"
              role="tab"
              aria-selected={filter === f}
              className={`filter-button ${filter === f ? "filter-active" : ""}`}
              onClick={() => setFilter(f)}
            >
              {f.charAt(0).toUpperCase() + f.slice(1)}
            </button>
          )
        )}
      </div>

      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}

      {loading ? (
        <p className="saved-empty">Loading reminders...</p>
      ) : reminders.length === 0 ? (
        <div className="empty-state-card">
          <p className="empty-state-title">
            No {filter === "all" ? "" : `${filter} `}reminders yet
          </p>
          <p className="empty-state-desc">
            Create a natural-language or scheduled reminder above.
          </p>
        </div>
      ) : (
        <ul className="saved-tasks-list">
          {reminders.map((rem) => (
            <li key={rem.id} className="saved-task-card">
              <div className="saved-task-header-row">
                <div className="saved-task-top">
                  <span className="saved-task-id">#{rem.id}</span>
                  <h3 className="step-title">{rem.title}</h3>
                </div>
                <span className="badge badge-tool">{rem.status}</span>
              </div>
              {rem.description && (
                <p className="step-description">{rem.description}</p>
              )}
              <p className="doc-timestamp">
                Remind at: {new Date(rem.remind_at_utc).toLocaleString()} ({rem.timezone})
              </p>
              <div className="saved-task-actions">
                {rem.status === "pending" && (
                  <>
                    <button
                      type="button"
                      className="complete-button"
                      onClick={() => handleReminderAction(rem.id, "complete")}
                    >
                      Complete
                    </button>
                    <button
                      type="button"
                      className="edit-button"
                      onClick={() => handleReminderAction(rem.id, "dismiss")}
                    >
                      Dismiss
                    </button>
                  </>
                )}
                {confirmDeleteId === rem.id ? (
                  <div className="delete-confirm">
                    <span className="delete-confirm-text">Delete?</span>
                    <button
                      type="button"
                      className="delete-confirm-yes"
                      onClick={() => handleReminderAction(rem.id, "delete")}
                    >
                      Yes, delete
                    </button>
                    <button
                      type="button"
                      className="delete-confirm-cancel"
                      onClick={() => setConfirmDeleteId(null)}
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    className="delete-button"
                    onClick={() => setConfirmDeleteId(rem.id)}
                  >
                    Delete
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
