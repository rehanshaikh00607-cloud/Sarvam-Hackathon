import { FormEvent, useEffect, useState } from "react";
import "./MemorySection.css";

type MemoryType =
  | "preference"
  | "fact"
  | "project"
  | "work_context"
  | "recurring_instruction"
  | "communication_preference";

interface MemoryRecord {
  id: number;
  memory_type: MemoryType;
  content: string;
  normalized_key: string;
  language: string;
  source: string;
  confidence: number;
  created_at: string;
  updated_at: string;
  last_used_at: string | null;
  status: "active" | "archived";
  expires_at: string | null;
}

const MEMORY_TYPE_LABELS: Record<MemoryType, string> = {
  preference: "Preference",
  fact: "Fact",
  project: "Project",
  work_context: "Work Context",
  recurring_instruction: "Recurring Instruction",
  communication_preference: "Communication",
};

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

export default function MemorySection() {
  const [memories, setMemories] = useState<MemoryRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [isSearching, setIsSearching] = useState(false);
  const [isFilteredSearch, setIsFilteredSearch] = useState(false);

  const [showAddForm, setShowAddForm] = useState(false);
  const [newType, setNewType] = useState<MemoryType>("preference");
  const [newContent, setNewContent] = useState("");
  const [newLanguage, setNewLanguage] = useState("en-IN");
  const [saving, setSaving] = useState(false);

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editContent, setEditContent] = useState("");
  const [editType, setEditType] = useState<MemoryType>("preference");
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);

  async function loadMemories() {
    try {
      const res = await fetch("/api/memories");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: MemoryRecord[] = await res.json();
      setMemories(data);
      setIsFilteredSearch(false);
      setError(null);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to load memories."
      );
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadMemories();
  }, []);

  async function handleSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = searchQuery.trim();
    if (!trimmed) {
      await loadMemories();
      return;
    }

    setIsSearching(true);
    setError(null);
    try {
      const res = await fetch("/api/memories/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: trimmed, limit: 5 }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data: MemoryRecord[] = await res.json();
      setMemories(data);
      setIsFilteredSearch(true);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to search memories."
      );
    } finally {
      setIsSearching(false);
    }
  }

  async function handleCreateMemory(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const trimmed = newContent.trim();
    if (!trimmed) {
      setError("Memory content cannot be empty.");
      return;
    }

    setSaving(true);
    setError(null);
    try {
      const res = await fetch("/api/memories", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memory_type: newType,
          content: trimmed,
          language: newLanguage,
          source: "user_explicit",
        }),
      });
      if (!res.ok) {
        let msg = "Unable to save memory.";
        try {
          msg = extractApiError(await res.json(), msg);
        } catch {
          // Keep fallback.
        }
        throw new Error(msg);
      }
      setNewContent("");
      setShowAddForm(false);
      await loadMemories();
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to save memory."
      );
    } finally {
      setSaving(false);
    }
  }

  async function handleSaveEdit(memId: number) {
    const trimmed = editContent.trim();
    if (!trimmed) {
      setError("Memory content cannot be empty.");
      return;
    }
    setError(null);
    try {
      const res = await fetch(`/api/memories/${memId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memory_type: editType,
          content: trimmed,
        }),
      });
      if (!res.ok) {
        let msg = "Unable to update memory.";
        try {
          msg = extractApiError(await res.json(), msg);
        } catch {
          // Keep fallback.
        }
        throw new Error(msg);
      }
      setEditingId(null);
      await loadMemories();
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to update memory."
      );
    }
  }

  async function handleDeleteMemory(memId: number) {
    setError(null);
    try {
      const res = await fetch(`/api/memories/${memId}`, { method: "DELETE" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setConfirmDeleteId(null);
      await loadMemories();
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to delete memory."
      );
    }
  }

  return (
    <section
      id="memory-section"
      className="saved-tasks-section"
      aria-label="Personal Agent Memory"
    >
      <div className="saved-tasks-header">
        <div>
          <h2 className="plan-title">Personal Agent Memory</h2>
          <p className="execution-subtitle">
            User-approved preferences, projects, and context. Passwords and API keys are never stored.
          </p>
        </div>
        <button
          type="button"
          className="edit-button"
          onClick={() => setShowAddForm((prev) => !prev)}
        >
          {showAddForm ? "Close Form" : "Add Memory"}
        </button>
      </div>

      <form className="task-form" onSubmit={handleSearch} noValidate>
        <label htmlFor="memory-search-input" className="sr-only">
          Search memories
        </label>
        <input
          id="memory-search-input"
          type="text"
          className="task-input"
          placeholder="Search saved memories (e.g. ResumeMatch, Marathi, reminders)..."
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
        />
        <button type="submit" className="submit-button" disabled={isSearching}>
          {isSearching ? "Searching..." : "Search"}
        </button>
        {isFilteredSearch && (
          <button
            type="button"
            className="delete-confirm-cancel"
            onClick={() => {
              setSearchQuery("");
              void loadMemories();
            }}
          >
            Clear
          </button>
        )}
      </form>

      {showAddForm && (
        <form className="approval-panel" onSubmit={handleCreateMemory}>
          <p className="approval-heading">Save New Memory</p>
          <div className="approval-grid">
            <div className="approval-row">
              <label className="field">
                <span className="field-label">Category</span>
                <select
                  className="field-input"
                  value={newType}
                  onChange={(e) => setNewType(e.target.value as MemoryType)}
                >
                  {Object.entries(MEMORY_TYPE_LABELS).map(([k, label]) => (
                    <option key={k} value={k}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span className="field-label">Language</span>
                <input
                  type="text"
                  className="field-input"
                  value={newLanguage}
                  onChange={(e) => setNewLanguage(e.target.value)}
                />
              </label>
            </div>
            <label className="field">
              <span className="field-label">Memory Content</span>
              <textarea
                className="field-input field-textarea"
                rows={2}
                placeholder='e.g. "I prefer short bullet-point summaries" or "My current project is ResumeMatch AI"'
                value={newContent}
                onChange={(e) => setNewContent(e.target.value)}
              />
            </label>
          </div>
          <button type="submit" className="approve-button" disabled={saving}>
            {saving ? "Saving..." : "Save Memory"}
          </button>
        </form>
      )}

      {error && (
        <div className="error-banner" role="alert">
          <strong>Memory error:</strong> {error}
        </div>
      )}

      {loading ? (
        <p className="saved-empty">Loading saved memories...</p>
      ) : memories.length === 0 ? (
        <p className="saved-empty">
          {isFilteredSearch
            ? "No matching memories found."
            : "No saved memories yet. Add preferences or project context above."}
        </p>
      ) : (
        <ul className="saved-tasks-list">
          {memories.map((mem) => (
            <li key={mem.id} className="saved-task-card">
              <div className="saved-task-header-row">
                <div className="saved-task-top">
                  <span className="saved-task-id">#{mem.id}</span>
                  <span className="badge badge-tool">
                    {MEMORY_TYPE_LABELS[mem.memory_type]}
                  </span>
                  <span className="badge badge-approval-auto">{mem.language}</span>
                </div>
                <span className="doc-timestamp">
                  {mem.last_used_at
                    ? `Used: ${new Date(mem.last_used_at).toLocaleString()}`
                    : "Not used yet"}
                </span>
              </div>

              {editingId === mem.id ? (
                <div className="memory-edit-box">
                  <select
                    className="field-input"
                    value={editType}
                    onChange={(e) => setEditType(e.target.value as MemoryType)}
                  >
                    {Object.entries(MEMORY_TYPE_LABELS).map(([k, label]) => (
                      <option key={k} value={k}>
                        {label}
                      </option>
                    ))}
                  </select>
                  <textarea
                    className="field-input field-textarea"
                    rows={2}
                    value={editContent}
                    onChange={(e) => setEditContent(e.target.value)}
                  />
                  <div className="saved-task-actions">
                    <button
                      type="button"
                      className="save-button"
                      onClick={() => handleSaveEdit(mem.id)}
                    >
                      Save changes
                    </button>
                    <button
                      type="button"
                      className="delete-confirm-cancel"
                      onClick={() => setEditingId(null)}
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <p className="step-description">{mem.content}</p>
                  <div className="saved-task-actions">
                    <button
                      type="button"
                      className="edit-button"
                      onClick={() => {
                        setEditingId(mem.id);
                        setEditContent(mem.content);
                        setEditType(mem.memory_type);
                      }}
                    >
                      Edit
                    </button>
                    {confirmDeleteId === mem.id ? (
                      <div className="delete-confirm">
                        <span className="delete-confirm-text">Delete?</span>
                        <button
                          type="button"
                          className="delete-confirm-yes"
                          onClick={() => handleDeleteMemory(mem.id)}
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
                        onClick={() => setConfirmDeleteId(mem.id)}
                      >
                        Delete
                      </button>
                    )}
                  </div>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
