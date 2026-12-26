import assert from "node:assert/strict";
import test from "node:test";
import {
  buildSafeEmailFilename,
  buildSafeFilename,
  createDocumentExportBlob,
  createEmailExportBlob,
} from "../src/utils/exportFormats.ts";

async function readBlobUtf8(blob: Blob): Promise<{ bytes: Uint8Array; text: string }> {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  return { bytes, text };
}

test("Document TXT export produces valid UTF-8 bytes, MIME type, and preserves Unicode/newlines", async () => {
  const doc = {
    id: 42,
    title: "Q1 Plan — हिंदी / मराठी & Symbols",
    content: "- Line 1: **API** ready\n- Line 2: नमस्ते 🚀",
    document_type: "document" as const,
  };

  const { filename, mimeType, blob } = createDocumentExportBlob(doc, "txt");
  const { bytes, text } = await readBlobUtf8(blob);

  assert.equal(filename, "q1-plan---symbols.txt");
  assert.equal(mimeType, "text/plain;charset=utf-8");
  assert.equal(blob.type, "text/plain;charset=utf-8");
  assert.ok(bytes.length > 0);
  assert.equal(
    text,
    "Title: Q1 Plan — हिंदी / मराठी & Symbols\nType: Document\n\n- Line 1: **API** ready\n- Line 2: नमस्ते 🚀\n"
  );
  assert.ok(!text.includes("SARVAM_API_KEY"));
  assert.ok(!text.startsWith("{"));
  assert.ok(!text.startsWith("<html"));
});

test("Document Markdown export preserves headings, lists, emphasis, and handles empty content", async () => {
  const doc = {
    id: 7,
    title: "Release Notes",
    content: "## Highlights\n- *Fast* export\n- **Verified** bytes",
    document_type: "note" as const,
  };

  const { filename, mimeType, blob } = createDocumentExportBlob(doc, "md");
  const { text } = await readBlobUtf8(blob);

  assert.equal(filename, "release-notes.md");
  assert.equal(mimeType, "text/markdown;charset=utf-8");
  assert.equal(
    text,
    "# Release Notes\n\n**Type:** Note\n\n## Highlights\n- *Fast* export\n- **Verified** bytes\n"
  );

  const emptyDoc = {
    id: 8,
    title: "Empty Note",
    content: "   ",
    document_type: "note" as const,
  };
  const emptyTxt = await readBlobUtf8(createDocumentExportBlob(emptyDoc, "txt").blob);
  const emptyMd = await readBlobUtf8(createDocumentExportBlob(emptyDoc, "md").blob);
  assert.ok(emptyTxt.text.endsWith("(No content)\n"));
  assert.ok(emptyMd.text.endsWith("*(No content)*\n"));
});

test("Email TXT and Markdown exports include recipient, optional CC, subject, Unicode body, and handle empty CC/body", async () => {
  const draft = {
    id: 19,
    recipient: "alex@example.com",
    cc: "team@example.com",
    subject: "Sync Update: नमस्ते & Notes",
    body: "Hi Team,\n\n- Item 1\n- Item 2 ✅",
  };

  const txtExport = createEmailExportBlob(draft, "txt");
  const txtDecoded = await readBlobUtf8(txtExport.blob);
  assert.equal(txtExport.filename, "sync-update-notes.txt");
  assert.equal(txtExport.mimeType, "text/plain;charset=utf-8");
  assert.equal(
    txtDecoded.text,
    "To: alex@example.com\nCC: team@example.com\nSubject: Sync Update: नमस्ते & Notes\n\nHi Team,\n\n- Item 1\n- Item 2 ✅\n"
  );

  const mdExport = createEmailExportBlob(draft, "md");
  const mdDecoded = await readBlobUtf8(mdExport.blob);
  assert.equal(mdExport.filename, "sync-update-notes.md");
  assert.equal(mdExport.mimeType, "text/markdown;charset=utf-8");
  assert.equal(
    mdDecoded.text,
    "# Sync Update: नमस्ते & Notes\n\n**To:** alex@example.com\n**CC:** team@example.com\n\nHi Team,\n\n- Item 1\n- Item 2 ✅\n"
  );

  const minimalDraft = {
    id: 20,
    recipient: "solo@example.com",
    cc: "   ",
    subject: "Empty Body",
    body: " ",
  };
  const minTxt = await readBlobUtf8(createEmailExportBlob(minimalDraft, "txt").blob);
  const minMd = await readBlobUtf8(createEmailExportBlob(minimalDraft, "md").blob);
  assert.ok(!minTxt.text.includes("CC:"));
  assert.ok(minTxt.text.endsWith("(No body)\n"));
  assert.ok(!minMd.text.includes("**CC:**"));
  assert.ok(minMd.text.endsWith("*(No body)*\n"));
});

test("Filename sanitization blocks path traversal and falls back safely for non-ASCII-only titles", () => {
  assert.equal(buildSafeFilename("../../etc/passwd", 5, "txt"), "etc-passwd.txt");
  assert.equal(buildSafeFilename("हिंदी", 5, "md"), "document-5.md");
  assert.equal(buildSafeEmailFilename("../..\\secret", 9, "txt"), "secret.txt");
  assert.equal(buildSafeEmailFilename("मराठी", 9, "md"), "email-draft-9.md");
});
