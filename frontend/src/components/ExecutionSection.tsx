import { FormEvent, useEffect, useRef, useState } from "react";
import VoiceAssistantBar, {
  LanguageCapability,
} from "./VoiceAssistantBar";
import "./ExecutionSection.css";

type WorkflowToolName =
  | "web_research"
  | "create_task"
  | "create_document"
  | "draft_email"
  | "manage_calendar"
  | "create_reminder";

type WorkflowStatus =
  | "pending"
  | "running"
  | "awaiting_approval"
  | "completed"
  | "partially_completed"
  | "failed"
  | "cancelled";

type WorkflowStepStatus =
  | "pending"
  | "running"
  | "awaiting_approval"
  | "completed"
  | "failed"
  | "skipped";

interface WorkflowPlanStep {
  step_number: number;
  tool_name: WorkflowToolName;
  description: string;
  inputs: Record<string, unknown>;
  depends_on: number[];
  requires_approval: boolean;
}

interface WorkflowPlanResponse {
  needs_clarification: boolean;
  clarification_question: string | null;
  goal: string;
  steps: WorkflowPlanStep[];
}

interface WorkflowStepRecord {
  id: number;
  workflow_id: number;
  step_number: number;
  tool_name: WorkflowToolName;
  description: string;
  input_data: Record<string, unknown>;
  depends_on: number[];
  output_data: Record<string, unknown> | null;
  status: WorkflowStepStatus;
  requires_approval: boolean;
  approved_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  error_message: string | null;
  retry_count: number;
  idempotency_key: string;
}

interface WorkflowRecord {
  id: number;
  user_instruction: string;
  goal: string;
  status: WorkflowStatus;
  clarification_question: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  final_report: string | null;
  steps: WorkflowStepRecord[];
}

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

