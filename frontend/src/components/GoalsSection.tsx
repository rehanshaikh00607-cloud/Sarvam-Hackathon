import { FormEvent, useEffect, useState } from "react";
import "./GoalsSection.css";

type GoalStatus = "active" | "paused" | "completed" | "cancelled";
type GoalStepStatus = "pending" | "in_progress" | "completed" | "blocked";

interface GoalBreakdownStep {
  position: number;
  title: string;
  description: string | null;
  suggested_tool: string | null;
}

interface GoalBreakdownResponse {
  needs_clarification: boolean;
  clarification_question: string | null;
  title: string;
  description: string | null;
  priority: "low" | "normal" | "high";
  steps: GoalBreakdownStep[];
}

interface GoalStepRecord {
  id: number;
  goal_id: number;
  title: string;
  description: string | null;
  status: GoalStepStatus;
  suggested_tool: string | null;
  linked_task_id: number | null;
  linked_workflow_id: number | null;
  position: number;
}

interface GoalRecord {
  id: number;
  title: string;
  description: string | null;
  status: GoalStatus;
  priority: "low" | "normal" | "high";
  target_date: string | null;
  completed_steps: number;
  total_steps: number;
  progress_percent: number;
  steps: GoalStepRecord[];
}

interface FollowThroughAlert {
  goal_id: number;
  goal_title: string;
  alert_type: string;
  message: string;
  suggested_next_step: string | null;
}

interface FollowThroughReport {
  active_goals: number;
  completed_milestones: number;
  alerts: FollowThroughAlert[];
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

export default function GoalsSection() {
  const [goalInput, setGoalInput] = useState("");
  const [planning, setPlanning] = useState(false);
  const [planPreview, setPlanPreview] = useState<GoalBreakdownResponse | null>(
    null
  );
  const [goals, setGoals] = useState<GoalRecord[]>([]);
  const [followThrough, setFollowThrough] =
    useState<FollowThroughReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [executingStepId, setExecutingStepId] = useState<number | null>(null);

  async function refreshGoals() {
    try {
      const [gRes, fRes] = await Promise.all([
        fetch("/api/goals"),
        fetch("/api/goals/follow-through"),
      ]);
      if (!gRes.ok) throw new Error(`HTTP ${gRes.status}`);
      setGoals(await gRes.json());
      if (fRes.ok) setFollowThrough(await fRes.json());
      setError(null);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to load goals."
      );
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    refreshGoals();
  }, []);

  async function handlePlanGoal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (planning) return;
    const trimmed = goalInput.trim();
    if (!trimmed) {
      setError("Please describe a goal to plan.");
      return;
    }

