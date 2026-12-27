import { FormEvent, useEffect, useState } from "react";
import {
  createEmailExportBlob,
  formatEmailText,
} from "../utils/exportFormats";

interface EmailDraftRecord {
  id: number;
  recipient: string;
  cc: string | null;
  subject: string;
  body: string;
  status: "draft";
  created_at: string;
  updated_at: string;
}

interface EmailDraftForm {
  recipient: string;
  cc: string;
  subject: string;
  body: string;
}

type GenerationStatus = "succeeded" | "failed";
type SaveStatus = "pending" | "saved" | "failed" | "not_attempted";

interface EmailReceipt {
  execution_id: string;
  purpose: string;
  recipient_context: string | null;
  generation_status: GenerationStatus;
  generated_subject: string | null;
  save_status: SaveStatus;
  saved_email_id: number | null;
  error_message: string | null;
  executed_at: string;
}

interface EmailGenerateResponse {
  subject: string;
  body: string;
  execution_id: string;
  receipt: EmailReceipt;
}

interface EmailSaveResponse extends EmailDraftRecord {
  receipt: EmailReceipt | null;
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

function formatTimestamp(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  return date.toLocaleString();
}

function buildBodyPreview(body: string, maxLength = 140): string {
  const normalized = body.trim().replace(/\s+/g, " ");
  if (!normalized) return "No content.";
  if (normalized.length <= maxLength) return normalized;
  return `${normalized.slice(0, maxLength)}...`;
}

export default function EmailSection() {
  const [drafts, setDrafts] = useState<EmailDraftRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  const [isAiOpen, setIsAiOpen] = useState(false);
  const [aiRecipient, setAiRecipient] = useState("");
  const [aiPurpose, setAiPurpose] = useState("");
  const [aiKeyPoints, setAiKeyPoints] = useState("");
  const [aiTone, setAiTone] = useState("");
  const [aiDraft, setAiDraft] = useState<EmailDraftForm | null>(null);
  const [aiExecutionId, setAiExecutionId] = useState<string | null>(null);
  const [isGenerating, setIsGenerating] = useState(false);
  const [isSavingAi, setIsSavingAi] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);
  const [confirmDiscardAi, setConfirmDiscardAi] = useState(false);
  const [receipts, setReceipts] = useState<EmailReceipt[]>([]);

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editForm, setEditForm] = useState<EmailDraftForm | null>(null);
  const [editOriginal, setEditOriginal] = useState<EmailDraftRecord | null>(
    null
  );
  const [editError, setEditError] = useState<string | null>(null);
  const [confirmDiscardEdit, setConfirmDiscardEdit] = useState(false);

  const [viewingId, setViewingId] = useState<number | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [pendingActionIds, setPendingActionIds] = useState<
    Record<number, "loading" | "saving" | "deleting">
  >({});
  const [exportFeedback, setExportFeedback] = useState<
    Record<number, { type: "success" | "error"; message: string }>
  >({});
  const [downloadingIds, setDownloadingIds] = useState<Record<number, boolean>>(
    {}
  );

  async function refreshDrafts() {
    const response = await fetch("/api/emails");
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }
    const data: EmailDraftRecord[] = await response.json();
    setDrafts(data);
  }

  useEffect(() => {
    let isMounted = true;

    async function loadInitialDrafts() {
      try {
        const [draftsRes, receiptsRes] = await Promise.all([
          fetch("/api/emails"),
          fetch("/api/emails/receipts"),
        ]);
        if (!draftsRes.ok) {
          throw new Error(`HTTP ${draftsRes.status}`);
        }
        const data: EmailDraftRecord[] = await draftsRes.json();
        const receiptsData: EmailReceipt[] = receiptsRes.ok
          ? await receiptsRes.json()
          : [];
        if (isMounted) {
          setDrafts(data);
          setReceipts(receiptsData);
          setError(null);
        }
      } catch (err) {
        if (isMounted) {
          setError(
            err instanceof Error && err.message
              ? err.message
              : "Unable to load email drafts."
          );
        }
      } finally {
        if (isMounted) {
          setLoading(false);
        }
      }
    }

    loadInitialDrafts();
    return () => {
      isMounted = false;
    };
  }, []);

  async function handleGenerateSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isGenerating || isSavingAi) return;

    const trimmedPurpose = aiPurpose.trim();
    if (!trimmedPurpose) {
      setAiError("Purpose of the email is required.");
      return;
    }

    setIsGenerating(true);
    setAiError(null);
    setConfirmDiscardAi(false);
    setSuccessMessage(null);

    try {
      const response = await fetch("/api/emails/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          recipient: aiRecipient.trim() || null,
          purpose: trimmedPurpose,
          key_points: aiKeyPoints.trim() || null,
          tone: aiTone.trim() || null,
        }),
      });

      if (!response.ok) {
        let detail = `Failed to generate email draft (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      const generated: EmailGenerateResponse = await response.json();
      setAiDraft({
        recipient: aiRecipient.trim(),
        cc: "",
        subject: generated.subject,
        body: generated.body,
      });
      setAiExecutionId(generated.execution_id);
      setReceipts((prev) => [
        generated.receipt,
        ...prev.filter(
          (item) => item.execution_id !== generated.receipt.execution_id
        ),
      ]);
    } catch (err) {
      setAiError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to generate email draft."
      );
      try {
        const receiptsRes = await fetch("/api/emails/receipts");
        if (receiptsRes.ok) {
          setReceipts(await receiptsRes.json());
        }
      } catch {
        // Ignore secondary refresh error.
      }
    } finally {
      setIsGenerating(false);
    }
  }

  async function handleSaveAiDraft() {
    if (isSavingAi || isGenerating || !aiDraft) return;

    const trimmedRecipient = aiDraft.recipient.trim();
    const trimmedSubject = aiDraft.subject.trim();
    const trimmedBody = aiDraft.body.trim();

    if (!trimmedRecipient) {
      setAiError("Recipient is required before saving.");
      return;
    }
    if (!trimmedSubject) {
      setAiError("Subject is required before saving.");
      return;
    }
    if (!trimmedBody) {
      setAiError("Email body cannot be empty.");
      return;
    }

    setIsSavingAi(true);
    setAiError(null);

    try {
      const response = await fetch("/api/emails", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          recipient: trimmedRecipient,
          cc: aiDraft.cc.trim() || null,
          subject: trimmedSubject,
          body: aiDraft.body,
          execution_id: aiExecutionId,
        }),
      });

      if (!response.ok) {
        let detail = `Failed to save draft (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      const saved: EmailSaveResponse = await response.json();
      await refreshDrafts();
      const savedReceipt = saved.receipt;
      if (savedReceipt) {
        setReceipts((prev) => [
          savedReceipt,
          ...prev.filter(
            (item) => item.execution_id !== savedReceipt.execution_id
          ),
        ]);
      }
      setAiDraft(null);
      setAiExecutionId(null);
      setAiRecipient("");
      setAiPurpose("");
      setAiKeyPoints("");
      setAiTone("");
      setConfirmDiscardAi(false);
      setIsAiOpen(false);
      setSuccessMessage(`Saved draft #${saved.id}: "${saved.subject}".`);
      setError(null);
    } catch (err) {
      setAiError(
        err instanceof Error && err.message
          ? `${err.message} Your draft has been preserved so you can retry.`
          : "Unable to save draft. Your draft has been preserved so you can retry."
      );
      try {
        const receiptsRes = await fetch("/api/emails/receipts");
        if (receiptsRes.ok) {
          setReceipts(await receiptsRes.json());
        }
      } catch {
        // Ignore secondary refresh error.
      }
    } finally {
      setIsSavingAi(false);
    }
  }

  function requestCloseAiPanel() {
    if (isGenerating || isSavingAi) return;
    if (aiDraft && !confirmDiscardAi) {
      setConfirmDiscardAi(true);
      return;
    }
    setIsAiOpen(false);
    setAiRecipient("");
    setAiPurpose("");
    setAiKeyPoints("");
    setAiTone("");
    setAiDraft(null);
    setAiExecutionId(null);
    setAiError(null);
    setConfirmDiscardAi(false);
  }

  async function startEditingDraft(draftId: number) {
    if (pendingActionIds[draftId]) return;
    if (editingId !== null && editingId !== draftId && hasUnsavedEditChanges()) {
      setError(
        "Please save or cancel your current draft edits before opening another draft."
      );
      return;
    }

    setConfirmDeleteId(null);
    setViewingId(null);
    setConfirmDiscardEdit(false);
    setEditError(null);
    setSuccessMessage(null);
    setPendingActionIds((prev) => ({ ...prev, [draftId]: "loading" }));

    try {
      const response = await fetch(`/api/emails/${draftId}`);
      if (!response.ok) {
        let detail = `Failed to load draft (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      const fresh: EmailDraftRecord = await response.json();
      setEditingId(fresh.id);
      setEditOriginal(fresh);
      setEditForm({
        recipient: fresh.recipient,
        cc: fresh.cc ?? "",
        subject: fresh.subject,
        body: fresh.body,
      });
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to open draft for editing."
      );
    } finally {
      setPendingActionIds((prev) => {
        const next = { ...prev };
        delete next[draftId];
        return next;
      });
    }
  }

  function hasUnsavedEditChanges(): boolean {
    if (!editForm || !editOriginal) return false;
    return (
      editForm.recipient.trim() !== editOriginal.recipient ||
      (editForm.cc.trim() || null) !== editOriginal.cc ||
      editForm.subject.trim() !== editOriginal.subject ||
      editForm.body !== editOriginal.body
    );
  }

  function requestCancelEdit() {
    if (editingId !== null && pendingActionIds[editingId]) return;
    if (hasUnsavedEditChanges() && !confirmDiscardEdit) {
      setConfirmDiscardEdit(true);
      return;
    }
    setEditingId(null);
    setEditForm(null);
    setEditOriginal(null);
    setEditError(null);
    setConfirmDiscardEdit(false);
  }

  async function handleSaveEdit(draftId: number) {
    if (pendingActionIds[draftId] || !editForm || !editOriginal) return;

    const trimmedRecipient = editForm.recipient.trim();
    const trimmedSubject = editForm.subject.trim();
    const trimmedBody = editForm.body.trim();

    if (!trimmedRecipient) {
      setEditError("Recipient cannot be empty.");
      return;
    }
    if (!trimmedSubject) {
      setEditError("Subject cannot be empty.");
      return;
    }
    if (!trimmedBody) {
      setEditError("Email body cannot be empty.");
      return;
    }

    const nextCc = editForm.cc.trim() || null;
    const patchPayload: Partial<{
      recipient: string;
      cc: string | null;
      subject: string;
      body: string;
    }> = {};

    if (trimmedRecipient !== editOriginal.recipient) {
      patchPayload.recipient = trimmedRecipient;
    }
    if (nextCc !== editOriginal.cc) {
      patchPayload.cc = nextCc;
    }
    if (trimmedSubject !== editOriginal.subject) {
      patchPayload.subject = trimmedSubject;
    }
    if (editForm.body !== editOriginal.body) {
      patchPayload.body = editForm.body;
    }

    if (Object.keys(patchPayload).length === 0) {
      setEditingId(null);
      setEditForm(null);
      setEditOriginal(null);
      setEditError(null);
      return;
    }

    setPendingActionIds((prev) => ({ ...prev, [draftId]: "saving" }));
    setEditError(null);

    try {
      const response = await fetch(`/api/emails/${draftId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patchPayload),
      });

      if (!response.ok) {
        let detail = `Failed to update draft (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      const updated: EmailDraftRecord = await response.json();
      await refreshDrafts();
      setEditingId(null);
      setEditForm(null);
      setEditOriginal(null);
      setConfirmDiscardEdit(false);
      setSuccessMessage(`Updated draft #${updated.id}: "${updated.subject}".`);
    } catch (err) {
      setEditError(
        err instanceof Error && err.message
          ? `${err.message} Your edits are preserved so you can retry.`
          : "Unable to save changes. Your edits are preserved so you can retry."
      );
    } finally {
      setPendingActionIds((prev) => {
        const next = { ...prev };
        delete next[draftId];
        return next;
      });
    }
  }

  async function handleDeleteDraft(draftId: number) {
    if (pendingActionIds[draftId]) return;

    setPendingActionIds((prev) => ({ ...prev, [draftId]: "deleting" }));
    setError(null);
    setSuccessMessage(null);

    try {
      const response = await fetch(`/api/emails/${draftId}`, {
        method: "DELETE",
      });

      if (!response.ok) {
        let detail = `Failed to delete draft (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      setDrafts((prev) => prev.filter((item) => item.id !== draftId));
      if (confirmDeleteId === draftId) setConfirmDeleteId(null);
      if (viewingId === draftId) setViewingId(null);
      if (editingId === draftId) {
        setEditingId(null);
        setEditForm(null);
        setEditOriginal(null);
        setEditError(null);
      }
      setSuccessMessage(`Deleted draft #${draftId}.`);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to delete draft."
      );
    } finally {
      setPendingActionIds((prev) => {
        const next = { ...prev };
        delete next[draftId];
        return next;
      });
    }
  }

  async function handleCopyEmail(draft: EmailDraftRecord) {
    try {
      if (!navigator.clipboard || !navigator.clipboard.writeText) {
        throw new Error("Clipboard API unavailable.");
      }
      await navigator.clipboard.writeText(formatEmailText(draft));
      setExportFeedback((prev) => ({
        ...prev,
        [draft.id]: {
          type: "success",
          message: "Copied email to clipboard.",
        },
      }));
    } catch {
      setExportFeedback((prev) => ({
        ...prev,
        [draft.id]: {
          type: "error",
          message: "Clipboard permission denied or unavailable.",
        },
      }));
    }
  }

  function handleDownloadEmail(draft: EmailDraftRecord, format: "txt" | "md") {
    if (downloadingIds[draft.id]) return;

    setDownloadingIds((prev) => ({ ...prev, [draft.id]: true }));
    try {
      const { filename, blob } = createEmailExportBlob(draft, format);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);

      setExportFeedback((prev) => ({
        ...prev,
        [draft.id]: {
          type: "success",
          message: `Downloaded ${filename}`,
        },
      }));
    } catch {
      setExportFeedback((prev) => ({
        ...prev,
        [draft.id]: {
          type: "error",
          message: "Failed to export email draft.",
        },
      }));
    } finally {
      window.setTimeout(() => {
        setDownloadingIds((prev) => {
          const next = { ...prev };
          delete next[draft.id];
          return next;
        });
      }, 400);
    }
  }

  return (
    <section
      id="email-section"
      className="saved-tasks-section"
      aria-label="Email drafts"
    >
      <div className="saved-tasks-header">
        <div className="docs-header-left">
          <h2 className="plan-title">Email Drafts</h2>
          <span className="saved-count">{drafts.length} saved</span>
        </div>
        <button
          type="button"
          className="ai-doc-button"
          onClick={() => {
            if (isAiOpen) {
              requestCloseAiPanel();
            } else {
              setIsAiOpen(true);
              setAiError(null);
              setConfirmDiscardAi(false);
              setSuccessMessage(null);
            }
          }}
          disabled={isGenerating || isSavingAi}
        >
          {isAiOpen ? "Close AI Draft" : "Generate Email with AI"}
        </button>
      </div>

      {successMessage && (
        <div className="doc-download-success" role="status">
          {successMessage}
        </div>
      )}

      {isAiOpen && (
        <div className="doc-form-panel">
          <p className="approval-heading">
            Draft an email with Sarvam 105B (drafting only — never sends)
          </p>
          <form onSubmit={handleGenerateSubmit} noValidate>
            <div className="approval-grid">
              <div className="approval-row">
                <label className="field" htmlFor="email-ai-recipient">
                  <span className="field-label">
                    Recipient or recipient context
                  </span>
                  <input
                    id="email-ai-recipient"
                    name="recipient"
                    type="text"
                    className="field-input"
                    placeholder="e.g. Prof. Sharma or prof@example.edu"
                    value={aiRecipient}
                    onChange={(e) => {
                      setAiRecipient(e.target.value);
                      if (aiError) setAiError(null);
                    }}
                    disabled={isGenerating || isSavingAi}
                  />
                </label>

                <label className="field" htmlFor="email-ai-tone">
                  <span className="field-label">Tone (optional)</span>
                  <input
                    id="email-ai-tone"
                    name="tone"
                    type="text"
                    className="field-input"
                    placeholder="e.g. polite, formal"
                    value={aiTone}
                    onChange={(e) => setAiTone(e.target.value)}
                    disabled={isGenerating || isSavingAi}
                  />
                </label>
              </div>

              <label className="field" htmlFor="email-ai-purpose">
                <span className="field-label">Purpose of the email *</span>
                <input
                  id="email-ai-purpose"
                  name="purpose"
                  type="text"
                  className="field-input"
                  placeholder="e.g. Request a 24-hour extension on the assignment"
                  value={aiPurpose}
                  onChange={(e) => {
                    setAiPurpose(e.target.value);
                    if (aiError) setAiError(null);
                  }}
                  disabled={isGenerating || isSavingAi}
                />
              </label>

              <label className="field" htmlFor="email-ai-keypoints">
                <span className="field-label">Key points (optional)</span>
                <textarea
                  id="email-ai-keypoints"
                  name="key_points"
                  className="field-input field-textarea"
                  rows={2}
                  placeholder="Bullet points or details to include..."
                  value={aiKeyPoints}
                  onChange={(e) => setAiKeyPoints(e.target.value)}
                  disabled={isGenerating || isSavingAi}
                />
              </label>
            </div>

            <div className="saved-task-actions">
              <button
                type="submit"
                className="ai-doc-button"
                disabled={isGenerating || isSavingAi}
              >
                {isGenerating
                  ? "Generating..."
                  : aiDraft
                    ? "Regenerate"
                    : "Generate Draft"}
              </button>
              {!confirmDiscardAi ? (
                <button
                  type="button"
                  className="delete-confirm-cancel"
                  onClick={requestCloseAiPanel}
                  disabled={isGenerating || isSavingAi}
                >
                  Cancel
                </button>
              ) : (
                <div className="delete-confirm">
                  <span className="delete-confirm-text">
                    Discard unsaved draft?
                  </span>
                  <button
                    type="button"
                    className="delete-confirm-yes"
                    onClick={requestCloseAiPanel}
                  >
                    Yes, discard
                  </button>
                  <button
                    type="button"
                    className="delete-confirm-cancel"
                    onClick={() => setConfirmDiscardAi(false)}
                  >
                    Keep editing
                  </button>
                </div>
              )}
            </div>
          </form>

          {isGenerating && (
            <div className="loading-banner" role="status" aria-live="polite">
              <span className="spinner" aria-hidden="true" />
              <span>Generating email draft with Sarvam 105B...</span>
            </div>
          )}

          {aiError && (
            <div className="step-error" role="alert">
              {aiError}
            </div>
          )}

          {aiDraft && !isGenerating && (
            <div className="ai-draft-review">
              <p className="approval-heading">
                Review and edit draft before saving (not yet saved)
              </p>
              <div className="approval-grid">
                <div className="approval-row">
                  <label className="field" htmlFor="email-save-recipient">
                    <span className="field-label">Recipient *</span>
                    <input
                      id="email-save-recipient"
                      name="recipient"
                      type="text"
                      className="field-input"
                      placeholder="Recipient name or email"
                      value={aiDraft.recipient}
                      onChange={(e) => {
                        setAiDraft({ ...aiDraft, recipient: e.target.value });
                        if (aiError) setAiError(null);
                      }}
                      disabled={isSavingAi}
                    />
                  </label>

                  <label className="field" htmlFor="email-save-cc">
                    <span className="field-label">CC (optional)</span>
                    <input
                      id="email-save-cc"
                      name="cc"
                      type="text"
                      className="field-input"
                      placeholder="Optional CC"
                      value={aiDraft.cc}
                      onChange={(e) =>
                        setAiDraft({ ...aiDraft, cc: e.target.value })
                      }
                      disabled={isSavingAi}
                    />
                  </label>
                </div>

                <label className="field" htmlFor="email-save-subject">
                  <span className="field-label">Subject *</span>
                  <input
                    id="email-save-subject"
                    name="subject"
                    type="text"
                    className="field-input"
                    value={aiDraft.subject}
                    onChange={(e) => {
                      setAiDraft({ ...aiDraft, subject: e.target.value });
                      if (aiError) setAiError(null);
                    }}
                    disabled={isSavingAi}
                  />
                </label>

                <label className="field" htmlFor="email-save-body">
                  <span className="field-label">Email Body *</span>
                  <textarea
                    id="email-save-body"
                    name="body"
                    className="field-input field-textarea"
                    rows={6}
                    value={aiDraft.body}
                    onChange={(e) => {
                      setAiDraft({ ...aiDraft, body: e.target.value });
                      if (aiError) setAiError(null);
                    }}
                    disabled={isSavingAi}
                  />
                </label>
              </div>

              <div className="saved-task-actions">
                <button
                  type="button"
                  className="save-button"
                  onClick={handleSaveAiDraft}
                  disabled={isSavingAi || isGenerating}
                >
                  {isSavingAi ? "Saving..." : "Save Draft"}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {loading && (
        <p className="saved-empty">Loading saved email drafts from SQLite...</p>
      )}

      {error && (
        <div className="error-banner" role="alert">
          <strong>Email draft error:</strong> {error}
        </div>
      )}

      {!loading && drafts.length === 0 && (
        <div className="empty-state-card">
          <p className="empty-state-title">Start by creating an email draft</p>
          <p className="empty-state-desc">
            Click &ldquo;Generate Email with AI&rdquo; above to compose a reviewable draft.
          </p>
        </div>
      )}

      {!loading && drafts.length > 0 && (
        <ul className="saved-tasks-list">
          {drafts.map((draft) => {
            const pendingAction = pendingActionIds[draft.id];
            const isBusy = Boolean(pendingAction);
            const isViewing = viewingId === draft.id;
            const isEditing = editingId === draft.id && editForm !== null;
            const isConfirmingDelete = confirmDeleteId === draft.id;
            const isDownloading = Boolean(downloadingIds[draft.id]);

            return (
              <li key={draft.id} className="doc-card">
                <div className="saved-task-header-row">
                  <div className="saved-task-top">
                    <span className="doc-id">#{draft.id}</span>
                    <h3 className="step-title">{draft.subject}</h3>
                  </div>
                  <span className="badge badge-email-draft">Draft</span>
                </div>

                {!isEditing ? (
                  <>
                    <p className="doc-timestamp">
                      To: <strong>{draft.recipient}</strong>
                      {draft.cc ? ` · CC: ${draft.cc}` : ""} · Updated:{" "}
                      {formatTimestamp(draft.updated_at)}
                    </p>

                    {isViewing ? (
                      <div className="doc-reader-panel">
                        <div className="doc-full-content">
                          {draft.body && draft.body.trim()
                            ? draft.body
                            : "No content."}
                        </div>
                        <div className="doc-reader-downloads">
                          <button
                            type="button"
                            className="view-button"
                            onClick={() => handleCopyEmail(draft)}
                            disabled={isBusy}
                          >
                            Copy Email
                          </button>
                          <button
                            type="button"
                            className="download-button"
                            onClick={() => handleDownloadEmail(draft, "txt")}
                            disabled={isBusy || isDownloading}
                          >
                            Download .txt
                          </button>
                          <button
                            type="button"
                            className="download-button"
                            onClick={() => handleDownloadEmail(draft, "md")}
                            disabled={isBusy || isDownloading}
                          >
                            Download .md
                          </button>
                        </div>
                      </div>
                    ) : (
                      <p className="step-description">
                        {buildBodyPreview(draft.body)}
                      </p>
                    )}

                    {exportFeedback[draft.id] && (
                      <div
                        className={
                          exportFeedback[draft.id].type === "success"
                            ? "doc-download-success"
                            : "step-error"
                        }
                        role="status"
                      >
                        {exportFeedback[draft.id].message}
                      </div>
                    )}

                    <div className="saved-task-actions">
                      <button
                        type="button"
                        className="view-button"
                        onClick={() =>
                          setViewingId(isViewing ? null : draft.id)
                        }
                        disabled={isBusy}
                      >
                        {isViewing ? "Close" : "View"}
                      </button>

                      <button
                        type="button"
                        className="view-button"
                        onClick={() => handleCopyEmail(draft)}
                        disabled={isBusy}
                      >
                        Copy Email
                      </button>

                      <button
                        type="button"
                        className="download-button"
                        onClick={() => handleDownloadEmail(draft, "txt")}
                        disabled={isBusy || isDownloading}
                      >
                        Download .txt
                      </button>

                      <button
                        type="button"
                        className="download-button"
                        onClick={() => handleDownloadEmail(draft, "md")}
                        disabled={isBusy || isDownloading}
                      >
                        Download .md
                      </button>

                      <button
                        type="button"
                        className="edit-button"
                        onClick={() => startEditingDraft(draft.id)}
                        disabled={isBusy}
                      >
                        {pendingAction === "loading"
                          ? "Opening..."
                          : "Open / Edit"}
                      </button>

                      {!isConfirmingDelete ? (
                        <button
                          type="button"
                          className="delete-button"
                          onClick={() => setConfirmDeleteId(draft.id)}
                          disabled={isBusy}
                        >
                          Delete
                        </button>
                      ) : (
                        <div className="delete-confirm">
                          <span className="delete-confirm-text">
                            Delete this draft?
                          </span>
                          <button
                            type="button"
                            className="delete-confirm-yes"
                            onClick={() => handleDeleteDraft(draft.id)}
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
                  </>
                ) : (
                  <div className="edit-panel">
                    <div className="approval-grid">
                      <div className="approval-row">
                        <label
                          className="field"
                          htmlFor={`email-edit-recipient-${draft.id}`}
                        >
                          <span className="field-label">Recipient *</span>
                          <input
                            id={`email-edit-recipient-${draft.id}`}
                            name="recipient"
                            type="text"
                            className="field-input"
                            value={editForm.recipient}
                            onChange={(e) => {
                              setEditForm({
                                ...editForm,
                                recipient: e.target.value,
                              });
                              if (editError) setEditError(null);
                              if (confirmDiscardEdit)
                                setConfirmDiscardEdit(false);
                            }}
                            disabled={isBusy}
                          />
                        </label>

                        <label
                          className="field"
                          htmlFor={`email-edit-cc-${draft.id}`}
                        >
                          <span className="field-label">CC (optional)</span>
                          <input
                            id={`email-edit-cc-${draft.id}`}
                            name="cc"
                            type="text"
                            className="field-input"
                            value={editForm.cc}
                            onChange={(e) => {
                              setEditForm({ ...editForm, cc: e.target.value });
                              if (confirmDiscardEdit)
                                setConfirmDiscardEdit(false);
                            }}
                            disabled={isBusy}
                          />
                        </label>
                      </div>

                      <label
                        className="field"
                        htmlFor={`email-edit-subject-${draft.id}`}
                      >
                        <span className="field-label">Subject *</span>
                        <input
                          id={`email-edit-subject-${draft.id}`}
                          name="subject"
                          type="text"
                          className="field-input"
                          value={editForm.subject}
                          onChange={(e) => {
                            setEditForm({
                              ...editForm,
                              subject: e.target.value,
                            });
                            if (editError) setEditError(null);
                            if (confirmDiscardEdit)
                              setConfirmDiscardEdit(false);
                          }}
                          disabled={isBusy}
                        />
                      </label>

                      <label
                        className="field"
                        htmlFor={`email-edit-body-${draft.id}`}
                      >
                        <span className="field-label">Email Body *</span>
                        <textarea
                          id={`email-edit-body-${draft.id}`}
                          name="body"
                          className="field-input field-textarea"
                          rows={6}
                          value={editForm.body}
                          onChange={(e) => {
                            setEditForm({ ...editForm, body: e.target.value });
                            if (editError) setEditError(null);
                            if (confirmDiscardEdit)
                              setConfirmDiscardEdit(false);
                          }}
                          disabled={isBusy}
                        />
                      </label>
                    </div>

                    {editError && (
                      <div className="step-error" role="alert">
                        {editError}
                      </div>
                    )}

                    <div className="saved-task-actions">
                      <button
                        type="button"
                        className="save-button"
                        onClick={() => handleSaveEdit(draft.id)}
                        disabled={isBusy}
                      >
                        {pendingAction === "saving"
                          ? "Saving..."
                          : "Save changes"}
                      </button>

                      {!confirmDiscardEdit ? (
                        <button
                          type="button"
                          className="delete-confirm-cancel"
                          onClick={requestCancelEdit}
                          disabled={isBusy}
                        >
                          Cancel
                        </button>
                      ) : (
                        <div className="delete-confirm">
                          <span className="delete-confirm-text">
                            Discard unsaved changes?
                          </span>
                          <button
                            type="button"
                            className="delete-confirm-yes"
                            onClick={requestCancelEdit}
                          >
                            Yes, discard
                          </button>
                          <button
                            type="button"
                            className="delete-confirm-cancel"
                            onClick={() => setConfirmDiscardEdit(false)}
                          >
                            Keep editing
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {receipts.length > 0 && (
        <div className="doc-receipts-section">
          <div className="saved-tasks-header">
            <h3 className="doc-receipts-title">Email Execution Receipts</h3>
            <span className="saved-count">{receipts.length} recorded</span>
          </div>
          <ul className="saved-tasks-list">
            {receipts.map((receipt) => {
              const receiptClass =
                receipt.generation_status === "failed" ||
                receipt.save_status === "failed"
                  ? "doc-receipt-failed"
                  : receipt.save_status === "saved"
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
                          receipt.generation_status === "succeeded"
                            ? "badge-status-completed"
                            : "badge-receipt-failed"
                        }`}
                      >
                        Gen: {receipt.generation_status}
                      </span>
                      <span
                        className={`badge ${
                          receipt.save_status === "saved"
                            ? "badge-status-completed"
                            : receipt.save_status === "pending"
                              ? "badge-status-pending"
                              : "badge-receipt-failed"
                        }`}
                      >
                        Save: {receipt.save_status}
                      </span>
                    </div>
                  </div>

                  <dl className="receipt-details doc-receipt-meta">
                    <div>
                      <dt>Purpose</dt>
                      <dd>{receipt.purpose}</dd>
                    </div>
                    <div>
                      <dt>Recipient Context</dt>
                      <dd>{receipt.recipient_context ?? "None"}</dd>
                    </div>
                    <div>
                      <dt>Generated Subject</dt>
                      <dd>{receipt.generated_subject ?? "None"}</dd>
                    </div>
                    <div>
                      <dt>Saved Draft ID</dt>
                      <dd>
                        {receipt.saved_email_id !== null
                          ? `#${receipt.saved_email_id}`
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
