import { FormEvent, useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  Clock,
  PauseCircle,
  Play,
  RefreshCw,
  Rocket,
  RotateCcw,
  Volume2,
  XCircle,
} from "lucide-react";
import type { NavViewId } from "./Sidebar";
import VoiceAssistantBar, { LanguageCapability } from "./VoiceAssistantBar";
import "./MissionSection.css";

type MissionStatus =
  | "draft"
  | "awaiting_approval"
  | "active"
  | "paused"
  | "completed"
  | "failed"
  | "cancelled";

type MissionStepStatus =
  | "pending"
  | "awaiting_approval"
  | "running"
  | "completed"
  | "failed"
  | "skipped";

interface MissionPlanStep {
  step_number: number;
  title: string;
  description: string;
  tool_name: string;
  inputs: Record<string, unknown>;
  depends_on: number[];
  requires_approval: boolean;
}

interface MissionPlanResponse {
  needs_clarification: boolean;
  clarification_question: string | null;
  detected_language: string | null;
  title: string;
  description: string | null;
  priority: "low" | "normal" | "high";
  deadline: string | null;
  steps: MissionPlanStep[];
}

interface MissionStepRecord {
  id: number;
  mission_id: number;
  step_number: number;
  title: string;
  description: string;
  tool_name: string;
  input_data: Record<string, unknown>;
  depends_on: number[];
  requires_approval: boolean;
  status: MissionStepStatus;
  output_data: Record<string, unknown> | null;
  error_message: string | null;
  linked_workflow_step_id: number | null;
  linked_resource_type: string | null;
  linked_resource_id: number | null;
}

interface MissionRecord {
  id: number;
  title: string;
  description: string | null;
  objective: string;
  status: MissionStatus;
  priority: "low" | "normal" | "high";
  deadline: string | null;
  detected_language: string | null;
  clarification_question: string | null;
  linked_workflow_id: number | null;
  final_report: string | null;
  completed_steps: number;
  total_steps: number;
  progress_percent: number;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  steps: MissionStepRecord[];
}

