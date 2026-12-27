from datetime import datetime, timezone
import json
import sqlite3
from typing import Any
import uuid

from pydantic import ValidationError

from backend.app.db import get_connection
from backend.app.schemas import (
    WorkflowCreateRequest,
    WorkflowPlanRequest,
    WorkflowPlanResponse,
    WorkflowResponse,
    WorkflowStepResponse,
)
from backend.app.services import (
    calendar_service,
    memory_service,
    reminder_service,
    sarvam_service,
    task_service,
)
from backend.app.services.tool_registry import (
    TOOL_REGISTRY,
    ToolExecutionError,
    ToolNotRegisteredError,
    execute_registered_tool,
    validate_tool_input,
)


MAX_STEP_RETRIES = 2


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_step(row: sqlite3.Row) -> WorkflowStepResponse:
    return WorkflowStepResponse(
        id=row["id"],
        workflow_id=row["workflow_id"],
        step_number=row["step_number"],
        tool_name=row["tool_name"],
        description=row["description"],
        input_data=json.loads(row["input_json"]),
        depends_on=json.loads(row["depends_on_json"]),
        output_data=json.loads(row["output_json"]) if row["output_json"] else None,
        status=row["status"],
        requires_approval=bool(row["requires_approval"]),
        approved_at=row["approved_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        error_message=row["error_message"],
        retry_count=row["retry_count"],
        idempotency_key=row["idempotency_key"],
    )


def _row_to_workflow(
    row: sqlite3.Row, steps: list[WorkflowStepResponse]
) -> WorkflowResponse:
    return WorkflowResponse(
        id=row["id"],
        user_instruction=row["user_instruction"],
        goal=row["goal"],
        status=row["status"],
        clarification_question=row["clarification_question"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
        final_report=row["final_report"],
        steps=steps,
    )


def _build_final_report(
    goal: str, status: str, steps: list[WorkflowStepResponse]
) -> str:
    completed = [s for s in steps if s.status == "completed"]
    failed = [s for s in steps if s.status == "failed"]
    skipped = [s for s in steps if s.status == "skipped"]
    lines = [
        f"Goal: {goal}",
        f"Status: {status}",
        f"Completed: {len(completed)}/{len(steps)} steps",
    ]
    for step in steps:
        detail = f"- Step {step.step_number} ({step.tool_name}): {step.status}"
        if step.error_message:
            detail += f" — {step.error_message}"
        lines.append(detail)
    if failed or skipped:
        lines.append(
            f"Summary: {len(failed)} failed, {len(skipped)} skipped."
        )
    return "\n".join(lines)


def _require_valid_user_id(user_id: int) -> int:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("Valid positive user_id is required.")
    return user_id


def get_workflow(workflow_id: int, *, user_id: int) -> WorkflowResponse | None:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        wf_row = conn.execute(
            "SELECT * FROM agent_workflows WHERE id = ? AND user_id = ?", (workflow_id, uid)
        ).fetchone()
        if wf_row is None:
            return None
        step_rows = conn.execute(
            """
            SELECT * FROM agent_workflow_steps
            WHERE workflow_id = ?
            ORDER BY step_number ASC
            """,
            (workflow_id,),
        ).fetchall()
    return _row_to_workflow(wf_row, [_row_to_step(r) for r in step_rows])


def list_workflows(*, user_id: int) -> list[WorkflowResponse]:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        wf_rows = conn.execute(
            "SELECT * FROM agent_workflows WHERE user_id = ? ORDER BY id DESC", (uid,)
        ).fetchall()
        results: list[WorkflowResponse] = []
        for wf_row in wf_rows:
            step_rows = conn.execute(
                """
                SELECT * FROM agent_workflow_steps
                WHERE workflow_id = ?
                ORDER BY step_number ASC
                """,
                (wf_row["id"],),
            ).fetchall()
            results.append(
                _row_to_workflow(wf_row, [_row_to_step(r) for r in step_rows])
            )
    return results


def _build_workspace_context(local_now: str | None = None, *, user_id: int) -> str:
    """Summarize active tasks, upcoming events, reminders, and goals for user_id."""
    uid = _require_valid_user_id(user_id)
    lines: list[str] = []
    try:
        ref_dt = (
            datetime.fromisoformat(local_now)
            if local_now
            else datetime.now(timezone.utc)
        )
        if ref_dt.tzinfo is None:
            ref_dt = ref_dt.replace(tzinfo=timezone.utc)
        events = calendar_service.list_events(
            start_after=ref_dt.astimezone(timezone.utc).isoformat(),
            status="scheduled",
            user_id=uid,
        )[:5]
        if events:
            ev_str = "; ".join(
                f"#{e.id} {e.title} ({e.start_datetime})" for e in events
            )
            lines.append(f"Upcoming calendar events: {ev_str}")
    except Exception:
        pass

    try:
        pending_tasks = [t for t in task_service.list_tasks(user_id=uid) if t.status == "pending"][:5]
        if pending_tasks:
            t_str = "; ".join(
                f"#{t.id} {t.title} [priority={t.priority}]"
                + (f" [deadline={t.deadline}]" if t.deadline else "")
                for t in pending_tasks
            )
            lines.append(f"Pending tasks: {t_str}")
    except Exception:
        pass

    try:
        reminders = reminder_service.list_reminders("upcoming", user_id=uid)[:5]
        if reminders:
            r_str = "; ".join(
                f"#{r.id} {r.title} ({r.remind_at_utc})" for r in reminders
            )
            lines.append(f"Upcoming reminders: {r_str}")
    except Exception:
        pass

    try:
        from backend.app.services import goal_service
        active_goals = [g for g in goal_service.list_goals(user_id=uid) if g.status == "active"][:5]
        if active_goals:
            g_str = "; ".join(
                f"#{g.id} {g.title} ({g.completed_steps}/{g.total_steps} steps)"
                for g in active_goals
            )
            lines.append(f"Active goals: {g_str}")
    except Exception:
        pass

    if not lines:
        return ""
    return "<workspace_context>\n" + "\n".join(lines) + "\n</workspace_context>"


def plan_workflow(payload: WorkflowPlanRequest, *, user_id: int) -> WorkflowPlanResponse:
    """Generate and validate a workflow plan without persisting or executing tools."""
    uid = _require_valid_user_id(user_id)
    relevant_memories = memory_service.search_memories(payload.instruction, user_id=uid)
    memory_ctx = memory_service.format_memories_for_planner(relevant_memories)
    workspace_ctx = _build_workspace_context(payload.local_now, user_id=uid)
    history = (
        [t.model_dump() for t in payload.conversation_history]
        if payload.conversation_history
        else None
    )
    plan = sarvam_service.generate_workflow_plan(
        payload.instruction,
        local_now=payload.local_now,
        preferred_language=payload.preferred_language,
        memory_context=memory_ctx or None,
        workspace_context=workspace_ctx or None,
        conversation_history=history,
    )
    if not plan.needs_clarification:
        for step in plan.steps:
            if step.tool_name not in TOOL_REGISTRY:
                raise ToolNotRegisteredError(
                    f"Tool '{step.tool_name}' is not registered."
                )
            try:
                validate_tool_input(step.tool_name, step.inputs)
            except ValidationError as exc:
                raise ValueError(
                    f"Step {step.step_number} ({step.tool_name}) is missing required inputs. Please include more details."
                ) from exc
    return plan


def create_workflow_from_plan(
    instruction: str,
    goal: str,
    steps: list[Any],
    clarification_question: str | None = None,
    needs_clarification: bool = False,
    auto_run: bool = True,
    *,
    user_id: int,
) -> WorkflowResponse:
    """Persist and optionally run a pre-validated workflow plan owned by user_id."""
    uid = _require_valid_user_id(user_id)
    if not needs_clarification:
        for step in steps:
            if step.tool_name not in TOOL_REGISTRY:
                raise ToolNotRegisteredError(
                    f"Tool '{step.tool_name}' is not registered."
                )
            validate_tool_input(step.tool_name, step.inputs)

    now = _utc_now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO agent_workflows (
                user_id, user_instruction, goal, status, clarification_question,
                created_at, updated_at, completed_at, final_report
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL)
            """,
            (
                uid,
                instruction,
                goal,
                "pending",
                clarification_question if needs_clarification else None,
                now,
                now,
            ),
        )
        workflow_id = int(cursor.lastrowid)

        if not needs_clarification:
            for step in steps:
                conn.execute(
                    """
                    INSERT INTO agent_workflow_steps (
                        workflow_id, step_number, tool_name, description,
                        input_json, depends_on_json, output_json, status,
                        requires_approval, approved_at, started_at, completed_at,
                        error_message, retry_count, idempotency_key
                    )
                    VALUES (?, ?, ?, ?, ?, ?, NULL, 'pending', ?, NULL, NULL, NULL, NULL, 0, ?)
                    """,
                    (
                        workflow_id,
                        step.step_number,
                        step.tool_name,
                        step.description,
                        json.dumps(step.inputs),
                        json.dumps(step.depends_on),
                        1 if step.requires_approval else 0,
                        f"wf-{workflow_id}-step-{step.step_number}-{uuid.uuid4().hex}",
                    ),
                )

    if needs_clarification or not auto_run:
        wf = get_workflow(workflow_id, user_id=uid)
        assert wf is not None
        return wf

    return run_workflow(workflow_id, user_id=uid)


def create_workflow(payload: WorkflowCreateRequest, *, user_id: int) -> WorkflowResponse:
    """Plan a structured workflow with Sarvam 105B and persist it in SQLite."""
    uid = _require_valid_user_id(user_id)
    relevant_memories = memory_service.search_memories(payload.instruction, user_id=uid)
    memory_ctx = memory_service.format_memories_for_planner(relevant_memories)
    workspace_ctx = _build_workspace_context(payload.local_now, user_id=uid)
    history = (
        [t.model_dump() for t in payload.conversation_history]
        if payload.conversation_history
        else None
    )
    plan = sarvam_service.generate_workflow_plan(
        payload.instruction,
        local_now=payload.local_now,
        preferred_language=payload.preferred_language,
        memory_context=memory_ctx or None,
        workspace_context=workspace_ctx or None,
        conversation_history=history,
    )
    return create_workflow_from_plan(
        instruction=payload.instruction,
        goal=plan.goal,
        steps=plan.steps,
        clarification_question=plan.clarification_question,
        needs_clarification=plan.needs_clarification,
        auto_run=payload.auto_run,
        user_id=uid,
    )


def _mark_workflow_state(
    workflow_id: int,
    status: str,
    completed_at: str | None = None,
    final_report: str | None = None,
    *,
    user_id: int,
) -> None:
    uid = _require_valid_user_id(user_id)
    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE agent_workflows
            SET status = ?, updated_at = ?, completed_at = ?, final_report = ?
            WHERE id = ? AND user_id = ?
            """,
            (status, now, completed_at, final_report, workflow_id, uid),
        )
        if status == "completed":
            conn.execute(
                """
                UPDATE agent_goal_steps
                SET status = 'completed',
                    completed_at = COALESCE(completed_at, ?),
                    updated_at = ?
                WHERE linked_workflow_id = ?
                  AND goal_id IN (SELECT id FROM agent_goals WHERE user_id = ?)
                """,
                (now, now, workflow_id, uid),
            )
        elif status in ("failed", "cancelled", "partially_completed"):
            conn.execute(
                """
                UPDATE agent_goal_steps
                SET status = 'blocked',
                    completed_at = NULL,
                    updated_at = ?
                WHERE linked_workflow_id = ?
                  AND status != 'completed'
                  AND goal_id IN (SELECT id FROM agent_goals WHERE user_id = ?)
                """,
                (now, workflow_id, uid),
            )
        if status in ("completed", "failed", "cancelled", "partially_completed"):
            conn.execute(
                """
                UPDATE agent_goals
                SET updated_at = ?
                WHERE user_id = ? AND id IN (
                    SELECT DISTINCT goal_id FROM agent_goal_steps
                    WHERE linked_workflow_id = ?
                )
                """,
                (now, uid, workflow_id),
            )


def _skip_remaining_dependent_steps(
    workflow_id: int, failed_step_numbers: set[int]
) -> None:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, step_number, depends_on_json, status
            FROM agent_workflow_steps
            WHERE workflow_id = ?
            ORDER BY step_number ASC
            """,
            (workflow_id,),
        ).fetchall()
        for row in rows:
            if row["status"] not in ("pending", "awaiting_approval"):
                continue
            deps = set(json.loads(row["depends_on_json"]))
            if deps & failed_step_numbers:
                conn.execute(
                    """
                    UPDATE agent_workflow_steps
                    SET status = 'skipped',
                        error_message = 'Skipped because a prerequisite step did not complete.'
                    WHERE id = ?
                    """,
                    (row["id"],),
                )
                failed_step_numbers.add(row["step_number"])


def run_workflow(workflow_id: int, *, user_id: int) -> WorkflowResponse:
    """Execute eligible pending workflow steps sequentially with idempotency."""
    uid = _require_valid_user_id(user_id)
    wf = get_workflow(workflow_id, user_id=uid)
    if wf is None:
        raise ValueError(f"Workflow {workflow_id} not found.")
    if wf.clarification_question or not wf.steps:
        return wf
    if wf.status in ("completed", "cancelled", "failed"):
        return wf

    _mark_workflow_state(workflow_id, "running", user_id=uid)

    while True:
        wf = get_workflow(workflow_id, user_id=uid)
        assert wf is not None

        # Handle interrupted 'running' steps from a prior crash safely.
        interrupted = next((s for s in wf.steps if s.status == "running"), None)
        if interrupted is not None:
            tool = TOOL_REGISTRY.get(interrupted.tool_name)
            if tool and tool.idempotent_on_retry and interrupted.output_data is None:
                with get_connection() as conn:
                    conn.execute(
                        "UPDATE agent_workflow_steps SET status = 'pending', retry_count = retry_count + 1 WHERE id = ? AND workflow_id = ?",
                        (interrupted.id, workflow_id),
                    )
                continue
            err_msg = (
                "Step was interrupted while running; manual review required to prevent duplicate side effects."
            )
            with get_connection() as conn:
                conn.execute(
                    """
                    UPDATE agent_workflow_steps
                    SET status = 'failed', error_message = ?
                    WHERE id = ? AND workflow_id = ?
                    """,
                    (err_msg, interrupted.id, workflow_id),
                )
            _skip_remaining_dependent_steps(workflow_id, {interrupted.step_number})
            wf = get_workflow(workflow_id, user_id=uid)
            assert wf is not None
            has_completed = any(s.status == "completed" for s in wf.steps)
            final_status = "partially_completed" if has_completed else "failed"
            now = _utc_now_iso()
            _mark_workflow_state(
                workflow_id,
                final_status,
                completed_at=now,
                final_report=_build_final_report(wf.goal, final_status, wf.steps),
                user_id=uid,
            )
            res = get_workflow(workflow_id, user_id=uid)
            assert res is not None
            return res

        completed_nums = {s.step_number for s in wf.steps if s.status == "completed"}
        failed_or_skipped = {
            s.step_number for s in wf.steps if s.status in ("failed", "skipped")
        }

        next_step: WorkflowStepResponse | None = None
        for step in wf.steps:
            if step.status not in ("pending", "awaiting_approval"):
                continue
            deps = set(step.depends_on)
            if deps & failed_or_skipped:
                with get_connection() as conn:
                    conn.execute(
                        """
                        UPDATE agent_workflow_steps
                        SET status = 'skipped',
                            error_message = 'Skipped because a prerequisite step did not complete.'
                        WHERE id = ? AND workflow_id = ?
                        """,
                        (step.id, workflow_id),
                    )
                failed_or_skipped.add(step.step_number)
                continue
            if deps.issubset(completed_nums):
                next_step = step
                break

        if next_step is None:
            # Refresh after any skips
            wf = get_workflow(workflow_id, user_id=uid)
            assert wf is not None
            has_completed = any(s.status == "completed" for s in wf.steps)
            has_failed_or_skipped = any(
                s.status in ("failed", "skipped") for s in wf.steps
            )
            if has_failed_or_skipped:
                final_status = "partially_completed" if has_completed else "failed"
            else:
                final_status = "completed"
            now = _utc_now_iso()
            _mark_workflow_state(
                workflow_id,
                final_status,
                completed_at=now,
                final_report=_build_final_report(wf.goal, final_status, wf.steps),
                user_id=uid,
            )
            res = get_workflow(workflow_id, user_id=uid)
            assert res is not None
            return res

        # Idempotency guard: never re-execute a step that already has output.
        if next_step.output_data is not None:
            with get_connection() as conn:
                conn.execute(
                    "UPDATE agent_workflow_steps SET status = 'completed' WHERE id = ? AND workflow_id = ?",
                    (next_step.id, workflow_id),
                )
            continue

        # Approval gate: pause until explicit approval is recorded.
        if next_step.requires_approval and next_step.approved_at is None:
            with get_connection() as conn:
                conn.execute(
                    "UPDATE agent_workflow_steps SET status = 'awaiting_approval' WHERE id = ? AND workflow_id = ?",
                    (next_step.id, workflow_id),
                )
            _mark_workflow_state(workflow_id, "awaiting_approval", user_id=uid)
            res = get_workflow(workflow_id, user_id=uid)
            assert res is not None
            return res

        now = _utc_now_iso()
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE agent_workflow_steps
                SET status = 'running', started_at = COALESCE(started_at, ?)
                WHERE id = ? AND workflow_id = ?
                """,
                (now, next_step.id, workflow_id),
            )

        context: dict[str, Any] = {
            "user_id": uid,
            "workflow_id": workflow_id,
            "idempotency_key": next_step.idempotency_key,
            "prior_outputs": [
                {"tool_name": s.tool_name, "output_data": s.output_data}
                for s in wf.steps
                if s.status == "completed" and s.output_data is not None
            ],
        }

        try:
            output = execute_registered_tool(
                next_step.tool_name, next_step.input_data, context
            )
            done_at = _utc_now_iso()
            with get_connection() as conn:
                conn.execute(
                    """
                    UPDATE agent_workflow_steps
                    SET status = 'completed',
                        output_json = ?,
                        completed_at = ?,
                        error_message = NULL
                    WHERE id = ? AND workflow_id = ?
                    """,
                    (json.dumps(output), done_at, next_step.id, workflow_id),
                )
        except (ToolExecutionError, ToolNotRegisteredError) as exc:
            with get_connection() as conn:
                conn.execute(
                    """
                    UPDATE agent_workflow_steps
                    SET status = 'failed',
                        error_message = ?,
                        retry_count = retry_count + 1
                    WHERE id = ? AND workflow_id = ?
                    """,
                    (str(exc), next_step.id, workflow_id),
                )
            _skip_remaining_dependent_steps(workflow_id, {next_step.step_number})
            wf = get_workflow(workflow_id, user_id=uid)
            assert wf is not None
            has_completed = any(s.status == "completed" for s in wf.steps)
            final_status = "partially_completed" if has_completed else "failed"
            done_at = _utc_now_iso()
            _mark_workflow_state(
                workflow_id,
                final_status,
                completed_at=done_at,
                final_report=_build_final_report(wf.goal, final_status, wf.steps),
                user_id=uid,
            )
            res = get_workflow(workflow_id, user_id=uid)
            assert res is not None
            return res


