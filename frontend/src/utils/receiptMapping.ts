export interface ReceiptItem {
  key: string;
  domain: "documents" | "email" | "research" | "calendar";
  action: string;
  status: string;
  summary: string;
  created_at: string;
}

export interface DocumentReceiptApi {
  execution_id: string;
  instruction: string;
  generation_status: "succeeded" | "failed";
  generated_title: string | null;
  document_type: "note" | "document" | null;
  saved_document_id: number | null;
  save_status: "pending" | "saved" | "failed" | "not_attempted";
  error_message: string | null;
  executed_at: string;
}

export interface EmailReceiptApi {
  execution_id: string;
  purpose: string;
  recipient_context: string | null;
  generation_status: "succeeded" | "failed";
  generated_subject: string | null;
  save_status: "pending" | "saved" | "failed" | "not_attempted";
  saved_email_id: number | null;
  error_message: string | null;
  executed_at: string;
}

export interface ResearchReceiptApi {
  execution_id: string;
  query: string;
  search_status: "succeeded" | "empty" | "failed";
  source_count: number;
  synthesis_status: "succeeded" | "skipped" | "failed";
  research_record_id: number | null;
  error_message: string | null;
  executed_at: string;
}

export interface CalendarReceiptApi {
  execution_id: string;
  operation: "create" | "update" | "cancel" | "delete";
  summary: string;
  execution_status: "succeeded" | "failed";
  event_id: number | null;
  error_message: string | null;
  executed_at: string;
}

export function mapDocumentReceipt(r: DocumentReceiptApi): ReceiptItem {
  const isSaved = r.save_status === "saved";
  const action = isSaved
    ? r.document_type === "note"
      ? "saved note"
      : "saved document"
    : r.generation_status === "succeeded"
    ? "generated draft"
    : "generation failed";
  const status = isSaved
    ? "saved"
    : r.generation_status === "failed"
    ? "failed"
    : r.save_status;
  const label =
    r.generated_title?.trim() ||
    r.instruction?.trim() ||
    (r.saved_document_id != null
      ? `Document #${r.saved_document_id}`
      : `Execution ${r.execution_id}`);
  const summary = r.error_message ? `${label} — ${r.error_message}` : label;
  return {
    key: `doc-${r.execution_id}`,
    domain: "documents",
    action,
    status,
    summary,
    created_at: r.executed_at,
  };
}

export function mapEmailReceipt(r: EmailReceiptApi): ReceiptItem {
  const isSaved = r.save_status === "saved";
  const action = isSaved
    ? "saved draft"
    : r.generation_status === "succeeded"
    ? "drafted email"
    : "draft failed";
  const status = isSaved
    ? "saved"
    : r.generation_status === "failed"
    ? "failed"
    : r.save_status;
  const label =
    r.generated_subject?.trim() ||
    r.purpose?.trim() ||
    (r.saved_email_id != null
      ? `Email Draft #${r.saved_email_id}`
      : `Execution ${r.execution_id}`);
  const summary = r.error_message ? `${label} — ${r.error_message}` : label;
  return {
    key: `email-${r.execution_id}`,
    domain: "email",
    action,
    status,
    summary,
    created_at: r.executed_at,
  };
}

export function mapResearchReceipt(r: ResearchReceiptApi): ReceiptItem {
  const action = `research (${r.source_count ?? 0} sources)`;
  const status =
    r.synthesis_status === "succeeded" ? "succeeded" : r.search_status;
  const label =
    r.query?.trim() ||
    (r.research_record_id != null
      ? `Research #${r.research_record_id}`
      : `Execution ${r.execution_id}`);
  const summary = r.error_message ? `${label} — ${r.error_message}` : label;
  return {
    key: `research-${r.execution_id}`,
    domain: "research",
    action,
    status,
    summary,
    created_at: r.executed_at,
  };
}

export function mapCalendarReceipt(r: CalendarReceiptApi): ReceiptItem {
  const action = r.operation || "calendar";
  const status = r.execution_status;
  const label =
    r.summary?.trim() ||
    (r.event_id != null
      ? `Calendar Event #${r.event_id}`
      : `Execution ${r.execution_id}`);
  const summary = r.error_message ? `${label} — ${r.error_message}` : label;
  return {
    key: `calendar-${r.execution_id}`,
    domain: "calendar",
    action,
    status,
    summary,
    created_at: r.executed_at,
  };
}
