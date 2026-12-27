from datetime import datetime, time, timedelta, timezone

from backend.app.schemas import (
    SmartScheduleRequest,
    SmartScheduleResponse,
    SuggestedSlot,
    parse_tz_aware_iso,
)
from backend.app.services import calendar_service
from backend.app.services.sarvam_service import (
    SarvamUpstreamError,
    interpret_scheduling_request,
)

MAX_SUGGESTED_SLOTS = 5

TIME_WINDOW_BOUNDARIES: dict[str, tuple[time, time]] = {
    "early_morning": (time(6, 0), time(9, 0)),
    "morning": (time(8, 0), time(12, 0)),
    "afternoon": (time(12, 0), time(17, 0)),
    "evening": (time(17, 0), time(21, 0)),
    "night": (time(20, 0), time(23, 59)),
    "flexible": (time(8, 0), time(20, 0)),
}


def _apply_period_boundaries(
    raw_start: datetime,
    raw_end: datetime,
    time_period: str | None,
    local_tz: timezone,
) -> tuple[datetime, datetime]:
    """Clamp a single-day named period to its configured local-timezone bounds."""
    if not time_period or time_period not in TIME_WINDOW_BOUNDARIES:
        return raw_start, raw_end

    local_start = raw_start.astimezone(local_tz)
    local_end = raw_end.astimezone(local_tz)
    if local_start.date() != local_end.date():
        return raw_start, raw_end

    bound_start, bound_end = TIME_WINDOW_BOUNDARIES[time_period]
    period_start = datetime.combine(local_start.date(), bound_start, tzinfo=local_tz)
    period_end = datetime.combine(local_start.date(), bound_end, tzinfo=local_tz)

    clamped_start = max(local_start, period_start)
    clamped_end = min(local_end, period_end)
    return clamped_start, clamped_end


def suggest_schedule(
    payload: SmartScheduleRequest, *, user_id: int
) -> SmartScheduleResponse:
    """Interpret a natural-language request and compute deterministic free slots for user_id."""
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise ValueError("Valid positive user_id is required.")
    interpretation = interpret_scheduling_request(
        payload.request, payload.local_now
    )

    if (
        interpretation.needs_clarification
        or not interpretation.range_start
        or not interpretation.range_end
    ):
        return SmartScheduleResponse(
            needs_clarification=True,
            clarification_question=(
                interpretation.clarification_question
                or "Please clarify the date, time window, and duration for this event."
            ),
            title=interpretation.title,
            description=interpretation.description,
            location=interpretation.location,
            duration_minutes=interpretation.duration_minutes,
            range_start=interpretation.range_start,
            range_end=interpretation.range_end,
            constraints_summary=interpretation.constraints_summary,
            suggested_slots=[],
        )

    try:
        local_now_dt = datetime.fromisoformat(payload.local_now)
        local_tz = local_now_dt.tzinfo or timezone.utc
        raw_start = datetime.fromisoformat(interpretation.range_start)
        raw_end = datetime.fromisoformat(interpretation.range_end)
        if raw_start.tzinfo is None:
            raw_start = raw_start.replace(tzinfo=local_tz)
        if raw_end.tzinfo is None:
            raw_end = raw_end.replace(tzinfo=local_tz)
        bounded_start, bounded_end = _apply_period_boundaries(
            raw_start,
            raw_end,
            interpretation.time_period,
            local_tz,  # type: ignore[arg-type]
        )
        range_start_utc = max(
            bounded_start.astimezone(timezone.utc),
            local_now_dt.astimezone(timezone.utc),
        )
        range_end_utc = bounded_end.astimezone(timezone.utc)
        # Validate via shared parser for consistency.
        parse_tz_aware_iso(range_start_utc.isoformat(), "range_start")
        parse_tz_aware_iso(range_end_utc.isoformat(), "range_end")
    except ValueError as exc:
        raise SarvamUpstreamError(
            "Unable to interpret the requested date/time window. Please try rephrasing your request."
        ) from exc

    duration_delta = timedelta(minutes=interpretation.duration_minutes)
    if range_end_utc - range_start_utc < duration_delta:
        return SmartScheduleResponse(
            needs_clarification=False,
            clarification_question=None,
            title=interpretation.title,
            description=interpretation.description,
            location=interpretation.location,
            duration_minutes=interpretation.duration_minutes,
            range_start=range_start_utc.isoformat(),
            range_end=range_end_utc.isoformat(),
            constraints_summary=interpretation.constraints_summary,
            suggested_slots=[],
        )

    availability = calendar_service.find_available_slots(
        range_start_utc.isoformat(),
        range_end_utc.isoformat(),
        duration_minutes=interpretation.duration_minutes,
        user_id=user_id,
    )

    suggestions: list[SuggestedSlot] = []
    for slot in availability.available_slots:
        if len(suggestions) >= MAX_SUGGESTED_SLOTS:
            break
        slot_start = datetime.fromisoformat(slot.start_datetime)
        slot_end = slot_start + duration_delta
        if slot_start >= range_start_utc and slot_end <= range_end_utc:
            suggestions.append(
                SuggestedSlot(
                    start_datetime=slot_start.isoformat(),
                    end_datetime=slot_end.isoformat(),
                    duration_minutes=interpretation.duration_minutes,
                    window_end_datetime=slot.end_datetime,
                )
            )

    return SmartScheduleResponse(
        needs_clarification=False,
        clarification_question=None,
        title=interpretation.title,
        description=interpretation.description,
        location=interpretation.location,
        duration_minutes=interpretation.duration_minutes,
        range_start=range_start_utc.isoformat(),
        range_end=range_end_utc.isoformat(),
        constraints_summary=interpretation.constraints_summary,
        suggested_slots=suggestions,
    )