def approve_workflow_step(
    workflow_id: int,
    step_id: int,
    approved: bool,
    modified_inputs: dict[str, Any] | None = None,
    *,
    user_id: int,
) -> WorkflowResponse:
    """Explicitly approve or reject a paused step and resume if approved."""
    uid = _require_valid_user_id(user_id)
    wf = get_workflow(workflow_id, user_id=uid)
    if wf is None:
        raise ValueError(f"Workflow {workflow_id} not found.")

    step = next((s for s in wf.steps if s.id == step_id), None)
    if step is None:
        raise LookupError(f"Step {step_id} not found in workflow {workflow_id}.")

    # Idempotent: already completed steps are never re-executed.
    if step.status == "completed":
        return wf

    if step.status not in ("awaiting_approval", "pending"):
        raise RuntimeError(
            f"Step {step_id} cannot be approved in status '{step.status}'."
        )

    if not approved:
        with get_connection() as conn:
            conn.execute(
                """
                UPDATE agent_workflow_steps
                SET status = 'skipped',
                    error_message = 'Step rejected by user.'
                WHERE id = ? AND workflow_id = ?
                """,
                (step_id, workflow_id),
            )
        _skip_remaining_dependent_steps(workflow_id, {step.step_number})
        return run_workflow(workflow_id, user_id=uid)

    new_inputs = step.input_data
    if modified_inputs is not None:
        try:
            validate_tool_input(step.tool_name, modified_inputs)
        except ValidationError as exc:
            raise ValueError("Modified step inputs failed validation.") from exc
        new_inputs = modified_inputs

    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE agent_workflow_steps
            SET approved_at = COALESCE(approved_at, ?),
                input_json = ?,
                status = 'pending'
            WHERE id = ? AND workflow_id = ?
            """,
            (now, json.dumps(new_inputs), step_id, workflow_id),
        )
    return run_workflow(workflow_id, user_id=uid)


def cancel_workflow(workflow_id: int, *, user_id: int) -> WorkflowResponse | None:
    """Cancel a workflow and mark unexecuted steps as skipped."""
    uid = _require_valid_user_id(user_id)
    wf = get_workflow(workflow_id, user_id=uid)
    if wf is None:
        return None
    if wf.status in ("completed", "cancelled", "failed"):
        return wf

    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE agent_workflow_steps
            SET status = 'skipped',
                error_message = 'Workflow cancelled by user.'
            WHERE workflow_id = ? AND status IN ('pending', 'awaiting_approval')
            """,
            (workflow_id,),
        )
    refreshed = get_workflow(workflow_id, user_id=uid)
    assert refreshed is not None
    _mark_workflow_state(
        workflow_id,
        "cancelled",
        completed_at=now,
        final_report=_build_final_report(refreshed.goal, "cancelled", refreshed.steps),
        user_id=uid,
    )
    return get_workflow(workflow_id, user_id=uid)


