import { FormEvent, useEffect, useState } from "react";
import { createDocumentExportBlob } from "../utils/exportFormats";

type DocumentType = "note" | "document";
type GenerationStatus = "succeeded" | "failed";
type SaveStatus = "pending" | "saved" | "failed" | "not_attempted";

interface DocumentRecord {
  id: number;
  title: string;
  content: string | null;
  document_type: DocumentType;
  created_at: string;
  updated_at: string;
}

interface DocumentReceipt {
  execution_id: string;
  instruction: string;
  generation_status: GenerationStatus;
  generated_title: string | null;
  document_type: DocumentType | null;
  saved_document_id: number | null;
  save_status: SaveStatus;
  error_message: string | null;
  executed_at: string;
}

interface GenerateWithReceiptResponse {
  title: string;
  content: string;
  document_type: DocumentType;
  receipt: DocumentReceipt;
}

interface ExecuteDocumentResponse {
  document: DocumentRecord;
  receipt: DocumentReceipt;
}

interface DocumentDraft {
  title: string;
  content: string;
  document_type: DocumentType;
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

function buildPreview(content: string | null, maxLength = 140): string {
  if (!content || !content.trim()) return "No content.";
  const normalized = content.trim().replace(/\s+/g, " ");
  if (normalized.length <= maxLength) return normalized;
  return `${normalized.slice(0, maxLength)}...`;
}

export default function DocumentsSection() {
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [isCreating, setIsCreating] = useState(false);
  const [createDraft, setCreateDraft] = useState<DocumentDraft>({
    title: "",
    content: "",
    document_type: "note",
  });
  const [createError, setCreateError] = useState<string | null>(null);
  const [isSubmittingCreate, setIsSubmittingCreate] = useState(false);

  const [isAiOpen, setIsAiOpen] = useState(false);
  const [aiInstruction, setAiInstruction] = useState("");
  const [aiDraft, setAiDraft] = useState<DocumentDraft | null>(null);
  const [aiExecutionId, setAiExecutionId] = useState<string | null>(null);
  const [isGeneratingAi, setIsGeneratingAi] = useState(false);
  const [isSavingAi, setIsSavingAi] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);
  const [receipts, setReceipts] = useState<DocumentReceipt[]>([]);

  const [viewingId, setViewingId] = useState<number | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState<DocumentDraft | null>(null);
  const [editError, setEditError] = useState<string | null>(null);

  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [pendingActionIds, setPendingActionIds] = useState<
    Record<number, "saving" | "deleting">
  >({});
  const [downloadFeedback, setDownloadFeedback] = useState<
    Record<number, { type: "success" | "error"; message: string }>
  >({});

  useEffect(() => {
    let isMounted = true;

    async function loadDocuments() {
      try {
        const [docsRes, receiptsRes] = await Promise.all([
          fetch("/api/documents"),
          fetch("/api/documents/receipts"),
        ]);
        if (!docsRes.ok) {
          throw new Error(`HTTP ${docsRes.status}`);
        }
        const docsData: DocumentRecord[] = await docsRes.json();
        const receiptsData: DocumentReceipt[] = receiptsRes.ok
          ? await receiptsRes.json()
          : [];
        if (isMounted) {
          setDocuments(docsData);
          setReceipts(receiptsData);
          setError(null);
        }
      } catch (err) {
        if (isMounted) {
          setError(
            err instanceof Error && err.message
              ? err.message
              : "Unable to load documents."
          );
        }
      } finally {
        if (isMounted) {
          setLoading(false);
        }
      }
    }

    loadDocuments();
    return () => {
      isMounted = false;
    };
  }, []);