function getLocalNowIso(): string {
  const d = new Date();
  const offsetMinutes = -d.getTimezoneOffset();
  const sign = offsetMinutes >= 0 ? "+" : "-";
  const abs = Math.abs(offsetMinutes);
  const hh = pad2(Math.floor(abs / 60));
  const mm = pad2(abs % 60);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(
    d.getDate()
  )}T${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(
    d.getSeconds()
  )}${sign}${hh}:${mm}`;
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

function formatStatusLabel(status: string): string {
  return status.replace(/_/g, " ");
}

function formatTimestamp(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  return date.toLocaleString();
}

interface ExecutionSectionProps {
  externalWorkflowId?: number | null;
  chatResetKey?: number;
}

export default function ExecutionSection({
  externalWorkflowId = null,
  chatResetKey = 0,
}: ExecutionSectionProps) {
  const [instruction, setInstruction] = useState("");
  const [isPlanning, setIsPlanning] = useState(false);
  const isPlanningRef = useRef(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [planPreview, setPlanPreview] = useState<WorkflowPlanResponse | null>(
    null
  );
  const [plannedRequest, setPlannedRequest] = useState<{
    instruction: string;
    local_now: string;
    preferred_language: string | null;
  } | null>(null);

  const [isStarting, setIsStarting] = useState(false);
  const isStartingRef = useRef(false);
  const [execError, setExecError] = useState<string | null>(null);

  const [workflows, setWorkflows] = useState<WorkflowRecord[]>([]);
  const [activeWorkflow, setActiveWorkflow] = useState<WorkflowRecord | null>(
    null
  );
  const [loadingWorkflows, setLoadingWorkflows] = useState(true);
  const [actionPending, setActionPending] = useState(false);

  const [languages, setLanguages] = useState<LanguageCapability[]>([]);
  const [inputLanguage, setInputLanguage] = useState("unknown");
  const [preferredResponseLanguage, setPreferredResponseLanguage] =
    useState("auto");
  const [detectedLanguage, setDetectedLanguage] = useState<string | null>(null);
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [isPlayingAudio, setIsPlayingAudio] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [ttsNotice, setTtsNotice] = useState<string | null>(null);

  const [memoryFeedback, setMemoryFeedback] = useState<{
    action: string;
    message: string;
    suggested_memory?: Record<string, unknown> | null;
    suggestion_key?: string | null;
  } | null>(null);
  const [conversationTurns, setConversationTurns] = useState<
    Array<{ role: "user" | "assistant"; content: string }>
  >([]);

  useEffect(() => {
    let isMounted = true;
    async function loadInitial() {
      try {
        const [wfRes, langRes] = await Promise.all([
          fetch("/api/workflows"),
          fetch("/api/languages"),
        ]);
        if (wfRes.ok) {
          const data: WorkflowRecord[] = await wfRes.json();
          if (isMounted) {
            setWorkflows(data);
            if (data.length > 0) setActiveWorkflow(data[0]);
          }
        }
        if (langRes.ok) {
          const langs: LanguageCapability[] = await langRes.json();
          if (isMounted) setLanguages(langs);
        }
      } catch {
        // Keep section usable even if initial history fetch fails.
      } finally {
        if (isMounted) setLoadingWorkflows(false);
      }
    }
    loadInitial();
    return () => {
      isMounted = false;
      if (audioRef.current) {
        audioRef.current.pause();
        audioRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    if (!chatResetKey) return;
    setInstruction("");
    setPlanPreview(null);
    setPlannedRequest(null);
    setPlanError(null);
    setExecError(null);
    setMemoryFeedback(null);
    setActiveWorkflow(null);
    setConversationTurns([]);
  }, [chatResetKey]);

  useEffect(() => {
    if (!externalWorkflowId) return;
    const found = workflows.find((w) => w.id === externalWorkflowId);
    if (found) {
      setActiveWorkflow(found);
      return;
    }
    let active = true;
    fetch(`/api/workflows/${externalWorkflowId}`)
      .then((res) => (res.ok ? res.json() : null))
      .then((wf: WorkflowRecord | null) => {
        if (active && wf) {
          syncWorkflowUpdate(wf);
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [externalWorkflowId]);

  function syncWorkflowUpdate(updated: WorkflowRecord) {
    setActiveWorkflow(updated);
    setWorkflows((prev) => {
      const exists = prev.some((w) => w.id === updated.id);
      if (exists) {
        return prev.map((w) => (w.id === updated.id ? updated : w));
      }
      return [updated, ...prev];
    });
  }

  async function handlePlanSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isPlanningRef.current || isPlanning) return;

    const trimmed = instruction.trim();
    if (!trimmed) {
      setPlanError("Please enter a workflow instruction first.");
      return;
    }

    const reqPayload = {
      instruction: trimmed,
      local_now: getLocalNowIso(),
      preferred_language:
        preferredResponseLanguage !== "auto" ? preferredResponseLanguage : null,
      conversation_history:
        conversationTurns.length > 0 ? conversationTurns.slice(-8) : undefined,
    };

    isPlanningRef.current = true;
    setIsPlanning(true);
    setPlanError(null);
    setExecError(null);
    setMemoryFeedback(null);

    try {
      const capRes = await fetch("/api/memories/capture", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          instruction: trimmed,
          language: inputLanguage !== "unknown" ? inputLanguage : null,
        }),
      });
      if (capRes.ok) {
        const capData = await capRes.json();
        if (capData.action && capData.action !== "none") {
          setMemoryFeedback({
            action: capData.action,
            message: capData.message,
            suggested_memory: capData.suggested_memory ?? null,
            suggestion_key: capData.suggestion_key ?? null,
          });
          if (
            capData.action === "saved" ||
            capData.action === "updated" ||
            capData.action === "deleted" ||
            capData.action === "rejected" ||
            capData.action === "clarify"
          ) {
            setInstruction("");
            return;
          }
        }
      }

      const res = await fetch("/api/agent/workflows/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(reqPayload),
      });
      if (!res.ok) {
        let msg = "Unable to plan workflow right now. Please try again.";
        try {
          msg = extractApiError(await res.json(), msg);
        } catch {
          // Keep fallback.
        }
        throw new Error(msg);
      }
      const data: WorkflowPlanResponse = await res.json();
      setPlanPreview(data);
      setPlannedRequest(reqPayload);
      const assistantReply = data.needs_clarification
        ? data.clarification_question || "Could you clarify your request?"
        : `Planned "${data.goal}" (${data.steps.length} step${
            data.steps.length === 1 ? "" : "s"
          }). Review and approve when ready.`;
      setConversationTurns((prev) => [
        ...prev.slice(-8),
        { role: "user", content: trimmed },
        { role: "assistant", content: assistantReply },
      ]);
      setInstruction("");
    } catch (err) {
      setPlanError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to plan workflow right now."
      );
    } finally {
      isPlanningRef.current = false;
      setIsPlanning(false);
    }
  }

  async function handleStartExecution() {
    if (
      isStartingRef.current ||
      isStarting ||
      !planPreview ||
      planPreview.needs_clarification ||
      !plannedRequest
    ) {
      return;
    }

    isStartingRef.current = true;
    setIsStarting(true);
    setExecError(null);

    try {
      const res = await fetch("/api/workflows", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          instruction: plannedRequest.instruction,
          local_now: plannedRequest.local_now,
          preferred_language: plannedRequest.preferred_language,
          auto_run: true,
        }),
      });
      if (!res.ok) {
        let msg = "Unable to start workflow execution.";
        try {
          msg = extractApiError(await res.json(), msg);
        } catch {
          // Keep fallback.
        }
        throw new Error(msg);
      }
      const created: WorkflowRecord = await res.json();
      syncWorkflowUpdate(created);
      setPlanPreview(null);
      setPlannedRequest(null);
      setInstruction("");
    } catch (err) {
      setExecError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to start workflow execution."
      );
    } finally {
      isStartingRef.current = false;
      setIsStarting(false);
    }
  }

  async function handleStepApproval(
    workflowId: number,
    stepId: number,
    approved: boolean
  ) {
    if (actionPending) return;
    setActionPending(true);
    setExecError(null);

    try {
      const res = await fetch(
        `/api/workflows/${workflowId}/steps/${stepId}/approve`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ approved }),
        }
      );
      if (!res.ok) {
        let msg = "Unable to process step approval.";
        try {
          msg = extractApiError(await res.json(), msg);
        } catch {
          // Keep fallback.
        }
        throw new Error(msg);
      }
      const updated: WorkflowRecord = await res.json();
      syncWorkflowUpdate(updated);
    } catch (err) {
      setExecError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to process step approval."
      );
    } finally {
      setActionPending(false);
    }
  }

  async function handleRetryStep(workflowId: number, stepId: number) {
    if (actionPending) return;
    setActionPending(true);
    setExecError(null);

    try {
      const res = await fetch(
        `/api/workflows/${workflowId}/steps/${stepId}/retry`,
        { method: "POST" }
      );
      if (!res.ok) {
        let msg = "Unable to retry failed step.";
        try {
          msg = extractApiError(await res.json(), msg);
        } catch {
          // Keep fallback.
        }
        throw new Error(msg);
      }
      const updated: WorkflowRecord = await res.json();
      syncWorkflowUpdate(updated);
    } catch (err) {
      setExecError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to retry failed step."
      );
    } finally {
      setActionPending(false);
    }
  }

  async function handleCancelWorkflow(workflowId: number) {
    if (actionPending) return;
    setActionPending(true);
    setExecError(null);

    try {
      const res = await fetch(`/api/workflows/${workflowId}/cancel`, {
        method: "POST",
      });
      if (!res.ok) {
        let msg = "Unable to cancel workflow.";
        try {
          msg = extractApiError(await res.json(), msg);
        } catch {
          // Keep fallback.
        }
        throw new Error(msg);
      }
      const updated: WorkflowRecord = await res.json();
      syncWorkflowUpdate(updated);
    } catch (err) {
      setExecError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to cancel workflow."
      );
    } finally {
      setActionPending(false);
    }
  }

  function handleStopSpeaking() {
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current.currentTime = 0;
      audioRef.current = null;
    }
    setIsPlayingAudio(false);
  }

  async function handleSpeakText(text: string) {
    if (isPlayingAudio) {
      handleStopSpeaking();
      return;
    }
    if (isSpeaking || !text.trim()) return;
    setTtsNotice(null);

    const targetLang =
      preferredResponseLanguage !== "auto"
        ? preferredResponseLanguage
        : detectedLanguage ||
          (inputLanguage !== "unknown" ? inputLanguage : "en-IN");

    const cap = languages.find((l) => l.code === targetLang);
    if (cap && !cap.tts_supported) {
      setTtsNotice(
        cap.fallback_message ||
          `Speech output is unavailable for ${cap.name}. Showing text response.`
      );
      return;
    }

    setIsSpeaking(true);
    try {
      const res = await fetch("/api/voice/synthesize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: text.slice(0, 2000), language_code: targetLang }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => null);
        throw new Error(errBody?.detail || "Speech synthesis unavailable.");
      }
      const data: { audio_base64: string; content_type: string } = await res.json();
      if (!data.audio_base64) {
        throw new Error("Speech service returned empty audio.");
      }
      const audio = new Audio(`data:${data.content_type};base64,${data.audio_base64}`);
      audioRef.current = audio;
      audio.onended = () => {
        setIsPlayingAudio(false);
        audioRef.current = null;
      };
      audio.onerror = () => {
        setIsPlayingAudio(false);
        audioRef.current = null;
        setTtsNotice("Unable to play synthesized audio.");
      };
      setIsPlayingAudio(true);
      await audio.play();
    } catch (err) {
      setIsPlayingAudio(false);
      setTtsNotice(
        err instanceof Error && err.message
          ? err.message
          : "Speech output unavailable; showing text response."
      );
    } finally {
      setIsSpeaking(false);
    }
  }

  return (
    <section
      id="execution-section"
      className="saved-tasks-section"
      aria-label="Unified AI Execution Engine"
    >
      <div className="saved-tasks-header">
        <div>
          <h2 className="plan-title">Unified AI Execution Engine</h2>
          <p className="execution-subtitle">
            Plan multi-step workflows, review approvals, and track persistent execution.
          </p>
        </div>
        <span className="saved-count">{workflows.length} workflows</span>
      </div>

      <VoiceAssistantBar
        inputLanguage={inputLanguage}
        preferredResponseLanguage={preferredResponseLanguage}
        onInputLanguageChange={setInputLanguage}
        onPreferredResponseLanguageChange={setPreferredResponseLanguage}
        onTranscriptReady={(text, code) => {
          setInstruction(text);
          if (code) setDetectedLanguage(code);
        }}
        languages={languages}
        disabled={isPlanning || isStarting}
      />

      {conversationTurns.length > 0 && (
        <div
          className="chat-thread"
          aria-label="Conversation history"
          role="log"
        >
          {conversationTurns.map((turn, idx) => (
            <div
              key={`${turn.role}-${idx}`}
              className={`chat-bubble chat-bubble-${turn.role}`}
            >
              <span className="chat-bubble-role">
                {turn.role === "user" ? "You" : "DOIT AI"}
              </span>
              <p className="chat-bubble-text">{turn.content}</p>
            </div>
          ))}
        </div>
      )}

      <form className="execution-form" onSubmit={handlePlanSubmit} noValidate>
        <label htmlFor="workflow-instruction-input" className="sr-only">
          Describe a multi-step workflow
        </label>
        <textarea
          id="workflow-instruction-input"
          className="field-input field-textarea execution-textarea"
          rows={3}
          placeholder="Tell DOIT what you need..."
          value={instruction}
          onChange={(e) => {
            setInstruction(e.target.value);
            if (planError) setPlanError(null);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              if (instruction.trim() && !isPlanning && !isStarting) {
                e.currentTarget.form?.requestSubmit();
              }
            }
          }}
          disabled={isPlanning || isStarting}
        />
        <div className="execution-form-actions">
          <button
            type="submit"
            className="submit-button"
            disabled={isPlanning || isStarting || !instruction.trim()}
          >
            {isPlanning ? "Planning..." : "Plan Workflow"}
          </button>
        </div>
      </form>

      {isPlanning && (
        <div className="loading-banner" role="status" aria-live="polite">
          <span className="spinner" aria-hidden="true" />
          <span>Generating structured workflow plan with Sarvam 105B...</span>
        </div>
      )}

      {planError && (
        <div className="error-banner" role="alert">
          <strong>Workflow planning error:</strong> {planError}
        </div>
      )}

      {execError && (
        <div className="error-banner" role="alert">
          <strong>Workflow execution error:</strong> {execError}
        </div>
      )}

      {memoryFeedback && (
        <div className="step-clarification" role="status">
          <p>{memoryFeedback.message}</p>
          {memoryFeedback.action === "suggest_confirm" &&
            memoryFeedback.suggested_memory && (
              <div className="execution-step-actions">
                <button
                  type="button"
                  className="approve-button"
                  onClick={async () => {
                    const r = await fetch("/api/memories/capture/confirm", {
                      method: "POST",
                      headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({
                        accepted: true,
                        memory: memoryFeedback.suggested_memory,
                        suggestion_key: memoryFeedback.suggestion_key,
                      }),
                    });
                    if (r.ok) {
                      const d = await r.json();
                      setMemoryFeedback({ action: d.action, message: d.message });
                    }
                  }}
                >
                  Remember
                </button>
                <button
                  type="button"
                  className="delete-confirm-cancel"
                  onClick={async () => {
                    await fetch("/api/memories/capture/confirm", {
                      method: "POST",
                      headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({
                        accepted: false,
                        memory: memoryFeedback.suggested_memory,
                        suggestion_key: memoryFeedback.suggestion_key,
                      }),
                    });
                    setMemoryFeedback(null);
                  }}
                >
                  No thanks
                </button>
              </div>
            )}
        </div>
      )}

      {planPreview && !isPlanning && (
        <div className="execution-preview-card" aria-label="Workflow plan preview">
          <div className="saved-task-header-row">
            <div>
              <h3 className="step-title">Proposed Workflow Plan</h3>
              <p className="step-description">
                <strong>Goal:</strong> {planPreview.goal}
              </p>
            </div>
            {!planPreview.needs_clarification && (
              <span className="badge badge-tool">
                {planPreview.steps.length} steps
              </span>
            )}
          </div>

          {planPreview.needs_clarification ? (
            <div className="step-clarification" role="note">
              <strong>Clarification needed:</strong>{" "}
              {planPreview.clarification_question ||
                "Please clarify your instruction and plan again."}
            </div>
          ) : (
            <>
              <ol className="steps-list execution-steps-list">
                {planPreview.steps.map((step) => (
                  <li key={step.step_number} className="step-item">
                    <div className="step-number" aria-hidden="true">
                      {step.step_number}
                    </div>
                    <div className="step-content">
                      <div className="step-top">
                        <span className="badge badge-tool">
                          {step.tool_name}
                        </span>
                        <div className="step-badges">
                          {step.depends_on.length > 0 && (
                            <span className="badge badge-approval-auto">
                              Depends on: {step.depends_on.join(", ")}
                            </span>
                          )}
                          <span
                            className={`badge ${
                              step.requires_approval
                                ? "badge-approval-required"
                                : "badge-approval-auto"
                            }`}
                          >
                            {step.requires_approval
                              ? "Requires approval"
                              : "Auto-executable"}
                          </span>
                        </div>
                      </div>
                      <p className="step-description">{step.description}</p>
                    </div>
                  </li>
                ))}
              </ol>

              <div className="execution-preview-actions">
                <button
                  type="button"
                  className="approve-button"
                  onClick={handleStartExecution}
                  disabled={isStarting}
                >
                  {isStarting ? "Starting Execution..." : "Start Execution"}
                </button>
                <button
                  type="button"
                  className="delete-confirm-cancel"
                  onClick={() => {
                    setPlanPreview(null);
                    setPlannedRequest(null);
                  }}
                  disabled={isStarting}
                >
                  Discard Plan
                </button>
              </div>
            </>
          )}
        </div>
      )}

      {activeWorkflow && (
        <div className="execution-active-card" aria-label="Active workflow">
          <div className="saved-task-header-row">
            <div>
              <h3 className="step-title">
                Workflow #{activeWorkflow.id}: {activeWorkflow.goal}
              </h3>
              <p className="doc-timestamp">
                Created {formatTimestamp(activeWorkflow.created_at)}
              </p>
            </div>
            <div className="step-badges">
              <span
                className={`badge wf-status-badge wf-status-${activeWorkflow.status}`}
              >
                {formatStatusLabel(activeWorkflow.status)}
              </span>
              {(activeWorkflow.status === "pending" ||
                activeWorkflow.status === "running" ||
                activeWorkflow.status === "awaiting_approval") && (
                <button
                  type="button"
                  className="delete-button"
                  onClick={() => handleCancelWorkflow(activeWorkflow.id)}
                  disabled={actionPending}
                >
                  Cancel Workflow
                </button>
              )}
            </div>
          </div>

          <ol className="steps-list execution-steps-list">
            {activeWorkflow.steps.map((step) => (
              <li key={step.id} className="step-item">
                <div className="step-number" aria-hidden="true">
                  {step.step_number}
                </div>
                <div className="step-content">
                  <div className="step-top">
                    <div className="step-badges">
                      <span className="badge badge-tool">{step.tool_name}</span>
                      <span
                        className={`badge wf-step-badge wf-step-${step.status}`}
                      >
                        {formatStatusLabel(step.status)}
                      </span>
                      {step.retry_count > 0 && (
                        <span className="badge badge-approval-auto">
                          Retries: {step.retry_count}
                        </span>
                      )}
                    </div>
                  </div>
                  <p className="step-description">{step.description}</p>

                  {step.error_message && (
                    <div className="step-error" role="alert">
                      {step.error_message}
                    </div>
                  )}

                  {step.output_data && (
                    <pre className="execution-output-pre">
                      {JSON.stringify(step.output_data, null, 2)}
                    </pre>
                  )}

                  {step.status === "awaiting_approval" && (
                    <div className="execution-step-actions">
                      <button
                        type="button"
                        className="approve-button"
                        onClick={() =>
                          handleStepApproval(activeWorkflow.id, step.id, true)
                        }
                        disabled={actionPending}
                      >
                        {actionPending ? "Running..." : "Approve & Run Step"}
                      </button>
                      <button
                        type="button"
                        className="delete-confirm-cancel"
                        onClick={() =>
                          handleStepApproval(activeWorkflow.id, step.id, false)
                        }
                        disabled={actionPending}
                      >
                        Reject Step
                      </button>
                    </div>
                  )}

                  {step.status === "failed" &&
                    !(
                      step.error_message &&
                      step.error_message.toLowerCase().includes("interrupted")
                    ) && (
                      <div className="execution-step-actions">
                        <button
                          type="button"
                          className="edit-button"
                          onClick={() =>
                            handleRetryStep(activeWorkflow.id, step.id)
                          }
                          disabled={actionPending}
                        >
                          {actionPending ? "Retrying..." : "Retry Step"}
                        </button>
                      </div>
                    )}
                </div>
              </li>
            ))}
          </ol>

          {activeWorkflow.final_report && (
            <div className="receipt-panel execution-report-panel" role="status">
              <div className="saved-task-header-row">
                <p className="receipt-heading">Final Execution Report</p>
                <button
                  type="button"
                  className="step-nav-button"
                  onClick={() => handleSpeakText(activeWorkflow.final_report!)}
                  disabled={isSpeaking}
                >
                  {isSpeaking
                    ? "Generating Audio..."
                    : isPlayingAudio
                    ? "Stop Audio"
                    : "Speak Report"}
                </button>
              </div>
              {ttsNotice && <p className="doc-timestamp">{ttsNotice}</p>}
              <pre className="execution-report-pre">
                {activeWorkflow.final_report}
              </pre>
            </div>
          )}
        </div>
      )}

      {!loadingWorkflows && workflows.length > 1 && (
        <div className="execution-history">
          <h3 className="doc-receipts-title">Recent Workflows</h3>
          <div className="execution-history-list">
            {workflows.slice(0, 5).map((wf) => (
              <button
                key={wf.id}
                type="button"
                className={`step-nav-button ${
                  activeWorkflow?.id === wf.id ? "execution-history-active" : ""
                }`}
                onClick={() => setActiveWorkflow(wf)}
              >
                #{wf.id} · {wf.goal.slice(0, 42)} ({formatStatusLabel(wf.status)})
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