def retry_workflow_step(workflow_id: int, step_id: int, *, user_id: int) -> WorkflowResponse:
    """Safely retry an eligible failed step while enforcing idempotency and bounds."""
    uid = _require_valid_user_id(user_id)
    wf = get_workflow(workflow_id, user_id=uid)
    if wf is None:
        raise ValueError(f"Workflow {workflow_id} not found.")

    step = next((s for s in wf.steps if s.id == step_id), None)
    if step is None:
        raise LookupError(f"Step {step_id} not found in workflow {workflow_id}.")

    if step.status != "failed":
        raise RuntimeError(
            f"Only failed steps can be retried (current status: '{step.status}')."
        )

    if step.output_data is not None:
        raise RuntimeError(
            f"Step {step_id} already produced output and cannot be retried."
        )

    tool = TOOL_REGISTRY.get(step.tool_name)
    if tool is None:
        raise ToolNotRegisteredError(f"Tool '{step.tool_name}' is not registered.")

    if (
        not tool.idempotent_on_retry
        and step.error_message
        and "interrupted" in step.error_message.lower()
    ):
        raise RuntimeError(
            "Step was interrupted during a non-idempotent operation; manual reconciliation is required."
        )

    if step.retry_count >= MAX_STEP_RETRIES:
        raise RuntimeError(
            f"Maximum retry limit ({MAX_STEP_RETRIES}) reached for step {step_id}."
        )

    completed_nums = {s.step_number for s in wf.steps if s.status == "completed"}
    if not set(step.depends_on).issubset(completed_nums):
        raise RuntimeError(
            f"Prerequisite steps for step {step_id} are not completed."
        )

    with get_connection() as conn:
        # Reset the failed step while preserving its idempotency_key, retry_count, and approved_at.
        conn.execute(
            """
            UPDATE agent_workflow_steps
            SET status = 'pending',
                error_message = NULL
            WHERE id = ? AND workflow_id = ?
            """,
            (step_id, workflow_id),
        )
        # Re-open downstream steps that were skipped due to this failed step.
        conn.execute(
            """
            UPDATE agent_workflow_steps
            SET status = 'pending',
                error_message = NULL
            WHERE workflow_id = ?
              AND step_number > ?
              AND status = 'skipped'
              AND error_message = 'Skipped because a prerequisite step did not complete.'
            """,
            (workflow_id, step.step_number),
        )
    _mark_workflow_state(workflow_id, "running", completed_at=None, final_report=None, user_id=uid)
    return run_workflow(workflow_id, user_id=uid)