  async function handleCreateSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSubmittingCreate) return;

    const trimmedTitle = createDraft.title.trim();
    if (!trimmedTitle) {
      setCreateError("Title is required.");
      return;
    }

    setIsSubmittingCreate(true);
    setCreateError(null);

    try {
      const response = await fetch("/api/documents", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: trimmedTitle,
          content: createDraft.content.trim() ? createDraft.content : null,
          document_type: createDraft.document_type,
        }),
      });

      if (!response.ok) {
        let detail = `Failed to create document (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      const created: DocumentRecord = await response.json();
      setDocuments((prev) => [created, ...prev]);
      setCreateDraft({ title: "", content: "", document_type: "note" });
      setIsCreating(false);
      setError(null);
    } catch (err) {
      setCreateError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to create document."
      );
    } finally {
      setIsSubmittingCreate(false);
    }
  }

  async function runAiGeneration() {
    if (isGeneratingAi || isSavingAi) return;

    const trimmedInstruction = aiInstruction.trim();
    if (!trimmedInstruction) {
      setAiError("Please enter an instruction before generating.");
      return;
    }

    setIsGeneratingAi(true);
    setAiError(null);

    try {
      const response = await fetch("/api/documents/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ instruction: trimmedInstruction }),
      });

      if (!response.ok) {
        let detail = `Failed to generate draft (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      const generated: GenerateWithReceiptResponse = await response.json();
      setAiDraft({
        title: generated.title,
        content: generated.content,
        document_type: generated.document_type,
      });
      setAiExecutionId(generated.receipt.execution_id);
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
          : "Unable to generate document."
      );
      try {
        const receiptsRes = await fetch("/api/documents/receipts");
        if (receiptsRes.ok) {
          setReceipts(await receiptsRes.json());
        }
      } catch {
        // Ignore secondary refresh error.
      }
    } finally {
      setIsGeneratingAi(false);
    }
  }

  async function handleAiGenerateSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await runAiGeneration();
  }

  async function handleSaveAiDraft() {
    if (isSavingAi || isGeneratingAi || !aiDraft || !aiExecutionId) return;

    const trimmedTitle = aiDraft.title.trim();
    if (!trimmedTitle) {
      setAiError("Title cannot be empty before saving.");
      return;
    }

    setIsSavingAi(true);
    setAiError(null);

    try {
      const response = await fetch("/api/documents/execute", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          execution_id: aiExecutionId,
          approved: true,
          title: trimmedTitle,
          content: aiDraft.content.trim() ? aiDraft.content : null,
          document_type: aiDraft.document_type,
        }),
      });

      if (!response.ok) {
        let detail = `Failed to save document (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      const executed: ExecuteDocumentResponse = await response.json();
      setDocuments((prev) => [executed.document, ...prev]);
      setReceipts((prev) => [
        executed.receipt,
        ...prev.filter(
          (item) => item.execution_id !== executed.receipt.execution_id
        ),
      ]);
      setAiDraft(null);
      setAiExecutionId(null);
      setAiInstruction("");
      setIsAiOpen(false);
      setError(null);
    } catch (err) {
      setAiError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to save generated document. Your draft is preserved so you can retry."
      );
      try {
        const receiptsRes = await fetch("/api/documents/receipts");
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

  function closeAiPanel() {
    if (isGeneratingAi || isSavingAi) return;
    setIsAiOpen(false);
    setAiInstruction("");
    setAiDraft(null);
    setAiExecutionId(null);
    setAiError(null);
  }

  function startEditing(doc: DocumentRecord) {
    setConfirmDeleteId(null);
    setViewingId(null);
    setEditingId(doc.id);
    setEditDraft({
      title: doc.title,
      content: doc.content ?? "",
      document_type: doc.document_type,
    });
    setEditError(null);
  }

  function cancelEditing() {
    setEditingId(null);
    setEditDraft(null);
    setEditError(null);
  }

  async function handleSaveEdit(doc: DocumentRecord) {
    if (pendingActionIds[doc.id] || !editDraft) return;

    const trimmedTitle = editDraft.title.trim();
    if (!trimmedTitle) {
      setEditError("Title cannot be empty.");
      return;
    }

    const nextContent = editDraft.content.trim() ? editDraft.content : null;
    const patchPayload: Partial<{
      title: string;
      content: string | null;
      document_type: DocumentType;
    }> = {};

    if (trimmedTitle !== doc.title) {
      patchPayload.title = trimmedTitle;
    }
    if (nextContent !== doc.content) {
      patchPayload.content = nextContent;
    }
    if (editDraft.document_type !== doc.document_type) {
      patchPayload.document_type = editDraft.document_type;
    }

    if (Object.keys(patchPayload).length === 0) {
      cancelEditing();
      return;
    }

    setPendingActionIds((prev) => ({ ...prev, [doc.id]: "saving" }));
    setEditError(null);

    try {
      const response = await fetch(`/api/documents/${doc.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patchPayload),
      });

      if (!response.ok) {
        let detail = `Failed to update document (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      const updated: DocumentRecord = await response.json();
      setDocuments((prev) =>
        prev.map((item) => (item.id === updated.id ? updated : item))
      );
      cancelEditing();
    } catch (err) {
      setEditError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to save changes."
      );
    } finally {
      setPendingActionIds((prev) => {
        const next = { ...prev };
        delete next[doc.id];
        return next;
      });
    }
  }

  async function handleDelete(docId: number) {
    if (pendingActionIds[docId]) return;

    setPendingActionIds((prev) => ({ ...prev, [docId]: "deleting" }));
    setError(null);

    try {
      const response = await fetch(`/api/documents/${docId}`, {
        method: "DELETE",
      });

      if (!response.ok) {
        let detail = `Failed to delete document (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      setDocuments((prev) => prev.filter((item) => item.id !== docId));
      if (confirmDeleteId === docId) setConfirmDeleteId(null);
      if (viewingId === docId) setViewingId(null);
      if (editingId === docId) cancelEditing();
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to delete document."
      );
    } finally {
      setPendingActionIds((prev) => {
        const next = { ...prev };
        delete next[docId];
        return next;
      });
    }
  }

  function handleDownloadDocument(doc: DocumentRecord, format: "txt" | "md") {
    try {
      const { filename, blob } = createDocumentExportBlob(doc, format);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);

      setDownloadFeedback((prev) => ({
        ...prev,
        [doc.id]: {
          type: "success",
          message: `Downloaded ${filename}`,
        },
      }));
    } catch {
      setDownloadFeedback((prev) => ({
        ...prev,
        [doc.id]: {
          type: "error",
          message: "Failed to export document.",
        },
      }));
    }
  }

  return (
    <section
      id="documents-section"
      className="saved-tasks-section"
      aria-label="Documents and notes"
    >
      <div className="saved-tasks-header">
        <div className="docs-header-left">
          <h2 className="plan-title">Documents &amp; Notes</h2>
          <span className="saved-count">{documents.length} total</span>
        </div>
        <div className="docs-header-actions">
          <button
            type="button"
            className="ai-doc-button"
            onClick={() => {
              if (isAiOpen) {
                closeAiPanel();
              } else {
                setIsCreating(false);
                setCreateError(null);
                setIsAiOpen(true);
                setAiError(null);
              }
            }}
            disabled={isSubmittingCreate || isGeneratingAi || isSavingAi}
          >
            {isAiOpen ? "Close AI" : "Generate with AI"}
          </button>
          <button
            type="button"
            className="create-doc-button"
            onClick={() => {
              setIsAiOpen(false);
              setIsCreating((prev) => !prev);
              setCreateError(null);
            }}
            disabled={isSubmittingCreate || isGeneratingAi || isSavingAi}
          >
            {isCreating ? "Close Form" : "Create New"}
          </button>
        </div>
      </div>

      {isAiOpen && (
        <div className="doc-form-panel">
          <p className="approval-heading">
            Generate a note or document with Sarvam 105B
          </p>
          <form onSubmit={handleAiGenerateSubmit} noValidate>
            <label className="field" htmlFor="doc-ai-instruction">
              <span className="field-label">Instruction</span>
              <textarea
                id="doc-ai-instruction"
                name="instruction"
                className="field-input field-textarea"
                rows={2}
                placeholder='e.g. "Create notes about operating systems for my exam."'
                value={aiInstruction}
                onChange={(e) => {
                  setAiInstruction(e.target.value);
                  if (aiError) setAiError(null);
                }}
                disabled={isGeneratingAi || isSavingAi}
              />
            </label>

            <div className="saved-task-actions">
              <button
                type="submit"
                className="ai-doc-button"
                disabled={isGeneratingAi || isSavingAi}
              >
                {isGeneratingAi
                  ? "Generating..."
                  : aiDraft
                    ? "Regenerate"
                    : "Generate"}
              </button>
              <button
                type="button"
                className="delete-confirm-cancel"
                onClick={closeAiPanel}
                disabled={isGeneratingAi || isSavingAi}
              >
                Cancel
              </button>
            </div>
          </form>

          {isGeneratingAi && (
            <div className="loading-banner" role="status" aria-live="polite">
              <span className="spinner" aria-hidden="true" />
              <span>Generating draft with Sarvam 105B...</span>
            </div>
          )}

          {aiError && (
            <div className="step-error" role="alert">
              {aiError}
            </div>
          )}

          {aiDraft && !isGeneratingAi && (
            <div className="ai-draft-review">
              <p className="approval-heading">
                Review and edit before saving (not yet saved)
              </p>
              <div className="approval-grid">
                <div className="approval-row">
                  <label className="field" htmlFor="doc-ai-title">
                    <span className="field-label">Title</span>
                    <input
                      id="doc-ai-title"
                      name="title"
                      type="text"
                      className="field-input"
                      value={aiDraft.title}
                      onChange={(e) => {
                        setAiDraft({ ...aiDraft, title: e.target.value });
                        if (aiError) setAiError(null);
                      }}
                      disabled={isSavingAi}
                    />
                  </label>

                  <label className="field" htmlFor="doc-ai-type">
                    <span className="field-label">Type</span>
                    <select
                      id="doc-ai-type"
                      name="document_type"
                      className="field-input"
                      value={aiDraft.document_type}
                      onChange={(e) =>
                        setAiDraft({
                          ...aiDraft,
                          document_type: e.target.value as DocumentType,
                        })
                      }
                      disabled={isSavingAi}
                    >
                      <option value="note">Note</option>
                      <option value="document">Document</option>
                    </select>
                  </label>
                </div>

                <label className="field" htmlFor="doc-ai-content">
                  <span className="field-label">Content</span>
                  <textarea
                    id="doc-ai-content"
                    name="content"
                    className="field-input field-textarea"
                    rows={6}
                    value={aiDraft.content}
                    onChange={(e) => {
                      setAiDraft({ ...aiDraft, content: e.target.value });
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
                  disabled={isSavingAi || isGeneratingAi}
                >
                  {isSavingAi ? "Saving..." : "Save"}
                </button>
                <button
                  type="button"
                  className="delete-confirm-cancel"
                  onClick={closeAiPanel}
                  disabled={isSavingAi || isGeneratingAi}
                >
                  Cancel
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {isCreating && (
        <form className="doc-form-panel" onSubmit={handleCreateSubmit} noValidate>
          <p className="approval-heading">Create a new note or document</p>
          <div className="approval-grid">
            <div className="approval-row">
              <label className="field" htmlFor="doc-create-title">
                <span className="field-label">Title</span>
                <input
                  id="doc-create-title"
                  name="title"
                  type="text"
                  className="field-input"
                  placeholder="Enter title"
                  value={createDraft.title}
                  onChange={(e) => {
                    setCreateDraft({ ...createDraft, title: e.target.value });
                    if (createError) setCreateError(null);
                  }}
                  disabled={isSubmittingCreate}
                />
              </label>

              <label className="field" htmlFor="doc-create-type">
                <span className="field-label">Type</span>
                <select
                  id="doc-create-type"
                  name="document_type"
                  className="field-input"
                  value={createDraft.document_type}
                  onChange={(e) =>
                    setCreateDraft({
                      ...createDraft,
                      document_type: e.target.value as DocumentType,
                    })
                  }
                  disabled={isSubmittingCreate}
                >
                  <option value="note">Note</option>
                  <option value="document">Document</option>
                </select>
              </label>
            </div>

            <label className="field" htmlFor="doc-create-content">
              <span className="field-label">Content</span>
              <textarea
                id="doc-create-content"
                name="content"
                className="field-input field-textarea"
                rows={4}
                placeholder="Write your note or document content..."
                value={createDraft.content}
                onChange={(e) =>
                  setCreateDraft({ ...createDraft, content: e.target.value })
                }
                disabled={isSubmittingCreate}
              />
            </label>
          </div>

          {createError && (
            <div className="step-error" role="alert">
              {createError}
            </div>
          )}

          <div className="saved-task-actions">
            <button
              type="submit"
              className="save-button"
              disabled={isSubmittingCreate}
            >
              {isSubmittingCreate ? "Creating..." : "Create"}
            </button>
            <button
              type="button"
              className="delete-confirm-cancel"
              onClick={() => {
                setIsCreating(false);
                setCreateError(null);
              }}
              disabled={isSubmittingCreate}
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      {loading && (
        <p className="saved-empty">Loading documents from SQLite...</p>
      )}

      {error && (
        <div className="error-banner" role="alert">
          <strong>Document error:</strong> {error}
        </div>
      )}

      {!loading && documents.length === 0 && (
        <div className="empty-state-card">
          <p className="empty-state-title">Your documents will appear here</p>
          <p className="empty-state-desc">
            Click &ldquo;Create New&rdquo; or &ldquo;Generate with AI&rdquo; above to draft your first note or document.
          </p>
        </div>
      )}

      {!loading && documents.length > 0 && (
        <ul className="saved-tasks-list">
          {documents.map((doc) => {
            const pendingAction = pendingActionIds[doc.id];
            const isBusy = Boolean(pendingAction);
            const isViewing = viewingId === doc.id;
            const isEditing = editingId === doc.id && editDraft !== null;
            const isConfirmingDelete = confirmDeleteId === doc.id;

            return (
              <li key={doc.id} className="doc-card">
                <div className="saved-task-header-row">
                  <div className="saved-task-top">
                    <span className="doc-id">#{doc.id}</span>
                    <h3 className="step-title">{doc.title}</h3>
                  </div>
                  <span
                    className={`badge ${
                      doc.document_type === "document"
                        ? "badge-doc-document"
                        : "badge-doc-note"
                    }`}
                  >
                    {doc.document_type === "document" ? "Document" : "Note"}
                  </span>
                </div>

                {!isEditing ? (
                  <>
                    <p className="doc-timestamp">
                      Last updated: {formatTimestamp(doc.updated_at)}
                    </p>

                    {isViewing ? (
                      <div className="doc-reader-panel">
                        <div className="doc-full-content">
                          {doc.content && doc.content.trim()
                            ? doc.content
                            : "No content."}
                        </div>
                        <div className="doc-reader-downloads">
                          <button
                            type="button"
                            className="download-button"
                            onClick={() => handleDownloadDocument(doc, "txt")}
                            disabled={isBusy}
                          >
                            Download .txt
                          </button>
                          <button
                            type="button"
                            className="download-button"
                            onClick={() => handleDownloadDocument(doc, "md")}
                            disabled={isBusy}
                          >
                            Download .md
                          </button>
                        </div>
                      </div>
                    ) : (
                      <p className="step-description">
                        {buildPreview(doc.content)}
                      </p>
                    )}

                    {downloadFeedback[doc.id] && (
                      <div
                        className={
                          downloadFeedback[doc.id].type === "success"
                            ? "doc-download-success"
                            : "step-error"
                        }
                        role="status"
                      >
                        {downloadFeedback[doc.id].message}
                      </div>
                    )}

                    <div className="saved-task-actions">
                      <button
                        type="button"
                        className="view-button"
                        onClick={() =>
                          setViewingId(isViewing ? null : doc.id)
                        }
                        disabled={isBusy}
                      >
                        {isViewing ? "Close" : "View"}
                      </button>

                      <button
                        type="button"
                        className="download-button"
                        onClick={() => handleDownloadDocument(doc, "txt")}
                        disabled={isBusy}
                      >
                        Download .txt
                      </button>

                      <button
                        type="button"
                        className="download-button"
                        onClick={() => handleDownloadDocument(doc, "md")}
                        disabled={isBusy}
                      >
                        Download .md
                      </button>

                      <button
                        type="button"
                        className="edit-button"
                        onClick={() => startEditing(doc)}
                        disabled={isBusy}
                      >
                        Edit
                      </button>

                      {!isConfirmingDelete ? (
                        <button
                          type="button"
                          className="delete-button"
                          onClick={() => setConfirmDeleteId(doc.id)}
                          disabled={isBusy}
                        >
                          Delete
                        </button>
                      ) : (
                        <div className="delete-confirm">
                          <span className="delete-confirm-text">
                            Delete this {doc.document_type}?
                          </span>
                          <button
                            type="button"
                            className="delete-confirm-yes"
                            onClick={() => handleDelete(doc.id)}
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
                          htmlFor={`doc-edit-title-${doc.id}`}
                        >
                          <span className="field-label">Title</span>
                          <input
                            id={`doc-edit-title-${doc.id}`}
                            name="title"
                            type="text"
                            className="field-input"
                            value={editDraft.title}
                            onChange={(e) => {
                              setEditDraft({
                                ...editDraft,
                                title: e.target.value,
                              });
                              if (editError) setEditError(null);
                            }}
                            disabled={isBusy}
                          />
                        </label>

                        <label
                          className="field"
                          htmlFor={`doc-edit-type-${doc.id}`}
                        >
                          <span className="field-label">Type</span>
                          <select
                            id={`doc-edit-type-${doc.id}`}
                            name="document_type"
                            className="field-input"
                            value={editDraft.document_type}
                            onChange={(e) => {
                              setEditDraft({
                                ...editDraft,
                                document_type: e.target.value as DocumentType,
                              });
                              if (editError) setEditError(null);
                            }}
                            disabled={isBusy}
                          >
                            <option value="note">Note</option>
                            <option value="document">Document</option>
                          </select>
                        </label>
                      </div>

                      <label
                        className="field"
                        htmlFor={`doc-edit-content-${doc.id}`}
                      >
                        <span className="field-label">Content</span>
                        <textarea
                          id={`doc-edit-content-${doc.id}`}
                          name="content"
                          className="field-input field-textarea"
                          rows={4}
                          value={editDraft.content}
                          onChange={(e) => {
                            setEditDraft({
                              ...editDraft,
                              content: e.target.value,
                            });
                            if (editError) setEditError(null);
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
                        onClick={() => handleSaveEdit(doc)}
                        disabled={isBusy}
                      >
                        {pendingAction === "saving" ? "Saving..." : "Save"}
                      </button>
                      <button
                        type="button"
                        className="delete-confirm-cancel"
                        onClick={cancelEditing}
                        disabled={isBusy}
                      >
                        Cancel
                      </button>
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
            <h3 className="doc-receipts-title">Document Execution Receipts</h3>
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
                      <dt>Instruction</dt>
                      <dd>{receipt.instruction}</dd>
                    </div>
                    <div>
                      <dt>Generated Title</dt>
                      <dd>{receipt.generated_title ?? "None"}</dd>
                    </div>
                    <div>
                      <dt>Saved Document ID</dt>
                      <dd>
                        {receipt.saved_document_id !== null
                          ? `#${receipt.saved_document_id}`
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