interface MissionSectionProps {
  onNavigate?: (view: NavViewId) => void;
  onOpenWorkflow?: (workflowId: number) => void;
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

const RESOURCE_VIEW_MAP: Record<string, { view: NavViewId; label: string }> = {
  task: { view: "tasks", label: "Open Tasks" },
  document: { view: "documents", label: "Open Documents" },
  email: { view: "email", label: "Open Email" },
  research: { view: "research", label: "Open Research" },
  calendar: { view: "calendar", label: "Open Calendar" },
  reminder: { view: "reminders", label: "Open Reminders" },
};

export default function MissionSection({
  onNavigate,
  onOpenWorkflow,
}: MissionSectionProps) {
  const [objective, setObjective] = useState("");
  const [isPlanning, setIsPlanning] = useState(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [planPreview, setPlanPreview] = useState<MissionPlanResponse | null>(
    null
  );
  const [plannedObjective, setPlannedObjective] = useState("");
  const [conversationTurns, setConversationTurns] = useState<
    Array<{ role: "user" | "assistant"; content: string }>
  >([]);

  const [missions, setMissions] = useState<MissionRecord[]>([]);
  const [activeMission, setActiveMission] = useState<MissionRecord | null>(
    null
  );
  const [loadingMissions, setLoadingMissions] = useState(true);
  const [actionPending, setActionPending] = useState(false);
  const actionPendingRef = useRef(false);
  const [execError, setExecError] = useState<string | null>(null);

  const [languages, setLanguages] = useState<LanguageCapability[]>([]);
  const [inputLanguage, setInputLanguage] = useState("unknown");
  const [preferredResponseLanguage, setPreferredResponseLanguage] =
    useState("auto");
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [isPlayingAudio, setIsPlayingAudio] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [ttsNotice, setTtsNotice] = useState<string | null>(null);

  const [showShowcase, setShowShowcase] = useState(false);
  const [preDemoChecking, setPreDemoChecking] = useState(false);
  const [preDemoStatus, setPreDemoStatus] = useState<{
    backend: "ok" | "fail" | "unchecked";
    aiProvider: "ok" | "missing" | "unchecked";
    voice: "ok" | "fail" | "unchecked";
    missions: "ok" | "fail" | "unchecked";
    message: string | null;
  }>({
    backend: "unchecked",
    aiProvider: "unchecked",
    voice: "unchecked",
    missions: "unchecked",
    message: null,
  });

  async function runPreDemoCheck() {
    setPreDemoChecking(true);
    try {
      const [hRes, lRes, mRes] = await Promise.all([
        fetch("/health"),
        fetch("/api/languages"),
        fetch("/api/missions"),
      ]);
      const backendOk = hRes.ok;
      let aiOk = false;
      if (hRes.ok) {
        try {
          const hData = await hRes.json();
          aiOk = Boolean(hData?.ai_provider_configured);
        } catch {
          aiOk = false;
        }
      }
      const voiceOk = lRes.ok;
      const missionsOk = mRes.ok;
      setPreDemoStatus({
        backend: backendOk ? "ok" : "fail",
        aiProvider: aiOk ? "ok" : "missing",
        voice: voiceOk ? "ok" : "fail",
        missions: missionsOk ? "ok" : "fail",
        message:
          backendOk && aiOk && voiceOk && missionsOk
            ? "All core services responded normally. Ready for live demonstration."
            : !aiOk && backendOk
            ? "Backend is healthy, but SARVAM_API_KEY is not configured in .env."
            : "One or more services failed health checks. Verify backend and Sarvam configuration.",
      });
    } catch {
      setPreDemoStatus({
        backend: "fail",
        aiProvider: "unchecked",
        voice: "fail",
        missions: "fail",
        message: "Backend unreachable. Start uvicorn before running the demo.",
      });
    } finally {
      setPreDemoChecking(false);
    }
  }

  useEffect(() => {
    let mounted = true;
    async function load() {
      try {
        const [mRes, lRes] = await Promise.all([
          fetch("/api/missions"),
          fetch("/api/languages"),
        ]);
        if (mRes.ok && mounted) {
          const data: MissionRecord[] = await mRes.json();
          setMissions(data);
          if (data.length > 0) setActiveMission(data[0]);
        }
        if (lRes.ok && mounted) {
          setLanguages(await lRes.json());
        }
      } catch {
        // Keep section usable.
      } finally {
        if (mounted) setLoadingMissions(false);
      }
    }
    void load();
    return () => {
      mounted = false;
      if (audioRef.current) {
        audioRef.current.pause();
        audioRef.current = null;
      }
    };
  }, []);

  function syncMission(updated: MissionRecord) {
    setActiveMission(updated);
    setMissions((prev) => {
      const exists = prev.some((m) => m.id === updated.id);
      if (exists) return prev.map((m) => (m.id === updated.id ? updated : m));
      return [updated, ...prev];
    });
  }

  async function handlePlanMission(e: FormEvent) {
    e.preventDefault();
    const trimmed = objective.trim();
    if (!trimmed || isPlanning) return;

    setIsPlanning(true);
    setPlanError(null);
    setExecError(null);
    try {
      const res = await fetch("/api/missions/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          objective: trimmed,
          local_now: getLocalNowIso(),
          preferred_language:
            preferredResponseLanguage !== "auto"
              ? preferredResponseLanguage
              : null,
          conversation_history:
            conversationTurns.length > 0
              ? conversationTurns.slice(-8)
              : undefined,
        }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => null);
        throw new Error(
          extractApiError(errBody, "Unable to plan mission right now.")
        );
      }
      const data: MissionPlanResponse = await res.json();
      setPlanPreview(data);
      setPlannedObjective(trimmed);
      const reply = data.needs_clarification
        ? data.clarification_question || "Please clarify your mission objective."
        : `Planned mission "${data.title}" with ${data.steps.length} step(s).`;
      setConversationTurns((prev) => [
        ...prev.slice(-8),
        { role: "user", content: trimmed },
        { role: "assistant", content: reply },
      ]);
      if (data.needs_clarification) {
        setObjective("");
      }
    } catch (err) {
      setPlanError(
        err instanceof Error ? err.message : "Unable to plan mission."
      );
    } finally {
      setIsPlanning(false);
    }
  }

