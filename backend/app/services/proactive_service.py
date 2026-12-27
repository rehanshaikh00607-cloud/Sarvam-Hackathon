from datetime import datetime, time, timedelta, timezone

from backend.app.db import get_connection
from backend.app.schemas import (
    BriefingItem,
    DailyBriefingResponse,
    ProactiveInsight,
    ProactiveSettingsResponse,
    ProactiveSettingsUpdate,
)
from backend.app.services import (
    calendar_service,
    goal_service,
    memory_service,
    reminder_service,
    task_service,
    workflow_service,
)

_FREQUENCY_LIMITS: dict[str, int] = {
    "low": 3,
    "balanced": 6,
    "high": 12,
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_reference_now(local_now: str | None) -> tuple[datetime, datetime]:
    """Return (local_dt, utc_dt) from local_now or current UTC time."""
    if local_now and local_now.strip():
        dt = datetime.fromisoformat(local_now.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt, dt.astimezone(timezone.utc)
    now_utc = datetime.now(timezone.utc)
    return now_utc, now_utc


def _require_valid_user_id(user_id: int) -> int:
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("Valid positive user_id is required.")
    return user_id


def get_settings(*, user_id: int) -> ProactiveSettingsResponse:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM proactive_settings WHERE user_id = ?",
            (uid,),
        ).fetchone()
        if row is None:
            now = _utc_now_iso()
            conn.execute(
                """
                INSERT INTO proactive_settings (
                    user_id, enabled, preferred_briefing_time, preferred_language,
                    suggestion_frequency, updated_at
                )
                VALUES (?, 1, '09:00', 'auto', 'balanced', ?)
                """,
                (uid, now),
            )
            row = conn.execute(
                "SELECT * FROM proactive_settings WHERE user_id = ?",
                (uid,),
            ).fetchone()
    return ProactiveSettingsResponse(
        enabled=bool(row["enabled"]),
        preferred_briefing_time=row["preferred_briefing_time"],
        preferred_language=row["preferred_language"],
        suggestion_frequency=row["suggestion_frequency"],
        updated_at=row["updated_at"],
    )


def update_settings(
    payload: ProactiveSettingsUpdate, *, user_id: int
) -> ProactiveSettingsResponse:
    uid = _require_valid_user_id(user_id)
    current = get_settings(user_id=uid)
    now = _utc_now_iso()
    enabled = current.enabled if payload.enabled is None else payload.enabled
    briefing_time = (
        payload.preferred_briefing_time or current.preferred_briefing_time
    )
    preferred_lang = payload.preferred_language or current.preferred_language
    freq = payload.suggestion_frequency or current.suggestion_frequency

    with get_connection() as conn:
        conn.execute(
            """
            UPDATE proactive_settings
            SET enabled = ?,
                preferred_briefing_time = ?,
                preferred_language = ?,
                suggestion_frequency = ?,
                updated_at = ?
            WHERE user_id = ?
            """,
            (1 if enabled else 0, briefing_time, preferred_lang, freq, now, uid),
        )
    return get_settings(user_id=uid)


def _get_dismissed_ids(*, user_id: int) -> set[str]:
    uid = _require_valid_user_id(user_id)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT insight_id FROM dismissed_insights WHERE user_id = ?",
            (uid,),
        ).fetchall()
    return {row["insight_id"] for row in rows}


def dismiss_insight(insight_id: str, *, user_id: int) -> dict[str, str]:
    uid = _require_valid_user_id(user_id)
    cleaned = insight_id.strip()
    if not cleaned:
        raise ValueError("insight_id must not be empty.")
    now = _utc_now_iso()
    with get_connection() as conn:
        existing_dismissal = conn.execute(
            "SELECT 1 FROM dismissed_insights WHERE user_id = ? AND insight_id = ?",
            (uid, cleaned),
        ).fetchone()
        if existing_dismissal is not None:
            conn.execute(
                "UPDATE dismissed_insights SET dismissed_at = ? WHERE user_id = ? AND insight_id = ?",
                (now, uid, cleaned),
            )
        else:
            conn.execute(
                "INSERT INTO dismissed_insights (user_id, insight_id, dismissed_at) VALUES (?, ?, ?)",
                (uid, cleaned, now),
            )
    return {"status": "dismissed", "id": cleaned}


