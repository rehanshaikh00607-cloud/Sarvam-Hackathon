from datetime import datetime, timedelta, timezone
import sqlite3

from backend.app.db import get_connection
from backend.app.schemas import (
    FollowThroughAlert,
    FollowThroughReport,
    GoalBreakdownResponse,
    GoalCreate,
    GoalResponse,
    GoalStatusUpdate,
    GoalStepResponse,
    GoalStepUpdate,
    WorkflowCreateRequest,
)
from backend.app.services import (
    memory_service,
    sarvam_service,
    workflow_service,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_step(row: sqlite3.Row) -> GoalStepResponse:
    return GoalStepResponse(
        id=row["id"],
        goal_id=row["goal_id"],
        title=row["title"],
        description=row["description"],
        status=row["status"],
        suggested_tool=row["suggested_tool"],
        linked_task_id=row["linked_task_id"],
        linked_workflow_id=row["linked_workflow_id"],
        position=row["position"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
    )


def _build_goal_response(
    row: sqlite3.Row, steps: list[GoalStepResponse]
) -> GoalResponse:
    total = len(steps)
    completed = sum(1 for s in steps if s.status == "completed")
    pct = int((completed / total) * 100) if total > 0 else 0
    return GoalResponse(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        status=row["status"],
        priority=row["priority"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        target_date=row["target_date"],
        completion_summary=row["completion_summary"],
        completed_steps=completed,
        total_steps=total,
        progress_percent=pct,
        steps=steps,
    )


def _require_valid_user_id(user_id: int) -> int:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("Valid positive user_id is required.")
    return user_id


def _verify_linked_resources_owned(
    conn,
    *,
    user_id: int,
    linked_task_id: int | None,
    linked_workflow_id: int | None,
) -> None:
    if linked_task_id is not None:
        t_row = conn.execute(
            "SELECT id FROM tasks WHERE id = ? AND user_id = ?",
            (linked_task_id, user_id),
        ).fetchone()
        if t_row is None:
            raise ValueError(f"Linked task {linked_task_id} not found.")
    if linked_workflow_id is not None:
        w_row = conn.execute(
            "SELECT id, user_id FROM agent_workflows WHERE id = ?",
            (linked_workflow_id,),
        ).fetchone()
        if w_row is None or (w_row["user_id"] is not None and int(w_row["user_id"]) != user_id):
            raise ValueError(f"Linked workflow {linked_workflow_id} not found.")


def plan_goal(instruction: str, *, user_id: int) -> GoalBreakdownResponse:
    """Generate a stateless goal breakdown preview without persisting or executing."""
    _require_valid_user_id(user_id)
    relevant = memory_service.search_memories(instruction)
    mem_ctx = memory_service.format_memories_for_planner(relevant)
    return sarvam_service.generate_goal_breakdown(
        instruction, memory_context=mem_ctx or None
    )


def create_goal(payload: GoalCreate, *, user_id: int) -> GoalResponse:
    """Persist an approved goal and its ordered milestone steps for user_id."""
    uid = _require_valid_user_id(user_id)
    now = _utc_now_iso()
    with get_connection() as conn:
        for step in payload.steps:
            _verify_linked_resources_owned(
                conn,
                user_id=uid,
                linked_task_id=step.linked_task_id,
                linked_workflow_id=step.linked_workflow_id,
            )

        cursor = conn.execute(
            """
            INSERT INTO agent_goals (
                user_id, title, description, status, priority,
                created_at, updated_at, target_date, completion_summary
            )
            VALUES (?, ?, ?, 'active', ?, ?, ?, ?, NULL)
            """,
            (
                uid,
                payload.title,
                payload.description,
                payload.priority,
                now,
                now,
                payload.target_date,
            ),
        )
        goal_id = int(cursor.lastrowid)

        for idx, step in enumerate(payload.steps, start=1):
            conn.execute(
                """
                INSERT INTO agent_goal_steps (
                    goal_id, title, description, status, suggested_tool,
                    linked_task_id, linked_workflow_id, position,
                    created_at, updated_at, completed_at
                )
                VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    goal_id,
                    step.title,
                    step.description,
                    step.suggested_tool,
                    step.linked_task_id,
                    step.linked_workflow_id,
                    idx,
                    now,
                    now,
                ),
            )
    goal = get_goal(goal_id, user_id=uid)
    assert goal is not None
    return goal


def get_goal(goal_id: int, *, user_id: int) -> GoalResponse | None:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        g_row = conn.execute(
            "SELECT * FROM agent_goals WHERE id = ? AND user_id = ?", (goal_id, uid)
        ).fetchone()
        if g_row is None:
            return None
        s_rows = conn.execute(
            "SELECT * FROM agent_goal_steps WHERE goal_id = ? ORDER BY position ASC, id ASC",
            (goal_id,),
        ).fetchall()
    return _build_goal_response(g_row, [_row_to_step(r) for r in s_rows])


def list_goals(*, user_id: int) -> list[GoalResponse]:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        g_rows = conn.execute(
            "SELECT * FROM agent_goals WHERE user_id = ? ORDER BY id DESC", (uid,)
        ).fetchall()
        out: list[GoalResponse] = []
        for g_row in g_rows:
            s_rows = conn.execute(
                "SELECT * FROM agent_goal_steps WHERE goal_id = ? ORDER BY position ASC, id ASC",
                (g_row["id"],),
            ).fetchall()
            out.append(_build_goal_response(g_row, [_row_to_step(r) for r in s_rows]))
    return out


def update_goal_status(
    goal_id: int, payload: GoalStatusUpdate, *, user_id: int
) -> GoalResponse | None:
    uid = _require_valid_user_id(user_id)
    goal = get_goal(goal_id, user_id=uid)
    if goal is None:
        return None

    if payload.status == "completed":
        unfinished = [s for s in goal.steps if s.status != "completed"]
        if unfinished:
            raise ValueError(
                f"Cannot mark goal complete while {len(unfinished)} unfinished step(s) remain."
            )

    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE agent_goals
            SET status = ?,
                completion_summary = COALESCE(?, completion_summary),
                updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (payload.status, payload.completion_summary, now, goal_id, uid),
        )
    return get_goal(goal_id, user_id=uid)


def update_goal_step(
    goal_id: int, step_id: int, payload: GoalStepUpdate, *, user_id: int
) -> GoalResponse | None:
    uid = _require_valid_user_id(user_id)
    goal = get_goal(goal_id, user_id=uid)
    if goal is None:
        return None

    step = next((s for s in goal.steps if s.id == step_id), None)
    if step is None:
        raise LookupError(f"Step {step_id} not found in goal {goal_id}.")

    now = _utc_now_iso()
    new_status = payload.status or step.status
    completed_at = (
        (step.completed_at or now) if new_status == "completed" else None
    )
    linked_task_id = (
        payload.linked_task_id
        if payload.linked_task_id is not None
        else step.linked_task_id
    )
    linked_wf_id = (
        payload.linked_workflow_id
        if payload.linked_workflow_id is not None
        else step.linked_workflow_id
    )

    with get_connection() as conn:
        _verify_linked_resources_owned(
            conn,
            user_id=uid,
            linked_task_id=payload.linked_task_id,
            linked_workflow_id=payload.linked_workflow_id,
        )
        conn.execute(
            """
            UPDATE agent_goal_steps
            SET status = ?,
                linked_task_id = ?,
                linked_workflow_id = ?,
                updated_at = ?,
                completed_at = ?
            WHERE id = ? AND goal_id = ?
            """,
            (
                new_status,
                linked_task_id,
                linked_wf_id,
                now,
                completed_at,
                step_id,
                goal_id,
            ),
        )
        conn.execute(
            "UPDATE agent_goals SET updated_at = ? WHERE id = ? AND user_id = ?",
            (now, goal_id, uid),
        )
    return get_goal(goal_id, user_id=uid)


def execute_goal_step_via_workflow(
    goal_id: int,
    step_id: int,
    approved: bool,
    local_now: str | None = None,
    *,
    user_id: int,
) -> GoalResponse:
    """Execute an approved goal step via the existing Unified AI Execution Engine."""
    uid = _require_valid_user_id(user_id)
    if not approved:
        raise ValueError("Explicit user approval is required to execute a goal step.")

    goal = get_goal(goal_id, user_id=uid)
    if goal is None:
        raise LookupError(f"Goal {goal_id} not found.")
    if goal.status != "active":
        raise RuntimeError(f"Goal {goal_id} is '{goal.status}' and must be active to execute steps.")

    step = next((s for s in goal.steps if s.id == step_id), None)
    if step is None:
        raise LookupError(f"Step {step_id} not found in goal {goal_id}.")
    if step.status == "completed":
        return goal

    instruction = (
        f"{step.title}: {step.description}" if step.description else step.title
    )
    wf = workflow_service.create_workflow(
        WorkflowCreateRequest(
            instruction=instruction,
            local_now=local_now,
            auto_run=True,
        )
    )

    # Never claim a step is completed unless the linked workflow actually completed.
    if wf.status == "completed":
        mapped_status = "completed"
    elif wf.status in ("failed", "cancelled"):
        mapped_status = "blocked"
    else:
        mapped_status = "in_progress"

    updated = update_goal_step(
        goal_id,
        step_id,
        GoalStepUpdate(status=mapped_status, linked_workflow_id=wf.id),
        user_id=uid,
    )
    assert updated is not None
    return updated


def analyze_follow_through(local_now: str | None = None, *, user_id: int) -> FollowThroughReport:
    """Deterministically analyze active goals owned by user_id."""
    uid = _require_valid_user_id(user_id)
    if local_now and local_now.strip():
        dt = datetime.fromisoformat(local_now.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now_utc = dt.astimezone(timezone.utc)
    else:
        now_utc = datetime.now(timezone.utc)

    goals = list_goals(user_id=uid)
    active = [g for g in goals if g.status == "active"]
    completed_milestones = sum(g.completed_steps for g in goals)
    alerts: list[FollowThroughAlert] = []

    for g in active:
        blocked = [s for s in g.steps if s.status == "blocked"]
        if blocked:
            alerts.append(
                FollowThroughAlert(
                    goal_id=g.id,
                    goal_title=g.title,
                    alert_type="blocked_steps",
                    message=f"{len(blocked)} step(s) blocked (e.g. '{blocked[0].title}').",
                    suggested_next_step=f"Resolve blocker on '{blocked[0].title}'.",
                )
            )

        if g.target_date:
            try:
                td = datetime.fromisoformat(g.target_date)
                if td.tzinfo is None:
                    td = td.replace(tzinfo=timezone.utc)
                td_utc = td.astimezone(timezone.utc)
                if td_utc < now_utc:
                    alerts.append(
                        FollowThroughAlert(
                            goal_id=g.id,
                            goal_title=g.title,
                            alert_type="overdue_target",
                            message=f"Target date {g.target_date} has passed with {g.total_steps - g.completed_steps} unfinished step(s).",
                        )
                    )
                elif td_utc <= now_utc + timedelta(hours=48):
                    alerts.append(
                        FollowThroughAlert(
                            goal_id=g.id,
                            goal_title=g.title,
                            alert_type="approaching_target",
                            message=f"Target date {g.target_date} is within 48 hours.",
                        )
                    )
            except ValueError:
                pass

        try:
            upd = datetime.fromisoformat(g.updated_at)
            if upd.tzinfo is None:
                upd = upd.replace(tzinfo=timezone.utc)
            if now_utc - upd.astimezone(timezone.utc) >= timedelta(hours=24):
                alerts.append(
                    FollowThroughAlert(
                        goal_id=g.id,
                        goal_title=g.title,
                        alert_type="stale_progress",
                        message="No progress recorded in the last 24 hours.",
                    )
                )
        except ValueError:
            pass

        next_pending = next((s for s in g.steps if s.status == "pending"), None)
        if next_pending:
            alerts.append(
                FollowThroughAlert(
                    goal_id=g.id,
                    goal_title=g.title,
                    alert_type="ready_next_step",
                    message=f"Next step ready: '{next_pending.title}'.",
                    suggested_next_step=next_pending.title,
                )
            )

    return FollowThroughReport(
        active_goals=len(active),
        completed_milestones=completed_milestones,
        alerts=alerts,
    )