  async function handleCreateMission(autoStart: boolean) {
    if (
      !planPreview ||
      planPreview.needs_clarification ||
      actionPending ||
      actionPendingRef.current
    )
      return;
    actionPendingRef.current = true;
    setActionPending(true);
    setExecError(null);
    try {
      const res = await fetch("/api/missions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          objective: plannedObjective || objective.trim() || planPreview.title,
          title: planPreview.title,
          description: planPreview.description,
          priority: planPreview.priority,
          deadline: planPreview.deadline,
          detected_language: planPreview.detected_language,
          local_now: getLocalNowIso(),
          steps: planPreview.steps,
          auto_start: autoStart,
        }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => null);
        throw new Error(
          extractApiError(errBody, "Unable to create mission.")
        );
      }
      const created: MissionRecord = await res.json();
      syncMission(created);
      setPlanPreview(null);
      setObjective("");
    } catch (err) {
      setExecError(
        err instanceof Error ? err.message : "Unable to create mission."
      );
    } finally {
      actionPendingRef.current = false;
      setActionPending(false);
    }
  }

  async function runMissionAction(url: string, method = "POST", body?: unknown) {
    if (actionPending || actionPendingRef.current) return;
    actionPendingRef.current = true;
    setActionPending(true);
    setExecError(null);
    try {
      const res = await fetch(url, {
        method,
        headers: body ? { "Content-Type": "application/json" } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => null);
        throw new Error(extractApiError(errBody, "Mission action failed."));
      }
      const updated: MissionRecord = await res.json();
      syncMission(updated);
    } catch (err) {
      setExecError(
        err instanceof Error ? err.message : "Mission action failed."
      );
    } finally {
      actionPendingRef.current = false;
      setActionPending(false);
    }
  }

  async function handleSpeakReport(text: string) {
    if (isPlayingAudio && audioRef.current) {
      audioRef.current.pause();
      audioRef.current.currentTime = 0;
      audioRef.current = null;
      setIsPlayingAudio(false);
      return;
    }
    setIsSpeaking(true);
    setTtsNotice(null);
    try {
      const langCode =
        preferredResponseLanguage !== "auto"
          ? preferredResponseLanguage
          : activeMission?.detected_language || "en-IN";
      const res = await fetch("/api/voice/synthesize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, language_code: langCode }),
      });
      if (!res.ok) throw new Error("Speech synthesis unavailable.");
      const data = await res.json();
      const raw = atob(data.audio_base64);
      const bytes = new Uint8Array(raw.length);
      for (let i = 0; i < raw.length; i += 1) bytes[i] = raw.charCodeAt(i);
      const url = URL.createObjectURL(
        new Blob([bytes], { type: data.mime_type || "audio/wav" })
      );
      const audio = new Audio(url);
      audioRef.current = audio;
      audio.onended = () => {
        setIsPlayingAudio(false);
        URL.revokeObjectURL(url);
      };
      setIsPlayingAudio(true);
      await audio.play();
    } catch (err) {
      setIsPlayingAudio(false);
      setTtsNotice(
        err instanceof Error ? err.message : "Speech output unavailable."
      );
    } finally {
      setIsSpeaking(false);
    }
  }

  return (
    <section
      id="mission-section"
      className="workspace-section"
      aria-label="Mission Mode"
    >
      <div className="workspace-section-header">
        <div>
          <h1 className="workspace-page-title">Mission Mode</h1>
          <p className="workspace-page-subtitle">
            Turn high-level objectives into context-aware, approval-gated, multi-step missions.
          </p>
        </div>
        <div className="step-badges">
          <button
            type="button"
            className="edit-button"
            onClick={() => setShowShowcase((s) => !s)}
          >
            {showShowcase ? "Hide Demo Guide" : "Guided Demo & Readiness"}
          </button>
          <span className="saved-count">{missions.length} missions</span>
        </div>
      </div>

      {showShowcase && (
        <div className="mission-showcase-card" aria-label="DOIT AI Guided Demo">
          <div className="saved-task-header-row">
            <div>
              <h2 className="step-title">
                DOIT AI is a personal execution agent, not just an AI chatbot.
              </h2>
              <p className="step-description">
                It connects planning, web research, documents, tasks, email drafts, calendar scheduling, reminders, and persistent memory through one approval-gated execution system.
              </p>
            </div>
          </div>

          <div className="mission-capability-pills">
            {[
              "Context-aware planning",
              "Multi-step mission execution",
              "Human approval and control",
              "Failure recovery",
              "Persistent execution history",
              "Verifiable results",
            ].map((cap) => (
              <span key={cap} className="badge badge-tool">
                {cap}
              </span>
            ))}
          </div>

          <p className="doc-timestamp">
            <strong>Guided Journey:</strong> 1. Objective → 2. Clarification → 3. Editable Plan → 4. Explicit Approval → 5. Real Tool Execution → 6. Recovery → 7. Final Evidence Report
          </p>

          <div className="execution-preview-actions">
            <button
              type="button"
              className="step-nav-button"
              onClick={() => {
                setObjective(
                  "Organize a college AI hackathon within 15 days."
                );
                setPlanError(null);
              }}
            >
              Load Hackathon Demo (Clarification)
            </button>
            <button
              type="button"
              className="step-nav-button"
              onClick={() => {
                setObjective(
                  "Organize a 50-student college AI hackathon on 2027-01-10. Research hackathon formats, create a proposal document, create a venue booking task, draft a sponsor email to sponsors@example.com, and set a reminder for 2027-01-02T09:00:00+05:30."
                );
                setPlanError(null);
              }}
            >
              Load Complete Hackathon Demo
            </button>
            <button
              type="button"
              className="edit-button"
              onClick={() => void runPreDemoCheck()}
              disabled={preDemoChecking}
            >
              {preDemoChecking ? "Checking..." : "Run Pre-Demo Check"}
            </button>
          </div>

          {preDemoStatus.message && (
            <div className="mission-predemo-status" role="status">
              <div className="step-badges">
                <span
                  className={`badge ${
                    preDemoStatus.backend === "ok"
                      ? "badge-approval-auto"
                      : "badge-priority-high"
                  }`}
                >
                  Backend Health: {preDemoStatus.backend}
                </span>
                <span
                  className={`badge ${
                    preDemoStatus.aiProvider === "ok"
                      ? "badge-approval-auto"
                      : "badge-priority-high"
                  }`}
                >
                  Sarvam API Key: {preDemoStatus.aiProvider}
                </span>
                <span
                  className={`badge ${
                    preDemoStatus.voice === "ok"
                      ? "badge-approval-auto"
                      : "badge-priority-high"
                  }`}
                >
                  Voice &amp; Languages: {preDemoStatus.voice}
                </span>
                <span
                  className={`badge ${
                    preDemoStatus.missions === "ok"
                      ? "badge-approval-auto"
                      : "badge-priority-high"
                  }`}
                >
                  Mission Persistence: {preDemoStatus.missions}
                </span>
              </div>
              <p className="doc-timestamp">{preDemoStatus.message}</p>
            </div>
          )}
        </div>
      )}

      <VoiceAssistantBar
        inputLanguage={inputLanguage}
        preferredResponseLanguage={preferredResponseLanguage}
        onInputLanguageChange={setInputLanguage}
        onPreferredResponseLanguageChange={setPreferredResponseLanguage}
        onTranscriptReady={(text) => setObjective(text)}
        languages={languages}
        disabled={isPlanning || actionPending}
      />

      {conversationTurns.length > 0 && (
        <div className="chat-thread" aria-label="Mission planning conversation">
          {conversationTurns.map((t, i) => (
            <div key={i} className={`chat-bubble chat-bubble-${t.role}`}>
              <span className="chat-bubble-role">
                {t.role === "user" ? "You" : "DOIT Mission Control"}
              </span>
              <p className="chat-bubble-text">{t.content}</p>
            </div>
          ))}
        </div>
      )}

      <form className="execution-form" onSubmit={handlePlanMission} noValidate>
        <label htmlFor="mission-objective-input" className="sr-only">
          Describe your mission objective
        </label>
        <textarea
          id="mission-objective-input"
          className="field-input field-textarea execution-textarea"
          rows={3}
          placeholder='Describe a mission (e.g. "Help me organize an AI hackathon at my college in 15 days")...'
          value={objective}
          onChange={(e) => {
            setObjective(e.target.value);
            if (planError) setPlanError(null);
          }}
          disabled={isPlanning || actionPending}
        />
        <div className="execution-form-actions">
          <button
            type="submit"
            className="submit-button btn-with-icon"
            disabled={isPlanning || actionPending || !objective.trim()}
          >
            <Rocket size={16} />
            {isPlanning ? "Planning Mission..." : "Plan Mission"}
          </button>
        </div>
      </form>

      {planError && (
        <div className="error-banner" role="alert">
          <strong>Mission planning error:</strong> {planError}
        </div>
      )}

      {execError && (
        <div className="error-banner" role="alert">
          <strong>Execution error:</strong> {execError}
        </div>
      )}

      {planPreview && !isPlanning && (
        <div className="execution-preview-card" aria-label="Editable mission plan">
          <div className="saved-task-header-row">
            <div>
              <h2 className="step-title">Proposed Mission: {planPreview.title}</h2>
              {planPreview.description && (
                <p className="step-description">{planPreview.description}</p>
              )}
            </div>
            <span className="badge badge-tool">
              {planPreview.priority} priority
            </span>
          </div>

          {planPreview.needs_clarification ? (
            <div className="step-clarification" role="note">
              <strong>Clarification needed:</strong>{" "}
              {planPreview.clarification_question}
            </div>
          ) : (
            <>
              <ol className="mission-timeline">
                {planPreview.steps.map((step, idx) => (
                  <li key={step.step_number} className="mission-step-card">
                    <div className="step-top">
                      <span className="badge badge-tool">
                        Step {step.step_number} · {step.tool_name}
                      </span>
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
                    <div className="mission-edit-fields">
                      <label className="field">
                        <span className="field-label">Step Title</span>
                        <input
                          type="text"
                          className="field-input"
                          value={step.title}
                          onChange={(e) => {
                            const next = [...planPreview.steps];
                            next[idx] = { ...step, title: e.target.value };
                            setPlanPreview({ ...planPreview, steps: next });
                          }}
                        />
                      </label>
                      <label className="field">
                        <span className="field-label">Description</span>
                        <input
                          type="text"
                          className="field-input"
                          value={step.description}
                          onChange={(e) => {
                            const next = [...planPreview.steps];
                            next[idx] = { ...step, description: e.target.value };
                            setPlanPreview({ ...planPreview, steps: next });
                          }}
                        />
                      </label>
                    </div>
                  </li>
                ))}
              </ol>
              <div className="execution-preview-actions">
                <button
                  type="button"
                  className="approve-button btn-with-icon"
                  onClick={() => void handleCreateMission(true)}
                  disabled={actionPending}
                >
                  <Play size={15} />
                  {actionPending ? "Launching..." : "Launch Mission"}
                </button>
                <button
                  type="button"
                  className="edit-button"
                  onClick={() => void handleCreateMission(false)}
                  disabled={actionPending}
                >
                  Save as Draft
                </button>
                <button
                  type="button"
                  className="delete-confirm-cancel"
                  onClick={() => setPlanPreview(null)}
                  disabled={actionPending}
                >
                  Discard
                </button>
              </div>
            </>
          )}
        </div>
      )}

      {!loadingMissions && missions.length > 0 && (
        <div className="execution-history">
          <p className="field-label">Saved Missions</p>
          <div className="execution-history-list">
            {missions.map((m) => (
              <button
                key={m.id}
                type="button"
                className={`filter-button ${
                  activeMission?.id === m.id ? "execution-history-active" : ""
                }`}
                onClick={() => setActiveMission(m)}
              >
                #{m.id} {m.title} ({m.progress_percent}%)
              </button>
            ))}
          </div>
        </div>
      )}

      {activeMission && (
        <div className="execution-active-card" aria-label="Mission Control">
          <div className="saved-task-header-row">
            <div>
              <h2 className="step-title">
                Mission #{activeMission.id}: {activeMission.title}
              </h2>
              <p className="step-description">{activeMission.objective}</p>
            </div>
            <div className="step-badges">
              <span className={`badge wf-status-badge mission-status-${activeMission.status}`}>
                {activeMission.status.replace(/_/g, " ")}
              </span>
              {activeMission.linked_workflow_id && onOpenWorkflow && (
                <button
                  type="button"
                  className="step-nav-button"
                  onClick={() =>
                    onOpenWorkflow(activeMission.linked_workflow_id!)
                  }
                >
                  Workflow #{activeMission.linked_workflow_id}
                </button>
              )}
            </div>
          </div>

          <div className="mission-progress-wrap">
            <div className="mission-progress-meta">
              <span>
                Progress: {activeMission.completed_steps}/
                {activeMission.total_steps} steps completed
              </span>
              <span>{activeMission.progress_percent}%</span>
            </div>
            <div className="goal-progress-bar">
              <div
                className="goal-progress-fill"
                style={{ width: `${activeMission.progress_percent}%` }}
              />
            </div>

            <div className="mission-evidence-summary" aria-label="Mission execution summary">
              <span className="badge badge-tool">
                Planned: {activeMission.total_steps}
              </span>
              <span className="badge badge-approval-auto">
                Completed: {activeMission.completed_steps}
              </span>
              <span className="badge badge-approval-required">
                Awaiting Approval:{" "}
                {
                  activeMission.steps.filter(
                    (s) => s.status === "awaiting_approval"
                  ).length
                }
              </span>
              <span className="badge badge-priority-high">
                Failed:{" "}
                {
                  activeMission.steps.filter((s) => s.status === "failed")
                    .length
                }
              </span>
              <span className="badge badge-tool">
                Remaining:{" "}
                {
                  activeMission.steps.filter(
                    (s) => s.status === "pending" || s.status === "running"
                  ).length
                }
              </span>
            </div>
          </div>

          <div className="execution-preview-actions">
            {activeMission.status === "draft" && (
              <button
                type="button"
                className="approve-button btn-with-icon"
                onClick={() =>
                  void runMissionAction(`/api/missions/${activeMission.id}/start`)
                }
                disabled={actionPending}
              >
                <Play size={14} />
                Start Mission
              </button>
            )}
            {(activeMission.status === "active" ||
              activeMission.status === "awaiting_approval") && (
              <button
                type="button"
                className="edit-button btn-with-icon"
                onClick={() =>
                  void runMissionAction(`/api/missions/${activeMission.id}/pause`)
                }
                disabled={actionPending}
              >
                <PauseCircle size={14} />
                Pause
              </button>
            )}
            {activeMission.status === "paused" && (
              <button
                type="button"
                className="approve-button btn-with-icon"
                onClick={() =>
                  void runMissionAction(`/api/missions/${activeMission.id}/resume`)
                }
                disabled={actionPending}
              >
                <Play size={14} />
                Resume
              </button>
            )}
            {activeMission.status !== "completed" &&
              activeMission.status !== "cancelled" && (
                <button
                  type="button"
                  className="delete-button btn-with-icon"
                  onClick={() =>
                    void runMissionAction(
                      `/api/missions/${activeMission.id}/cancel`
                    )
                  }
                  disabled={actionPending}
                >
                  <XCircle size={14} />
                  Cancel Mission
                </button>
              )}
            <button
              type="button"
              className="edit-button btn-with-icon"
              onClick={() =>
                void runMissionAction(
                  `/api/missions/${activeMission.id}`,
                  "GET"
                )
              }
              disabled={actionPending}
            >
              <RefreshCw size={14} />
              Refresh
            </button>
          </div>

          <ol className="mission-timeline">
            {activeMission.steps.map((step) => {
              const resTarget = step.linked_resource_type
                ? RESOURCE_VIEW_MAP[step.linked_resource_type]
                : undefined;
              return (
                <li key={step.id} className="mission-step-card">
                  <div className="step-top">
                    <div className="saved-task-top">
                      <span className="badge badge-tool">
                        Step {step.step_number} · {step.tool_name}
                      </span>
                      <strong className="step-title">{step.title}</strong>
                    </div>
                    <span className={`badge wf-status-badge wf-step-${step.status}`}>
                      {step.status.replace(/_/g, " ")}
                    </span>
                  </div>
                  <p className="step-description">{step.description}</p>
                  {step.depends_on.length > 0 && (
                    <p className="doc-timestamp">
                      Depends on step(s): {step.depends_on.join(", ")}
                    </p>
                  )}

                  {step.error_message && (
                    <div className="step-error" role="alert">
                      {step.error_message}
                    </div>
                  )}

                  {step.status === "awaiting_approval" && (
                    <div className="approval-panel">
                      <p className="approval-heading">
                        Action details awaiting your approval:
                      </p>
                      <pre className="execution-output-pre">
                        {JSON.stringify(step.input_data, null, 2)}
                      </pre>
                    </div>
                  )}

                  {step.output_data && (
                    <pre className="execution-output-pre">
                      {JSON.stringify(step.output_data, null, 2)}
                    </pre>
                  )}

                  <div className="execution-step-actions">
                    {step.status === "awaiting_approval" &&
                      activeMission.status !== "paused" && (
                        <button
                          type="button"
                          className="approve-button btn-with-icon"
                          onClick={() =>
                            void runMissionAction(
                              `/api/missions/${activeMission.id}/steps/${step.id}/approve`,
                              "POST",
                              { approved: true }
                            )
                          }
                          disabled={actionPending}
                        >
                          <CheckCircle2 size={14} />
                          Approve &amp; Execute
                        </button>
                      )}
                    {step.status === "failed" &&
                      activeMission.status !== "paused" && (
                        <button
                          type="button"
                          className="edit-button btn-with-icon"
                          onClick={() =>
                            void runMissionAction(
                              `/api/missions/${activeMission.id}/steps/${step.id}/retry`
                            )
                          }
                          disabled={actionPending}
                        >
                          <RotateCcw size={14} />
                          Retry Step
                        </button>
                      )}
                    {resTarget &&
                      step.linked_resource_id &&
                      onNavigate && (
                        <button
                          type="button"
                          className="step-nav-button"
                          onClick={() => onNavigate(resTarget.view)}
                        >
                          {resTarget.label} (#{step.linked_resource_id})
                        </button>
                      )}
                  </div>
                </li>
              );
            })}
          </ol>

          {activeMission.final_report && (
            <div className="execution-report-panel">
              <div className="saved-task-header-row">
                <h3 className="step-title">Mission Execution Report</h3>
                <button
                  type="button"
                  className="edit-button btn-with-icon"
                  onClick={() =>
                    void handleSpeakReport(activeMission.final_report!)
                  }
                  disabled={isSpeaking}
                >
                  <Volume2 size={14} />
                  {isPlayingAudio
                    ? "Stop Audio"
                    : isSpeaking
                    ? "Synthesizing..."
                    : "Speak Report"}
                </button>
              </div>
              {ttsNotice && <p className="doc-timestamp">{ttsNotice}</p>}
              <pre className="execution-report-pre">
                {activeMission.final_report}
              </pre>
            </div>
          )}
        </div>
      )}

      {!loadingMissions && missions.length === 0 && !planPreview && (
        <div className="empty-state-card">
          <Clock size={24} className="empty-state-icon" />
          <p className="empty-state-title">No missions launched yet</p>
          <p className="empty-state-desc">
            Describe an objective above using text or voice to plan and coordinate a multi-step mission.
          </p>
        </div>
      )}
    </section>
  );
}
