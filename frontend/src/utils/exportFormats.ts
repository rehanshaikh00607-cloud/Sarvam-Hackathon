export type ExportFormat = "txt" | "md";

export interface ExportableDocument {
  id: number;
  title: string;
  content: string | null;
  document_type: "note" | "document";
}

export interface ExportableEmailDraft {
  id: number;
  recipient: string;
  cc: string | null;
  subject: string;
  body: string;
}

export function getExportMimeType(format: ExportFormat): string {
  return format === "md"
    ? "text/markdown;charset=utf-8"
    : "text/plain;charset=utf-8";
}

function sanitizeExportSlug(raw: string, fallback: string): string {
  const sanitized = raw
    .toLowerCase()
    .replace(/[/\\]+/g, "-")
    .replace(/\.\.+/g, "-")
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return sanitized || fallback;
}

export function buildSafeFilename(
  title: string,
  id: number,
  extension: ExportFormat
): string {
  return `${sanitizeExportSlug(title, `document-${id}`)}.${extension}`;
}

export function formatDownloadContent(
  doc: ExportableDocument,
  format: ExportFormat
): string {
  const typeLabel = doc.document_type === "document" ? "Document" : "Note";
  const hasContent = Boolean(doc.content && doc.content.trim());

  if (format === "md") {
    const body = hasContent ? doc.content! : "*(No content)*";
    return `# ${doc.title}\n\n**Type:** ${typeLabel}\n\n${body}\n`;
  }

  const body = hasContent ? doc.content! : "(No content)";
  return `Title: ${doc.title}\nType: ${typeLabel}\n\n${body}\n`;
}

export function buildSafeEmailFilename(
  subject: string,
  id: number,
  extension: ExportFormat
): string {
  return `${sanitizeExportSlug(subject, `email-draft-${id}`)}.${extension}`;
}

export function formatEmailText(draft: ExportableEmailDraft): string {
  const lines = [`To: ${draft.recipient}`];
  if (draft.cc && draft.cc.trim()) {
    lines.push(`CC: ${draft.cc.trim()}`);
  }
  lines.push(`Subject: ${draft.subject}`);
  const body = draft.body && draft.body.trim() ? draft.body : "(No body)";
  return `${lines.join("\n")}\n\n${body}\n`;
}

export function formatEmailMarkdown(draft: ExportableEmailDraft): string {
  const lines = [`# ${draft.subject}`, "", `**To:** ${draft.recipient}`];
  if (draft.cc && draft.cc.trim()) {
    lines.push(`**CC:** ${draft.cc.trim()}`);
  }
  const body = draft.body && draft.body.trim() ? draft.body : "*(No body)*";
  return `${lines.join("\n")}\n\n${body}\n`;
}

export function createDocumentExportBlob(
  doc: ExportableDocument,
  format: ExportFormat
): { filename: string; mimeType: string; content: string; blob: Blob } {
  const filename = buildSafeFilename(doc.title, doc.id, format);
  const mimeType = getExportMimeType(format);
  const content = formatDownloadContent(doc, format);
  const blob = new Blob([content], { type: mimeType });
  return { filename, mimeType, content, blob };
}

export function createEmailExportBlob(
  draft: ExportableEmailDraft,
  format: ExportFormat
): { filename: string; mimeType: string; content: string; blob: Blob } {
  const filename = buildSafeEmailFilename(draft.subject, draft.id, format);
  const mimeType = getExportMimeType(format);
  const content =
    format === "md" ? formatEmailMarkdown(draft) : formatEmailText(draft);
  const blob = new Blob([content], { type: mimeType });
  return { filename, mimeType, content, blob };
}
