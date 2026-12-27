from datetime import datetime, timezone
import json
import sqlite3
from typing import Any
import uuid

from pydantic import ValidationError

from backend.app.db import get_connection
from backend.app.schemas import (
    MissionApproveStepRequest,
    MissionCreateRequest,
    MissionPlanRequest,
    MissionPlanResponse,
    MissionResponse,
    MissionStepResponse,
    MissionStepUpdate,
    WorkflowPlanStep,
)
from backend.app.services import memory_service, sarvam_service, workflow_service
from backend.app.services.tool_registry import (
    TOOL_REGISTRY,
    ToolNotRegisteredError,
    validate_tool_input,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_linked_resource(
    tool_name: str, output_data: dict[str, Any] | None
) -> tuple[str | None, int | None]:
    """Map workflow step output_data to a persisted DOIT resource reference."""
    if not output_data:
        return None, None
    mapping = {
        "create_task": ("task", "task_id"),
        "create_document": ("document", "document_id"),
        "draft_email": ("email", "email_id"),
        "web_research": ("research", "research_id"),
        "manage_calendar": ("calendar", "event_id"),
        "create_reminder": ("reminder", "reminder_id"),
    }
    if tool_name not in mapping:
        return None, None
    res_type, key = mapping[tool_name]
    raw_id = output_data.get(key)
    if isinstance(raw_id, int) and raw_id > 0:
        return res_type, raw_id
    return None, None


def _row_to_step(row: sqlite3.Row) -> MissionStepResponse:
    output_raw = row["output_json"]
    return MissionStepResponse(
        id=row["id"],
        mission_id=row["mission_id"],
        step_number=row["step_number"],
        title=row["title"],
        description=row["description"],
        tool_name=row["tool_name"],
        input_data=json.loads(row["input_json"]),
        depends_on=json.loads(row["depends_on_json"]),
        requires_approval=bool(row["requires_approval"]),
        status=row["status"],
        output_data=json.loads(output_raw) if output_raw else None,
        error_message=row["error_message"],
        linked_workflow_step_id=row["linked_workflow_step_id"],
        linked_resource_type=row["linked_resource_type"],
        linked_resource_id=row["linked_resource_id"],
        idempotency_key=row["idempotency_key"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
    )


def _build_mission_response(
    row: sqlite3.Row, step_rows: list[sqlite3.Row]
) -> MissionResponse:
    steps = [_row_to_step(s) for s in step_rows]
    total = len(steps)
    completed = sum(1 for s in steps if s.status == "completed")
    pct = round((completed / total) * 100) if total > 0 else 0
    return MissionResponse(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        objective=row["objective"],
        status=row["status"],
        priority=row["priority"],
        deadline=row["deadline"],
        detected_language=row["detected_language"],
        clarification_question=row["clarification_question"],
        linked_workflow_id=row["linked_workflow_id"],
        final_report=row["final_report"],
        completed_steps=completed,
        total_steps=total,
        progress_percent=pct,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
        steps=steps,
    )


def _map_workflow_status_to_mission(
    wf_status: str, current_mission_status: str
) -> str:
    if current_mission_status == "paused" and wf_status in ("awaiting_approval", "running", "pending"):
        return "paused"
    if current_mission_status == "cancelled":
        return "cancelled"
    mapping = {
        "pending": "active",
        "running": "active",
        "awaiting_approval": "awaiting_approval",
        "completed": "completed",
        "partially_completed": "failed",
        "failed": "failed",
        "cancelled": "cancelled",
    }
    return mapping.get(wf_status, "active")


def _require_valid_user_id(user_id: int) -> int:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("Valid positive user_id is required.")
    return user_id


def _sync_mission_from_workflow_id(mission_id: int, *, user_id: int) -> None:
    """Deterministically sync mission and step states from its linked workflow."""
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        m_row = conn.execute(
            "SELECT * FROM missions WHERE id = ? AND user_id = ?", (mission_id, uid)
        ).fetchone()
        if m_row is None or m_row["linked_workflow_id"] is None:
            return
        wf_id = int(m_row["linked_workflow_id"])

    wf = workflow_service.get_workflow(wf_id, user_id=uid)
    if wf is None:
        return

    now = _utc_now_iso()
    wf_steps_by_id = {s.id: s for s in wf.steps}
    wf_steps_by_num = {s.step_number: s for s in wf.steps}

    with get_connection() as conn:
        m_row = conn.execute(
            "SELECT * FROM missions WHERE id = ? AND user_id = ?", (mission_id, uid)
        ).fetchone()
        assert m_row is not None
        step_rows = conn.execute(
            "SELECT * FROM mission_steps WHERE mission_id = ? ORDER BY step_number ASC",
            (mission_id,),
        ).fetchall()

        for s_row in step_rows:
            wf_step = (
                wf_steps_by_id.get(s_row["linked_workflow_step_id"])
                if s_row["linked_workflow_step_id"] is not None
                else wf_steps_by_num.get(s_row["step_number"])
            )
            if wf_step is None:
                continue
            res_type, res_id = _extract_linked_resource(
                wf_step.tool_name, wf_step.output_data
            )
            conn.execute(
                """
                UPDATE mission_steps
                SET status = ?,
                    output_json = ?,
                    error_message = ?,
                    linked_workflow_step_id = ?,
                    linked_resource_type = COALESCE(?, linked_resource_type),
                    linked_resource_id = COALESCE(?, linked_resource_id),
                    completed_at = ?,
                    updated_at = ?
                WHERE id = ? AND mission_id = ?
                """,
                (
                    wf_step.status,
                    json.dumps(wf_step.output_data) if wf_step.output_data is not None else None,
                    wf_step.error_message,
                    wf_step.id,
                    res_type,
                    res_id,
                    wf_step.completed_at,
                    now,
                    s_row["id"],
                    mission_id,
                ),
            )

        # Never mark a mission completed while any step is unfinished.
        refreshed_steps = conn.execute(
            "SELECT status FROM mission_steps WHERE mission_id = ?",
            (mission_id,),
        ).fetchall()
        all_completed = bool(refreshed_steps) and all(
            r["status"] == "completed" for r in refreshed_steps
        )
        new_status = _map_workflow_status_to_mission(wf.status, m_row["status"])
        if new_status == "completed" and not all_completed:
            new_status = "failed"

        completed_at = (
            (m_row["completed_at"] or wf.completed_at or now)
            if new_status == "completed"
            else None
        )
        conn.execute(
            """
            UPDATE missions
            SET status = ?,
                final_report = ?,
                completed_at = ?,
                updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (new_status, wf.final_report, completed_at, now, mission_id, uid),
        )


def plan_mission(payload: MissionPlanRequest, *, user_id: int) -> MissionPlanResponse:
    """Use Sarvam 105B + workspace context to generate an editable mission plan."""
    uid = _require_valid_user_id(user_id)
    relevant_memories = memory_service.search_memories(payload.objective, user_id=uid)
    memory_ctx = memory_service.format_memories_for_planner(relevant_memories)
    workspace_ctx = workflow_service._build_workspace_context(payload.local_now, user_id=uid)
    history = (
        [t.model_dump() for t in payload.conversation_history]
        if payload.conversation_history
        else None
    )
    plan = sarvam_service.generate_mission_plan(
        payload.objective,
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
                    f"Step {step.step_number} ({step.tool_name}) is missing required inputs. Please clarify or include details."
                ) from exc
    return plan


def create_mission(payload: MissionCreateRequest, *, user_id: int) -> MissionResponse:
    """Persist a mission owned by user_id and optionally start executing it."""
    uid = _require_valid_user_id(user_id)
    if not payload.steps and not payload.clarification_question:
        raise ValueError("Mission must include at least one step or a clarification question.")

    for step in payload.steps:
        if step.tool_name not in TOOL_REGISTRY:
            raise ToolNotRegisteredError(f"Tool '{step.tool_name}' is not registered.")
        validate_tool_input(step.tool_name, step.inputs)

    now = _utc_now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO missions (
                user_id, title, description, objective, status, priority, deadline,
                detected_language, clarification_question, linked_workflow_id,
                final_report, created_at, updated_at, completed_at
            )
            VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, NULL, NULL, ?, ?, NULL)
            """,
            (
                uid,
                payload.title,
                payload.description,
                payload.objective,
                payload.priority,
                payload.deadline,
                payload.detected_language,
                payload.clarification_question,
                now,
                now,
            ),
        )
        mission_id = int(cursor.lastrowid)
        for step in payload.steps:
            conn.execute(
                """
                INSERT INTO mission_steps (
                    mission_id, step_number, title, description, tool_name,
                    input_json, depends_on_json, requires_approval, status,
                    idempotency_key, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (
                    mission_id,
                    step.step_number,
                    step.title,
                    step.description,
                    step.tool_name,
                    json.dumps(step.inputs),
                    json.dumps(step.depends_on),
                    1 if step.requires_approval else 0,
                    f"mission-{mission_id}-step-{step.step_number}-{uuid.uuid4().hex}",
                    now,
                    now,
                ),
            )

    if payload.auto_start and payload.steps and not payload.clarification_question:
        return start_mission(mission_id, user_id=uid)

    mission = get_mission(mission_id, user_id=uid)
    assert mission is not None
    return mission


def get_mission(mission_id: int, *, user_id: int) -> MissionResponse | None:
    uid = _require_valid_user_id(user_id)
    _sync_mission_from_workflow_id(mission_id, user_id=uid)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM missions WHERE id = ? AND user_id = ?", (mission_id, uid)
        ).fetchone()
        if row is None:
            return None
        step_rows = conn.execute(
            "SELECT * FROM mission_steps WHERE mission_id = ? ORDER BY step_number ASC",
            (mission_id,),
        ).fetchall()
    return _build_mission_response(row, step_rows)


def list_missions(*, user_id: int) -> list[MissionResponse]:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id FROM missions WHERE user_id = ? ORDER BY id DESC", (uid,)
        ).fetchall()
    results: list[MissionResponse] = []
    for r in rows:
        m = get_mission(int(r["id"]), user_id=uid)
        if m is not None:
            results.append(m)
    return results


def update_draft_step(
    mission_id: int, step_id: int, payload: MissionStepUpdate, *, user_id: int
) -> MissionResponse | None:
    """Allow editing step title, description, or inputs while mission is in draft."""
    uid = _require_valid_user_id(user_id)
    mission = get_mission(mission_id, user_id=uid)
    if mission is None:
        return None
    if mission.status != "draft":
        raise RuntimeError("Mission steps can only be edited while mission is in draft.")

    step = next((s for s in mission.steps if s.id == step_id), None)
    if step is None:
        raise LookupError(f"Step {step_id} not found in mission {mission_id}.")

    new_inputs = payload.inputs if payload.inputs is not None else step.input_data
    validate_tool_input(step.tool_name, new_inputs)

    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE mission_steps
            SET title = COALESCE(?, title),
                description = COALESCE(?, description),
                input_json = ?,
                updated_at = ?
            WHERE id = ? AND mission_id = ?
            """,
            (
                payload.title,
                payload.description,
                json.dumps(new_inputs),
                now,
                step_id,
                mission_id,
            ),
        )
        conn.execute(
            "UPDATE missions SET updated_at = ? WHERE id = ? AND user_id = ?",
            (now, mission_id, uid),
        )
    return get_mission(mission_id, user_id=uid)


def start_mission(mission_id: int, *, user_id: int) -> MissionResponse:
    """Start executing a draft mission by creating and running a linked workflow."""
    uid = _require_valid_user_id(user_id)
    mission = get_mission(mission_id, user_id=uid)
    if mission is None:
        raise LookupError(f"Mission {mission_id} not found.")
    if mission.linked_workflow_id is not None:
        return mission
    if mission.status != "draft":
        raise RuntimeError(f"Mission {mission_id} is '{mission.status}' and cannot be started.")
    if not mission.steps:
        raise ValueError("Cannot start a mission with no steps.")

    wf_steps = [
        WorkflowPlanStep(
            step_number=s.step_number,
            tool_name=s.tool_name,
            description=s.description,
            inputs=s.input_data,
            depends_on=s.depends_on,
            requires_approval=s.requires_approval,
        )
        for s in mission.steps
    ]
    wf = workflow_service.create_workflow_from_plan(
        instruction=mission.objective,
        goal=mission.title,
        steps=wf_steps,
        auto_run=False,
        user_id=uid,
    )
    wf_step_by_num = {ws.step_number: ws.id for ws in wf.steps}
    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE missions
            SET linked_workflow_id = ?, status = 'active', updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (wf.id, now, mission_id, uid),
        )
        for ms in mission.steps:
            conn.execute(
                """
                UPDATE mission_steps
                SET linked_workflow_step_id = ?, updated_at = ?
                WHERE id = ? AND mission_id = ?
                """,
                (wf_step_by_num.get(ms.step_number), now, ms.id, mission_id),
            )

    workflow_service.run_workflow(wf.id, user_id=uid)
    updated = get_mission(mission_id, user_id=uid)
    assert updated is not None
    return updated


def approve_mission_step(
    mission_id: int, step_id: int, payload: MissionApproveStepRequest, *, user_id: int
) -> MissionResponse:
    """Explicitly approve and run a mission step via its linked workflow step."""
    uid = _require_valid_user_id(user_id)
    mission = get_mission(mission_id, user_id=uid)
    if mission is None:
        raise LookupError(f"Mission {mission_id} not found.")
    if mission.status == "paused":
        raise RuntimeError("Mission is paused. Resume the mission before approving steps.")
    if mission.status in ("completed", "cancelled"):
        raise RuntimeError(f"Cannot approve steps on a {mission.status} mission.")
    if mission.linked_workflow_id is None:
        raise RuntimeError("Mission has not been started yet.")

    step = next((s for s in mission.steps if s.id == step_id), None)
    if step is None or step.linked_workflow_step_id is None:
        raise LookupError(f"Step {step_id} not found in mission {mission_id}.")

    workflow_service.approve_workflow_step(
        mission.linked_workflow_id,
        step.linked_workflow_step_id,
        approved=payload.approved,
        modified_inputs=payload.modified_inputs,
        user_id=uid,
    )
    updated = get_mission(mission_id, user_id=uid)
    assert updated is not None
    return updated


def retry_mission_step(mission_id: int, step_id: int, *, user_id: int) -> MissionResponse:
    """Safely retry a failed mission step via its linked workflow step."""
    uid = _require_valid_user_id(user_id)
    mission = get_mission(mission_id, user_id=uid)
    if mission is None:
        raise LookupError(f"Mission {mission_id} not found.")
    if mission.status == "paused":
        raise RuntimeError("Mission is paused. Resume the mission before retrying steps.")
    if mission.status in ("completed", "cancelled"):
        raise RuntimeError(f"Cannot retry steps on a {mission.status} mission.")
    if mission.linked_workflow_id is None:
        raise RuntimeError("Mission has not been started yet.")

    step = next((s for s in mission.steps if s.id == step_id), None)
    if step is None or step.linked_workflow_step_id is None:
        raise LookupError(f"Step {step_id} not found in mission {mission_id}.")
    if step.linked_resource_id is not None:
        raise RuntimeError(
            f"Step {step_id} already created linked resource {step.linked_resource_type} #{step.linked_resource_id} and cannot be retried."
        )

    workflow_service.retry_workflow_step(
        mission.linked_workflow_id, step.linked_workflow_step_id, user_id=uid
    )
    updated = get_mission(mission_id, user_id=uid)
    assert updated is not None
    return updated


def pause_mission(mission_id: int, *, user_id: int) -> MissionResponse | None:
    uid = _require_valid_user_id(user_id)
    mission = get_mission(mission_id, user_id=uid)
    if mission is None:
        return None
    if mission.status in ("completed", "cancelled"):
        raise RuntimeError(f"Cannot pause a {mission.status} mission.")
    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            "UPDATE missions SET status = 'paused', updated_at = ? WHERE id = ? AND user_id = ?",
            (now, mission_id, uid),
        )
    return get_mission(mission_id, user_id=uid)