    setPlanning(true);
    setError(null);
    try {
      const res = await fetch("/api/goals/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ instruction: trimmed }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(extractApiError(body, "Unable to plan goal."));
      }
      setPlanPreview(await res.json());
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to plan goal."
      );
    } finally {
      setPlanning(false);
    }
  }

  async function handleCreateGoal() {
    if (!planPreview || planPreview.needs_clarification || creating) return;
    setCreating(true);
    setError(null);
    try {
      const res = await fetch("/api/goals", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: planPreview.title,
          description: planPreview.description,
          priority: planPreview.priority,
          steps: planPreview.steps.map((s) => ({
            title: s.title,
            description: s.description,
            suggested_tool: s.suggested_tool,
          })),
        }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(extractApiError(body, "Unable to create goal."));
      }
      setPlanPreview(null);
      setGoalInput("");
      await refreshGoals();
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to create goal."
      );
    } finally {
      setCreating(false);
    }
  }

  async function handleGoalStatus(goalId: number, status: GoalStatus) {
    setError(null);
    try {
      const res = await fetch(`/api/goals/${goalId}/status`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(extractApiError(body, "Unable to update goal status."));
      }
      await refreshGoals();
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to update goal status."
      );
    }
  }

  async function handleStepStatus(
    goalId: number,
    stepId: number,
    status: GoalStepStatus
  ) {
    setError(null);
    try {
      const res = await fetch(`/api/goals/${goalId}/steps/${stepId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await refreshGoals();
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to update step status."
      );
    }
  }

  async function handleExecuteStep(goalId: number, stepId: number) {
    if (executingStepId !== null) return;
    setExecutingStepId(stepId);
    setError(null);
    try {
      const res = await fetch(`/api/goals/${goalId}/steps/${stepId}/execute`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approved: true }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(extractApiError(body, "Unable to execute goal step."));
      }
      await refreshGoals();
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to execute goal step."
      );
    } finally {
      setExecutingStepId(null);
    }
  }

  return (
    <section
      id="goals-section"
      className="saved-tasks-section"
      aria-label="Goals and Follow-Through"
    >
      <div className="saved-tasks-header">
        <div>
          <h2 className="plan-title">Goals &amp; Follow-Through</h2>
          <p className="execution-subtitle">
            Break down ongoing goals, track milestones, and run approved steps via the Execution Engine.
          </p>
        </div>
        <span className="saved-count">{goals.length} goals</span>
      </div>

      {followThrough && followThrough.alerts.length > 0 && (
        <div className="step-clarification" role="status">
          <strong>
            Follow-Through ({followThrough.active_goals} active,{" "}
            {followThrough.completed_milestones} milestones done):
          </strong>{" "}
          {followThrough.alerts[0].goal_title} — {followThrough.alerts[0].message}
        </div>
      )}

      <form className="task-form" onSubmit={handlePlanGoal} noValidate>
        <label htmlFor="goal-input" className="sr-only">
          Describe a goal
        </label>
        <input
          id="goal-input"
          type="text"
          className="task-input"
          placeholder='e.g. "Help me prepare for my exams" or "Plan and track my project launch"'
          value={goalInput}
          onChange={(e) => setGoalInput(e.target.value)}
          disabled={planning}
        />
        <button
          type="submit"
          className="submit-button"
          disabled={planning || !goalInput.trim()}
        >
          {planning ? "Planning..." : "Plan Goal"}
        </button>
      </form>

      {error && (
        <div className="error-banner" role="alert">
          <strong>Goal error:</strong> {error}
        </div>
      )}

      {planPreview && (
        <div className="execution-preview-card">
          <h3 className="step-title">Proposed Goal: {planPreview.title}</h3>
          {planPreview.description && (
            <p className="step-description">{planPreview.description}</p>
          )}
          {planPreview.needs_clarification ? (
            <div className="step-clarification" role="note">
              <strong>Clarification needed:</strong>{" "}
              {planPreview.clarification_question}
            </div>
          ) : (
            <>
              <ol className="steps-list execution-steps-list">
                {planPreview.steps.map((s) => (
                  <li key={s.position} className="step-item">
                    <div className="step-number">{s.position}</div>
                    <div className="step-content">
                      <div className="step-top">
                        <strong className="step-title">{s.title}</strong>
                        {s.suggested_tool && (
                          <span className="badge badge-tool">
                            {s.suggested_tool}
                          </span>
                        )}
                      </div>
                      {s.description && (
                        <p className="step-description">{s.description}</p>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
              <div className="execution-preview-actions">
                <button
                  type="button"
                  className="approve-button"
                  onClick={handleCreateGoal}
                  disabled={creating}
                >
                  {creating ? "Saving..." : "Approve & Create Goal"}
                </button>
                <button
                  type="button"
                  className="delete-confirm-cancel"
                  onClick={() => setPlanPreview(null)}
                >
                  Discard
                </button>
              </div>
            </>
          )}
        </div>
      )}

      {loading ? (
        <p className="saved-empty">Loading goals...</p>
      ) : goals.length === 0 ? (
        <div className="empty-state-card">
          <p className="empty-state-title">No ongoing goals yet</p>
          <p className="empty-state-desc">
            Add your first goal above and let DOIT AI break it into actionable steps.
          </p>
        </div>
      ) : (
        <ul className="saved-tasks-list">
          {goals.map((g) => (
            <li key={g.id} className="saved-task-card">
              <div className="saved-task-header-row">
                <div className="saved-task-top">
                  <span className="saved-task-id">#{g.id}</span>
                  <h3 className="step-title">{g.title}</h3>
                </div>
                <div className="step-badges">
                  <span className="badge badge-tool">{g.status}</span>
                  <span className="badge badge-approval-auto">
                    {g.completed_steps}/{g.total_steps} ({g.progress_percent}%)
                  </span>
                </div>
              </div>
              <div className="goal-progress-bar" aria-hidden="true">
                <div
                  className="goal-progress-fill"
                  style={{ width: `${g.progress_percent}%` }}
                />
              </div>

              <div className="saved-task-actions">
                {g.status === "active" && (
                  <>
                    <button
                      type="button"
                      className="edit-button"
                      onClick={() => handleGoalStatus(g.id, "paused")}
                    >
                      Pause
                    </button>
                    <button
                      type="button"
                      className="complete-button"
                      onClick={() => handleGoalStatus(g.id, "completed")}
                    >
                      Mark Completed
                    </button>
                  </>
                )}
                {g.status === "paused" && (
                  <button
                    type="button"
                    className="approve-button"
                    onClick={() => handleGoalStatus(g.id, "active")}
                  >
                    Resume
                  </button>
                )}
              </div>

              <ol className="steps-list execution-steps-list">
                {g.steps.map((s) => (
                  <li key={s.id} className="step-item">
                    <div className="step-number">{s.position}</div>
                    <div className="step-content">
                      <div className="step-top">
                        <strong className="step-title">{s.title}</strong>
                        <div className="step-badges">
                          <span className="badge badge-tool">{s.status}</span>
                          {s.linked_workflow_id && (
                            <span className="badge badge-approval-auto">
                              Workflow #{s.linked_workflow_id}
                            </span>
                          )}
                        </div>
                      </div>
                      {s.description && (
                        <p className="step-description">{s.description}</p>
                      )}
                      {g.status === "active" && s.status !== "completed" && (
                        <div className="execution-step-actions">
                          <button
                            type="button"
                            className="step-nav-button"
                            onClick={() => handleExecuteStep(g.id, s.id)}
                            disabled={executingStepId === s.id}
                          >
                            {executingStepId === s.id
                              ? "Starting..."
                              : "Run via Execution Engine"}
                          </button>
                          <button
                            type="button"
                            className="complete-button"
                            onClick={() =>
                              handleStepStatus(g.id, s.id, "completed")
                            }
                          >
                            Mark Done
                          </button>
                          <button
                            type="button"
                            className="delete-confirm-cancel"
                            onClick={() =>
                              handleStepStatus(g.id, s.id, "blocked")
                            }
                          >
                            Mark Blocked
                          </button>
                        </div>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
