import test from "node:test";
import assert from "node:assert/strict";
import {
  mapCalendarReceipt,
  mapDocumentReceipt,
  mapEmailReceipt,
  mapResearchReceipt,
} from "../src/utils/receiptMapping.ts";

test("Document receipt maps execution_id, generated_title, save_status, and executed_at without undefined/unknown", () => {
  const item = mapDocumentReceipt({
    execution_id: "doc-exec-1",
    instruction: "Write FastAPI overview",
    generation_status: "succeeded",
    generated_title: "FastAPI Overview",
    document_type: "document",
    saved_document_id: 12,
    save_status: "saved",
    error_message: null,
    executed_at: "2026-12-25T10:00:00+00:00",
  });
  assert.equal(item.key, "doc-doc-exec-1");
  assert.equal(item.action, "saved document");
  assert.equal(item.status, "saved");
  assert.equal(item.summary, "FastAPI Overview");
  assert.equal(item.created_at, "2026-12-25T10:00:00+00:00");
  assert.ok(!item.summary.includes("undefined"));
});

test("Email, Research, and Calendar receipts map real backend fields accurately", () => {
  const email = mapEmailReceipt({
    execution_id: "email-exec-2",
    purpose: "Project update",
    recipient_context: "team@example.com",
    generation_status: "succeeded",
    generated_subject: null,
    save_status: "pending",
    saved_email_id: null,
    error_message: null,
    executed_at: "2026-12-25T11:00:00+00:00",
  });
  assert.equal(email.key, "email-email-exec-2");
  assert.equal(email.status, "pending");
  assert.equal(email.summary, "Project update");

  const research = mapResearchReceipt({
    execution_id: "res-exec-3",
    query: "What is FastAPI?",
    search_status: "succeeded",
    source_count: 5,
    synthesis_status: "succeeded",
    research_record_id: 8,
    error_message: null,
    executed_at: "2026-12-25T12:00:00+00:00",
  });
  assert.equal(research.key, "research-res-exec-3");
  assert.equal(research.action, "research (5 sources)");
  assert.equal(research.status, "succeeded");
  assert.equal(research.summary, "What is FastAPI?");

  const cal = mapCalendarReceipt({
    execution_id: "cal-exec-4",
    operation: "create",
    summary: "Team sync",
    execution_status: "succeeded",
    event_id: 4,
    error_message: null,
    executed_at: "2026-12-25T13:00:00+00:00",
  });
  assert.equal(cal.key, "calendar-cal-exec-4");
  assert.equal(cal.action, "create");
  assert.equal(cal.status, "succeeded");
  assert.equal(cal.summary, "Team sync");
});