def resume_mission(mission_id: int, *, user_id: int) -> MissionResponse | None:
    uid = _require_valid_user_id(user_id)
    mission = get_mission(mission_id, user_id=uid)
    if mission is None:
        return None
    if mission.status != "paused":
        raise RuntimeError(
            f"Cannot resume mission {mission_id} from '{mission.status}' status."
        )
    now = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            "UPDATE missions SET status = 'active', updated_at = ? WHERE id = ? AND user_id = ?",
            (now, mission_id, uid),
        )
    if mission.linked_workflow_id is not None:
        workflow_service.run_workflow(mission.linked_workflow_id, user_id=uid)
    return get_mission(mission_id, user_id=uid)


def cancel_mission(mission_id: int, *, user_id: int) -> MissionResponse | None:
    uid = _require_valid_user_id(user_id)
    mission = get_mission(mission_id, user_id=uid)
    if mission is None:
        return None
    if mission.status == "completed":
        raise RuntimeError("Cannot cancel a completed mission.")
    if mission.status == "cancelled":
        return mission
    now = _utc_now_iso()
    if mission.linked_workflow_id is not None:
        workflow_service.cancel_workflow(mission.linked_workflow_id, user_id=uid)
    with get_connection() as conn:
        conn.execute(
            "UPDATE missions SET status = 'cancelled', updated_at = ? WHERE id = ? AND user_id = ?",
            (now, mission_id, uid),
        )
        conn.execute(
            """
            UPDATE mission_steps
            SET status = 'skipped', updated_at = ?
            WHERE mission_id = ? AND status IN ('pending', 'awaiting_approval')
            """,
            (now, mission_id),
        )
    return get_mission(mission_id, user_id=uid)


def delete_mission(mission_id: int, *, user_id: int) -> bool:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM missions WHERE id = ? AND user_id = ?", (mission_id, uid)
        )
        return cursor.rowcount > 0