def _briefing_summary_text(
    lang: str,
    events_count: int,
    overdue_count: int,
    upcoming_rem_count: int,
    pending_tasks_count: int,
) -> str:
    if lang.startswith("hi"):
        return (
            f"आज {events_count} कैलेंडर इवेंट, {overdue_count} ओवरड्यू आइटम, "
            f"{upcoming_rem_count} आगामी रिमाइंडर और {pending_tasks_count} लंबित कार्य हैं।"
        )
    if lang.startswith("mr"):
        return (
            f"आज {events_count} कॅलेंडर इव्हेंट्स, {overdue_count} थकीत बाबी, "
            f"{upcoming_rem_count} आगामी स्मरणपत्रे आणि {pending_tasks_count} प्रलंबित कामे आहेत."
        )
    return (
        f"Today: {events_count} calendar event(s), {overdue_count} overdue item(s), "
        f"{upcoming_rem_count} upcoming reminder(s), and {pending_tasks_count} pending task(s)."
    )


def generate_daily_briefing(
    local_now: str | None = None,
    language: str | None = None,
    *,
    user_id: int,
) -> DailyBriefingResponse:
    """Build a factual, source-referenced daily briefing for user_id."""
    uid = _require_valid_user_id(user_id)
    local_dt, now_utc = _parse_reference_now(local_now)
    now_iso = now_utc.isoformat()
    settings = get_settings(user_id=uid)
    active_lang = (
        language
        if language and language not in ("auto", "unknown")
        else (
            settings.preferred_language
            if settings.preferred_language not in ("auto", "unknown")
            else "en-IN"
        )
    )

    local_tz = local_dt.tzinfo or timezone.utc
    day_start_utc = datetime.combine(
        local_dt.date(), time(0, 0), tzinfo=local_tz
    ).astimezone(timezone.utc)
    day_end_utc = datetime.combine(
        local_dt.date(), time(23, 59, 59), tzinfo=local_tz
    ).astimezone(timezone.utc)

    # 1. Today's scheduled calendar events
    events = calendar_service.list_events(
        start_after=day_start_utc.isoformat(),
        end_before=day_end_utc.isoformat(),
        status="scheduled",
        user_id=uid,
    )
    todays_events = [
        BriefingItem(
            title=ev.title,
            detail=f"{ev.start_datetime} — {ev.end_datetime}"
            + (f" ({ev.location})" if ev.location else ""),
            source_ref=f"calendar_event:#{ev.id}",
        )
        for ev in events
    ]

    # 2. Reminders (upcoming & overdue)
    upcoming_rems = reminder_service.list_reminders("upcoming", now_utc=now_iso, user_id=uid)
    overdue_rems = reminder_service.list_reminders("overdue", now_utc=now_iso, user_id=uid)
    completed_rems = reminder_service.list_reminders("completed", now_utc=now_iso, user_id=uid)

    upcoming_reminder_items = [
        BriefingItem(
            title=r.title,
            detail=f"Remind at {r.remind_at_utc} ({r.timezone})",
            source_ref=f"reminder:#{r.id}",
        )
        for r in upcoming_rems[:5]
    ]

    # 3. Tasks (pending, overdue deadlines, high priority, recently completed)
    all_tasks = task_service.list_tasks(user_id=uid)
    pending_tasks = [t for t in all_tasks if t.status == "pending"]
    completed_tasks = [t for t in all_tasks if t.status == "completed"]

    overdue_items: list[BriefingItem] = [
        BriefingItem(
            title=r.title,
            detail=f"Overdue reminder ({r.remind_at_utc})",
            source_ref=f"reminder:#{r.id}",
        )
        for r in overdue_rems
    ]
    for t in pending_tasks:
        if t.deadline:
            try:
                dl_dt = datetime.fromisoformat(t.deadline)
                if dl_dt.tzinfo is None:
                    dl_dt = dl_dt.replace(tzinfo=timezone.utc)
                if dl_dt.astimezone(timezone.utc) < now_utc:
                    overdue_items.append(
                        BriefingItem(
                            title=t.title,
                            detail=f"Overdue task deadline ({t.deadline})",
                            source_ref=f"task:#{t.id}",
                        )
                    )
            except ValueError:
                pass

    pending_task_items = [
        BriefingItem(
            title=t.title,
            detail=f"Priority: {t.priority}"
            + (f" · Deadline: {t.deadline}" if t.deadline else ""),
            source_ref=f"task:#{t.id}",
        )
        for t in pending_tasks[:8]
    ]

    priority_items: list[BriefingItem] = list(overdue_items[:5])
    for t in pending_tasks:
        if t.priority == "high" and not any(
            p.source_ref == f"task:#{t.id}" for p in priority_items
        ):
            priority_items.append(
                BriefingItem(
                    title=t.title,
                    detail="High-priority pending task",
                    source_ref=f"task:#{t.id}",
                )
            )
    for ev in events[:3]:
        priority_items.append(
            BriefingItem(
                title=ev.title,
                detail=f"Scheduled today ({ev.start_datetime})",
                source_ref=f"calendar_event:#{ev.id}",
            )
        )

    recently_completed: list[BriefingItem] = [
        BriefingItem(
            title=t.title,
            detail=f"Completed task (updated {t.updated_at})",
            source_ref=f"task:#{t.id}",
        )
        for t in completed_tasks[:4]
    ] + [
        BriefingItem(
            title=r.title,
            detail=f"Completed reminder ({r.completed_at or r.updated_at})",
            source_ref=f"reminder:#{r.id}",
        )
        for r in completed_rems[:3]
    ]

    # 4. Active project context from Memory
    project_mems = memory_service.list_memories(
        memory_type="project", status="active", limit=5, user_id=uid
    )
    project_context = [
        BriefingItem(
            title=m.content,
            detail=f"Saved project memory ({m.language})",
            source_ref=f"memory:#{m.id}",
        )
        for m in project_mems
    ]

    # 5. Active goals, milestone progress, linked tasks, and blocked/overdue goal steps
    all_goals = goal_service.list_goals(user_id=uid)
    active_goals_raw = [g for g in all_goals if g.status == "active"]
    active_goals: list[BriefingItem] = []
    goal_due_cutoff = now_utc + timedelta(hours=48)
    for g in active_goals_raw:
        linked_task_ids = [
            s.linked_task_id for s in g.steps if s.linked_task_id is not None
        ]
        blocked_steps = [s for s in g.steps if s.status == "blocked"]
        detail_parts = [
            f"{g.completed_steps}/{g.total_steps} milestones ({g.progress_percent}%)"
        ]
        if g.target_date:
            detail_parts.append(f"Target: {g.target_date}")
        if linked_task_ids:
            detail_parts.append(f"{len(linked_task_ids)} linked task(s)")
        if blocked_steps:
            detail_parts.append(f"{len(blocked_steps)} blocked step(s)")
        active_goals.append(
            BriefingItem(
                title=g.title,
                detail=" · ".join(detail_parts),
                source_ref=f"goal:#{g.id}",
            )
        )

        for bs in blocked_steps[:2]:
            priority_items.append(
                BriefingItem(
                    title=f"{g.title}: {bs.title}",
                    detail="Blocked goal step needs attention",
                    source_ref=f"goal:#{g.id}",
                )
            )

        if g.target_date and g.completed_steps < g.total_steps:
            try:
                t_dt = datetime.fromisoformat(g.target_date)
                if t_dt.tzinfo is None:
                    t_dt = t_dt.replace(tzinfo=local_tz)
                t_utc = t_dt.astimezone(timezone.utc)
                if t_utc < now_utc:
                    overdue_items.append(
                        BriefingItem(
                            title=g.title,
                            detail=f"Goal target date passed ({g.target_date}) with {g.total_steps - g.completed_steps} unfinished step(s)",
                            source_ref=f"goal:#{g.id}",
                        )
                    )
                elif t_utc <= goal_due_cutoff:
                    priority_items.append(
                        BriefingItem(
                            title=g.title,
                            detail=f"Goal target approaching ({g.target_date}) — {g.progress_percent}% done",
                            source_ref=f"goal:#{g.id}",
                        )
                    )
            except ValueError:
                pass

    # 6. Recently failed or partially completed workflows
    recent_wfs = workflow_service.list_workflows(user_id=uid)[:10]
    failed_workflows = [
        BriefingItem(
            title=wf.goal,
            detail=f"Workflow #{wf.id} status: {wf.status.replace('_', ' ')}",
            source_ref=f"workflow:#{wf.id}",
        )
        for wf in recent_wfs
        if wf.status in ("failed", "partially_completed")
    ][:5]

    suggested_next_actions: list[str] = []
    if overdue_items:
        suggested_next_actions.append(
            f"Review {len(overdue_items)} overdue item(s) first (starting with '{overdue_items[0].title}')."
        )
    if failed_workflows:
        suggested_next_actions.append(
            f"Inspect failed workflow: '{failed_workflows[0].title}'."
        )
    if any(any(s.status == "blocked" for s in g.steps) for g in active_goals_raw):
        suggested_next_actions.append(
            "Unblock stalled goal milestones in Goals & Follow-Through."
        )
    if any(t.priority == "high" and not t.deadline for t in pending_tasks):
        suggested_next_actions.append(
            "Schedule time on your calendar for unscheduled high-priority tasks."
        )
    if upcoming_reminder_items:
        suggested_next_actions.append(
            f"Prepare for upcoming reminder: '{upcoming_reminder_items[0].title}'."
        )
    if not suggested_next_actions and active_goals:
        suggested_next_actions.append(
            f"Advance active goal: '{active_goals[0].title}'."
        )
    if not suggested_next_actions and pending_tasks:
        suggested_next_actions.append(
            f"Continue with pending task: '{pending_tasks[0].title}'."
        )

    return DailyBriefingResponse(
        generated_at_utc=now_iso,
        language=active_lang,
        summary=_briefing_summary_text(
            active_lang,
            len(todays_events),
            len(overdue_items),
            len(upcoming_reminder_items),
            len(pending_task_items),
        ),
        priority_items=priority_items[:8],
        todays_events=todays_events,
        upcoming_reminders=upcoming_reminder_items,
        overdue_items=overdue_items,
        pending_tasks=pending_task_items,
        recently_completed=recently_completed[:6],
        project_context=project_context,
        active_goals=active_goals,
        failed_workflows=failed_workflows,
        suggested_next_actions=suggested_next_actions,
    )


def generate_insights(local_now: str | None = None, *, user_id: int) -> list[ProactiveInsight]:
    """Deterministically detect actionable insights for user_id without side effects."""
    uid = _require_valid_user_id(user_id)
    settings = get_settings(user_id=uid)
    if not settings.enabled:
        return []

    _, now_utc = _parse_reference_now(local_now)
    now_iso = now_utc.isoformat()
    dismissed = _get_dismissed_ids(user_id=uid)
    insights: list[ProactiveInsight] = []

    # 1. Overdue & approaching reminders
    overdue_rems = reminder_service.list_reminders("overdue", now_utc=now_iso, user_id=uid)
    for rem in overdue_rems:
        iid = f"overdue-reminder-{rem.id}"
        if iid not in dismissed:
            insights.append(
                ProactiveInsight(
                    id=iid,
                    category="overdue_reminder",
                    severity="high",
                    title=f"Overdue reminder: {rem.title}",
                    explanation=f"Scheduled for {rem.remind_at_utc} ({rem.timezone}).",
                    suggested_action="Mark reminder completed, dismiss it, or reschedule.",
                    source_refs=[f"reminder:#{rem.id}"],
                )
            )

    upcoming_rems = reminder_service.list_reminders("upcoming", now_utc=now_iso, user_id=uid)
    soon_cutoff = now_utc + timedelta(hours=2)
    for rem in upcoming_rems:
        rem_dt = datetime.fromisoformat(rem.remind_at_utc).astimezone(timezone.utc)
        if rem_dt <= soon_cutoff:
            iid = f"soon-reminder-{rem.id}"
            if iid not in dismissed:
                insights.append(
                    ProactiveInsight(
                        id=iid,
                        category="approaching_reminder",
                        severity="medium",
                        title=f"Approaching reminder: {rem.title}",
                        explanation=f"Due within 2 hours at {rem.remind_at_utc}.",
                        suggested_action="Review details before the reminder fires.",
                        source_refs=[f"reminder:#{rem.id}"],
                    )
                )

    # 2. Overdue tasks, approaching deadlines, and unscheduled high-priority tasks
    pending_tasks = [t for t in task_service.list_tasks(user_id=uid) if t.status == "pending"]
    deadline_cutoff = now_utc + timedelta(hours=24)
    for t in pending_tasks:
        if t.deadline:
            try:
                dl_dt = datetime.fromisoformat(t.deadline)
                if dl_dt.tzinfo is None:
                    dl_dt = dl_dt.replace(tzinfo=timezone.utc)
                dl_utc = dl_dt.astimezone(timezone.utc)
                if dl_utc < now_utc:
                    iid = f"overdue-task-{t.id}"
                    if iid not in dismissed:
                        insights.append(
                            ProactiveInsight(
                                id=iid,
                                category="overdue_task",
                                severity="high",
                                title=f"Overdue task: {t.title}",
                                explanation=f"Deadline {t.deadline} has passed.",
                                suggested_action="Complete this task or update its deadline.",
                                source_refs=[f"task:#{t.id}"],
                            )
                        )
                elif dl_utc <= deadline_cutoff:
                    iid = f"deadline-task-{t.id}"
                    if iid not in dismissed:
                        insights.append(
                            ProactiveInsight(
                                id=iid,
                                category="approaching_deadline",
                                severity="medium",
                                title=f"Deadline within 24h: {t.title}",
                                explanation=f"Due at {t.deadline}.",
                                suggested_action="Prioritize this task today.",
                                source_refs=[f"task:#{t.id}"],
                            )
                        )
            except ValueError:
                pass
        elif t.priority == "high":
            iid = f"unscheduled-task-{t.id}"
            if iid not in dismissed:
                insights.append(
                    ProactiveInsight(
                        id=iid,
                        category="unscheduled_task",
                        severity="medium",
                        title=f"Unscheduled high-priority task: {t.title}",
                        explanation="High-priority pending task has no deadline or scheduled slot.",
                        suggested_action="Use AI Smart Scheduling to book time for this task.",
                        source_refs=[f"task:#{t.id}"],
                    )
                )

    # 3. Conflicting scheduled calendar events
    scheduled_events = calendar_service.list_events(
        start_after=(now_utc - timedelta(hours=12)).isoformat(),
        status="scheduled",
        user_id=uid,
    )
    seen_pairs: set[tuple[int, int]] = set()
    for ev in scheduled_events:
        conflicts = calendar_service.find_conflicts(
            ev.start_datetime,
            ev.end_datetime,
            all_day=ev.all_day,
            exclude_event_id=ev.id,
            user_id=uid,
        )
        for c in conflicts:
            pair = (min(ev.id, c.id), max(ev.id, c.id))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            iid = f"conflict-events-{pair[0]}-{pair[1]}"
            if iid not in dismissed:
                insights.append(
                    ProactiveInsight(
                        id=iid,
                        category="calendar_conflict",
                        severity="high",
                        title=f"Calendar conflict: {ev.title} & {c.title}",
                        explanation=f"Events #{pair[0]} and #{pair[1]} overlap in schedule.",
                        suggested_action="Reschedule or cancel one of the conflicting events.",
                        source_refs=[f"calendar_event:#{pair[0]}", f"calendar_event:#{pair[1]}"],
                    )
                )

    # 4. Active goals: overdue target dates, approaching milestones, and blocked steps
    local_dt, _ = _parse_reference_now(local_now)
    local_tz = local_dt.tzinfo or timezone.utc
    goal_due_cutoff = now_utc + timedelta(hours=48)
    for g in goal_service.list_goals(user_id=uid):
        if g.status != "active":
            continue
        blocked_steps = [s for s in g.steps if s.status == "blocked"]
        if blocked_steps:
            iid = f"goal-blocked-{g.id}"
            if iid not in dismissed:
                insights.append(
                    ProactiveInsight(
                        id=iid,
                        category="goal_blocked",
                        severity="high",
                        title=f"Blocked milestone in goal: {g.title}",
                        explanation=f"{len(blocked_steps)} step(s) blocked (e.g. '{blocked_steps[0].title}').",
                        suggested_action="Open Goals to review or retry the blocked milestone.",
                        source_refs=[f"goal:#{g.id}"],
                    )
                )
        if g.target_date and g.completed_steps < g.total_steps:
            try:
                t_dt = datetime.fromisoformat(g.target_date)
                if t_dt.tzinfo is None:
                    t_dt = t_dt.replace(tzinfo=local_tz)
                t_utc = t_dt.astimezone(timezone.utc)
                if t_utc < now_utc:
                    iid = f"goal-overdue-{g.id}"
                    if iid not in dismissed:
                        insights.append(
                            ProactiveInsight(
                                id=iid,
                                category="goal_overdue",
                                severity="high",
                                title=f"Overdue goal target: {g.title}",
                                explanation=f"Target date {g.target_date} passed with {g.total_steps - g.completed_steps} unfinished step(s).",
                                suggested_action="Review unfinished milestones or update target date in Goals.",
                                source_refs=[f"goal:#{g.id}"],
                            )
                        )
                elif t_utc <= goal_due_cutoff:
                    iid = f"goal-due-{g.id}"
                    if iid not in dismissed:
                        insights.append(
                            ProactiveInsight(
                                id=iid,
                                category="goal_milestone_due",
                                severity="medium",
                                title=f"Goal target approaching: {g.title}",
                                explanation=f"Due {g.target_date} ({g.completed_steps}/{g.total_steps} steps done).",
                                suggested_action="Execute the next pending milestone in Goals.",
                                source_refs=[f"goal:#{g.id}"],
                            )
                        )
            except ValueError:
                pass

    # 5. Recently failed workflows needing attention
    for wf in workflow_service.list_workflows(user_id=uid)[:10]:
        if wf.status in ("failed", "partially_completed"):
            iid = f"failed-workflow-{wf.id}"
            if iid not in dismissed:
                insights.append(
                    ProactiveInsight(
                        id=iid,
                        category="failed_workflow",
                        severity="high",
                        title=f"Workflow #{wf.id} {wf.status.replace('_', ' ')}: {wf.goal}",
                        explanation="A recent workflow did not complete all steps.",
                        suggested_action="Open the workflow to review errors or retry eligible failed steps.",
                        source_refs=[f"workflow:#{wf.id}"],
                    )
                )

    # 6. Active projects with pending tasks
    project_mems = memory_service.list_memories(
        memory_type="project", status="active", limit=5, user_id=uid
    )
    for mem in project_mems:
        if pending_tasks:
            iid = f"project-tasks-{mem.id}"
            if iid not in dismissed:
                insights.append(
                    ProactiveInsight(
                        id=iid,
                        category="project_pending",
                        severity="low",
                        title=f"Active project context: {mem.content}",
                        explanation=f"You have {len(pending_tasks)} pending task(s) in your workspace.",
                        suggested_action="Review pending tasks or plan a workflow for this project.",
                        source_refs=[f"memory:#{mem.id}", f"task:#{pending_tasks[0].id}"],
                    )
                )

    limit = _FREQUENCY_LIMITS.get(settings.suggestion_frequency, 6)
    return insights[:limit]
