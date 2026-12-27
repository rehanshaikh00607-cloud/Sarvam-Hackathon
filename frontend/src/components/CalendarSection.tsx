import { FormEvent, useEffect, useState } from "react";

type CalendarEventStatus = "scheduled" | "cancelled";
type CalendarOperation = "create" | "update" | "cancel" | "delete";
type CalendarReceiptStatus = "succeeded" | "failed";

interface CalendarEventRecord {
  id: number;
  title: string;
  description: string | null;
  start_datetime: string;
  end_datetime: string;
  all_day: boolean;
  location: string | null;
  status: CalendarEventStatus;
  created_at: string;
  updated_at: string;
}

interface CalendarReceiptRecord {
  execution_id: string;
  operation: CalendarOperation;
  summary: string;
  execution_status: CalendarReceiptStatus;
  event_id: number | null;
  error_message: string | null;
  executed_at: string;
}

interface EventDraftForm {
  title: string;
  description: string;
  start: string;
  end: string;
  allDay: boolean;
  location: string;
}

interface AvailableTimeSlot {
  start_datetime: string;
  end_datetime: string;
  duration_minutes: number;
}

interface SuggestedSlot {
  start_datetime: string;
  end_datetime: string;
  duration_minutes: number;
  window_end_datetime: string;
}

interface SmartScheduleResponse {
  needs_clarification: boolean;
  clarification_question: string | null;
  title: string | null;
  description: string | null;
  location: string | null;
  duration_minutes: number;
  range_start: string | null;
  range_end: string | null;
  constraints_summary: string | null;
  suggested_slots: SuggestedSlot[];
}

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

function toLocalDateKey(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(
    date.getDate()
  )}`;
}

function toLocalDatetimeInput(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "";
  return `${toLocalDateKey(date)}T${pad2(date.getHours())}:${pad2(
    date.getMinutes()
  )}`;
}

function toLocalDateInput(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "";
  return toLocalDateKey(date);
}

function formatWithLocalOffset(date: Date): string {
  const offsetMinutes = -date.getTimezoneOffset();
  const sign = offsetMinutes >= 0 ? "+" : "-";
  const absMinutes = Math.abs(offsetMinutes);
  const offsetHours = pad2(Math.floor(absMinutes / 60));
  const offsetMins = pad2(absMinutes % 60);
  return `${toLocalDateKey(date)}T${pad2(date.getHours())}:${pad2(
    date.getMinutes()
  )}:${pad2(date.getSeconds())}${sign}${offsetHours}:${offsetMins}`;
}

function localInputToTzAwareIso(
  localValue: string,
  allDay: boolean,
  isEndOfAllDay = false
): string {
  if (allDay) {
    const parts = localValue.split("-").map(Number);
    if (parts.length !== 3 || parts.some(Number.isNaN)) {
      throw new Error("Please select a valid date.");
    }
    const [year, month, day] = parts;
    const date = new Date(
      year,
      month - 1,
      day,
      isEndOfAllDay ? 23 : 0,
      isEndOfAllDay ? 59 : 0,
      isEndOfAllDay ? 59 : 0
    );
    return formatWithLocalOffset(date);
  }

  const parsed = new Date(localValue);
  if (Number.isNaN(parsed.getTime())) {
    throw new Error("Please enter a valid date and time.");
  }
  return formatWithLocalOffset(parsed);
}

function eventOccursOnDate(ev: CalendarEventRecord, dateKey: string): boolean {
  const startKey = toLocalDateInput(ev.start_datetime);
  const endKey = toLocalDateInput(ev.end_datetime);
  if (!startKey || !endKey) return false;
  return dateKey >= startKey && dateKey <= endKey;
}

function formatEventTimeRange(ev: CalendarEventRecord): string {
  if (ev.all_day) {
    const startKey = toLocalDateInput(ev.start_datetime);
    const endKey = toLocalDateInput(ev.end_datetime);
    return startKey === endKey
      ? `${startKey} · All day`
      : `${startKey} to ${endKey} · All day`;
  }
  const start = new Date(ev.start_datetime);
  const end = new Date(ev.end_datetime);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
    return `${ev.start_datetime} — ${ev.end_datetime}`;
  }
  return `${start.toLocaleString()} — ${end.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  })}`;
}

function formatTimestamp(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  return date.toLocaleString();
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

function buildDefaultDraft(dateKey: string): EventDraftForm {
  return {
    title: "",
    description: "",
    start: `${dateKey}T09:00`,
    end: `${dateKey}T10:00`,
    allDay: false,
    location: "",
  };
}

export default function CalendarSection() {
  const today = new Date();
  const todayKey = toLocalDateKey(today);

  const [viewYear, setViewYear] = useState(today.getFullYear());
  const [viewMonth, setViewMonth] = useState(today.getMonth());
  const [selectedDateKey, setSelectedDateKey] = useState(todayKey);

  const [events, setEvents] = useState<CalendarEventRecord[]>([]);
  const [receipts, setReceipts] = useState<CalendarReceiptRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [isCreating, setIsCreating] = useState(false);
  const [createForm, setCreateForm] = useState<EventDraftForm>(() =>
    buildDefaultDraft(todayKey)
  );
  const [createError, setCreateError] = useState<string | null>(null);
  const [createConflicts, setCreateConflicts] = useState<CalendarEventRecord[]>(
    []
  );
  const [isSubmittingCreate, setIsSubmittingCreate] = useState(false);

  const [viewingEvent, setViewingEvent] =
    useState<CalendarEventRecord | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editForm, setEditForm] = useState<EventDraftForm | null>(null);
  const [editError, setEditError] = useState<string | null>(null);
  const [editConflicts, setEditConflicts] = useState<CalendarEventRecord[]>([]);

  const [availabilityDuration, setAvailabilityDuration] = useState(30);
  const [availableSlots, setAvailableSlots] = useState<
    AvailableTimeSlot[] | null
  >(null);
  const [availabilityLoading, setAvailabilityLoading] = useState(false);
  const [availabilityError, setAvailabilityError] = useState<string | null>(
    null
  );

  const [smartRequest, setSmartRequest] = useState("");
  const [smartLoading, setSmartLoading] = useState(false);
  const [smartError, setSmartError] = useState<string | null>(null);
  const [canRetrySmart, setCanRetrySmart] = useState(false);
  const [lastSmartPayload, setLastSmartPayload] = useState<{
    request: string;
    local_now: string;
  } | null>(null);
  const [smartResult, setSmartResult] = useState<SmartScheduleResponse | null>(
    null
  );
  const [prefillInfo, setPrefillInfo] = useState<{
    durationMinutes: number;
    needsTitle: boolean;
  } | null>(null);

  const [confirmCancelId, setConfirmCancelId] = useState<number | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [pendingActionIds, setPendingActionIds] = useState<
    Record<number, "loading" | "saving" | "cancelling" | "deleting">
  >({});

  async function refreshCalendarData() {
    const [eventsRes, receiptsRes] = await Promise.all([
      fetch("/api/calendar/events"),
      fetch("/api/calendar/receipts"),
    ]);
    if (!eventsRes.ok) {
      throw new Error(`HTTP ${eventsRes.status}`);
    }
    const eventsData: CalendarEventRecord[] = await eventsRes.json();
    const receiptsData: CalendarReceiptRecord[] = receiptsRes.ok
      ? await receiptsRes.json()
      : [];
    setEvents(eventsData);
    setReceipts(receiptsData);
  }

  useEffect(() => {
    let isMounted = true;

    async function loadInitial() {
      try {
        const [eventsRes, receiptsRes] = await Promise.all([
          fetch("/api/calendar/events"),
          fetch("/api/calendar/receipts"),
        ]);
        if (!eventsRes.ok) {
          throw new Error(`HTTP ${eventsRes.status}`);
        }
        const eventsData: CalendarEventRecord[] = await eventsRes.json();
        const receiptsData: CalendarReceiptRecord[] = receiptsRes.ok
          ? await receiptsRes.json()
          : [];
        if (isMounted) {
          setEvents(eventsData);
          setReceipts(receiptsData);
          setError(null);
        }
      } catch (err) {
        if (isMounted) {
          setError(
            err instanceof Error && err.message
              ? err.message
              : "Unable to load calendar events."
          );
        }
      } finally {
        if (isMounted) {
          setLoading(false);
        }
      }
    }

    loadInitial();
    return () => {
      isMounted = false;
    };
  }, []);

  function goToPreviousMonth() {
    if (viewMonth === 0) {
      setViewYear((y) => y - 1);
      setViewMonth(11);
    } else {
      setViewMonth((m) => m - 1);
    }
  }

  function goToNextMonth() {
    if (viewMonth === 11) {
      setViewYear((y) => y + 1);
      setViewMonth(0);
    } else {
      setViewMonth((m) => m + 1);
    }
  }

  function goToToday() {
    const now = new Date();
    const nowKey = toLocalDateKey(now);
    setViewYear(now.getFullYear());
    setViewMonth(now.getMonth());
    setSelectedDateKey(nowKey);
  }

  function toggleCreateAllDay(checked: boolean) {
    setCreateForm((prev) => ({
      ...prev,
      allDay: checked,
      start: checked
        ? prev.start.slice(0, 10) || selectedDateKey
        : `${prev.start.slice(0, 10) || selectedDateKey}T09:00`,
      end: checked
        ? prev.end.slice(0, 10) || selectedDateKey
        : `${prev.end.slice(0, 10) || selectedDateKey}T10:00`,
    }));
  }

  function toggleEditAllDay(checked: boolean) {
    setEditForm((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        allDay: checked,
        start: checked
          ? prev.start.slice(0, 10)
          : `${prev.start.slice(0, 10)}T09:00`,
        end: checked
          ? prev.end.slice(0, 10)
          : `${prev.end.slice(0, 10)}T10:00`,
      };
    });
  }

  async function submitCreateEvent(allowConflict: boolean) {
    if (isSubmittingCreate) return;

    const trimmedTitle = createForm.title.trim();
    if (!trimmedTitle) {
      setCreateError("Event title is required.");
      return;
    }

    let startIso: string;
    let endIso: string;
    try {
      startIso = localInputToTzAwareIso(createForm.start, createForm.allDay);
      endIso = localInputToTzAwareIso(createForm.end, createForm.allDay, true);
    } catch (err) {
      setCreateError(
        err instanceof Error ? err.message : "Invalid date/time values."
      );
      return;
    }

    const startMs = new Date(startIso).getTime();
    const endMs = new Date(endIso).getTime();
    if (createForm.allDay ? endMs < startMs : endMs <= startMs) {
      setCreateError(
        createForm.allDay
          ? "End date must be on or after start date."
          : "End date and time must be later than start date and time."
      );
      return;
    }

    setIsSubmittingCreate(true);
    setCreateError(null);

    try {
      if (!allowConflict) {
        const checkRes = await fetch("/api/calendar/conflicts/check", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            start_datetime: startIso,
            end_datetime: endIso,
            all_day: createForm.allDay,
          }),
        });
        if (checkRes.ok) {
          const checkData: {
            has_conflict: boolean;
            conflicts: CalendarEventRecord[];
          } = await checkRes.json();
          if (checkData.has_conflict) {
            setCreateConflicts(checkData.conflicts);
            return;
          }
        }
      }

      const response = await fetch("/api/calendar/events", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: trimmedTitle,
          description: createForm.description.trim() || null,
          start_datetime: startIso,
          end_datetime: endIso,
          all_day: createForm.allDay,
          location: createForm.location.trim() || null,
          allow_conflict: allowConflict,
        }),
      });

      if (response.status === 409) {
        const body = await response.json().catch(() => null);
        const conflicts = body?.detail?.conflicts;
        if (Array.isArray(conflicts)) {
          setCreateConflicts(conflicts);
          return;
        }
      }

      if (!response.ok) {
        let detail = `Failed to create event (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback status message.
        }
        throw new Error(detail);
      }

      const created: CalendarEventRecord = await response.json();
      await refreshCalendarData();
      setSelectedDateKey(toLocalDateInput(created.start_datetime));
      setCreateForm(buildDefaultDraft(selectedDateKey));
      setCreateConflicts([]);
      setPrefillInfo(null);
      setAvailableSlots(null);
      setIsCreating(false);
      setError(null);
    } catch (err) {
      setCreateError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to create event."
      );
    } finally {
      setIsSubmittingCreate(false);
    }
  }

  async function handleCreateSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setCreateConflicts([]);
    await submitCreateEvent(false);
  }

  async function handleViewEvent(eventId: number) {
    if (pendingActionIds[eventId]) return;
    if (viewingEvent?.id === eventId) {
      setViewingEvent(null);
      return;
    }

    setPendingActionIds((prev) => ({ ...prev, [eventId]: "loading" }));
    setError(null);

    try {
      const response = await fetch(`/api/calendar/events/${eventId}`);
      if (!response.ok) {
        let detail = `Failed to load event details (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback status message.
        }
        throw new Error(detail);
      }
      const fresh: CalendarEventRecord = await response.json();
      setViewingEvent(fresh);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to load event details."
      );
    } finally {
      setPendingActionIds((prev) => {
        const next = { ...prev };
        delete next[eventId];
        return next;
      });
    }
  }

  function startEditing(ev: CalendarEventRecord) {
    setConfirmCancelId(null);
    setConfirmDeleteId(null);
    setViewingEvent(null);
    setEditingId(ev.id);
    setEditForm({
      title: ev.title,
      description: ev.description ?? "",
      start: ev.all_day
        ? toLocalDateInput(ev.start_datetime)
        : toLocalDatetimeInput(ev.start_datetime),
      end: ev.all_day
        ? toLocalDateInput(ev.end_datetime)
        : toLocalDatetimeInput(ev.end_datetime),
      allDay: ev.all_day,
      location: ev.location ?? "",
    });
    setEditError(null);
  }

  function cancelEditing() {
    setEditingId(null);
    setEditForm(null);
    setEditError(null);
    setEditConflicts([]);
  }

  async function handleSaveEdit(
    ev: CalendarEventRecord,
    allowConflict = false
  ) {
    if (pendingActionIds[ev.id] || !editForm) return;

    const trimmedTitle = editForm.title.trim();
    if (!trimmedTitle) {
      setEditError("Event title cannot be empty.");
      return;
    }

    let startIso: string;
    let endIso: string;
    try {
      startIso = localInputToTzAwareIso(editForm.start, editForm.allDay);
      endIso = localInputToTzAwareIso(editForm.end, editForm.allDay, true);
    } catch (err) {
      setEditError(
        err instanceof Error ? err.message : "Invalid date/time values."
      );
      return;
    }

    const startMs = new Date(startIso).getTime();
    const endMs = new Date(endIso).getTime();
    if (editForm.allDay ? endMs < startMs : endMs <= startMs) {
      setEditError(
        editForm.allDay
          ? "End date must be on or after start date."
          : "End date and time must be later than start date and time."
      );
      return;
    }

    setPendingActionIds((prev) => ({ ...prev, [ev.id]: "saving" }));
    setEditError(null);

    try {
      if (!allowConflict) {
        const checkRes = await fetch("/api/calendar/conflicts/check", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            start_datetime: startIso,
            end_datetime: endIso,
            all_day: editForm.allDay,
            exclude_event_id: ev.id,
          }),
        });
        if (checkRes.ok) {
          const checkData: {
            has_conflict: boolean;
            conflicts: CalendarEventRecord[];
          } = await checkRes.json();
          if (checkData.has_conflict) {
            setEditConflicts(checkData.conflicts);
            return;
          }
        }
      }

      const response = await fetch(`/api/calendar/events/${ev.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: trimmedTitle,
          description: editForm.description.trim() || null,
          start_datetime: startIso,
          end_datetime: endIso,
          all_day: editForm.allDay,
          location: editForm.location.trim() || null,
          allow_conflict: allowConflict,
        }),
      });

      if (response.status === 409) {
        const body = await response.json().catch(() => null);
        const conflicts = body?.detail?.conflicts;
        if (Array.isArray(conflicts)) {
          setEditConflicts(conflicts);
          return;
        }
      }

      if (!response.ok) {
        let detail = `Failed to update event (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback status message.
        }
        throw new Error(detail);
      }

      await refreshCalendarData();
      setAvailableSlots(null);
      cancelEditing();
    } catch (err) {
      setEditError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to save event changes."
      );
    } finally {
      setPendingActionIds((prev) => {
        const next = { ...prev };
        delete next[ev.id];
        return next;
      });
    }
  }

  async function handleCheckAvailability() {
    if (availabilityLoading) return;
    setAvailabilityLoading(true);
    setAvailabilityError(null);

    try {
      const startIso = localInputToTzAwareIso(
        `${selectedDateKey}T08:00`,
        false
      );
      const endIso = localInputToTzAwareIso(`${selectedDateKey}T20:00`, false);
      const response = await fetch("/api/calendar/availability", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          start_datetime: startIso,
          end_datetime: endIso,
          duration_minutes: availabilityDuration,
        }),
      });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const data: { available_slots: AvailableTimeSlot[] } =
        await response.json();
      setAvailableSlots(data.available_slots);
    } catch (err) {
      setAvailabilityError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to check availability."
      );
    } finally {
      setAvailabilityLoading(false);
    }
  }

  async function runSmartSchedule(retryPayload?: {
    request: string;
    local_now: string;
  }) {
    if (smartLoading) return;

    const payload = retryPayload ?? {
      request: smartRequest.trim(),
      local_now: formatWithLocalOffset(new Date()),
    };

    if (!payload.request) {
      setSmartError("Please enter a scheduling request.");
      setCanRetrySmart(false);
      return;
    }

    setLastSmartPayload(payload);
    setSmartLoading(true);
    setSmartError(null);
    setCanRetrySmart(false);

    try {
      const response = await fetch("/api/calendar/smart-schedule", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        let detail =
          "Unable to generate schedule suggestions right now. Please retry.";
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback status message.
        }
        throw new Error(detail);
      }

      const data: SmartScheduleResponse = await response.json();
      setSmartResult(data);
    } catch (err) {
      setCanRetrySmart(true);
      setSmartError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to generate schedule suggestions. Please retry."
      );
    } finally {
      setSmartLoading(false);
    }
  }

  async function handleSmartScheduleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await runSmartSchedule();
  }

  function handleUseSuggestedSlot(slot: SuggestedSlot) {
    if (!smartResult) return;
    const existingTitle = isCreating ? createForm.title.trim() : "";
    const existingDescription = isCreating ? createForm.description.trim() : "";
    const existingLocation = isCreating ? createForm.location.trim() : "";

    const resolvedTitle = existingTitle || smartResult.title?.trim() || "";
    const resolvedDescription =
      existingDescription || smartResult.description?.trim() || "";
    const resolvedLocation =
      existingLocation || smartResult.location?.trim() || "";

    setCreateForm({
      title: resolvedTitle,
      description: resolvedDescription,
      start: toLocalDatetimeInput(slot.start_datetime),
      end: toLocalDatetimeInput(slot.end_datetime),
      allDay: false,
      location: resolvedLocation,
    });
    setSelectedDateKey(toLocalDateInput(slot.start_datetime));
    setPrefillInfo({
      durationMinutes: slot.duration_minutes,
      needsTitle: !resolvedTitle,
    });
    setCreateConflicts([]);
    setCreateError(null);
    setIsCreating(true);
  }

  async function handleCancelEvent(eventId: number) {
    if (pendingActionIds[eventId]) return;

    setPendingActionIds((prev) => ({ ...prev, [eventId]: "cancelling" }));
    setError(null);

    try {
      const response = await fetch(`/api/calendar/events/${eventId}/cancel`, {
        method: "POST",
      });
      if (!response.ok) {
        let detail = `Failed to cancel event (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback status message.
        }
        throw new Error(detail);
      }
      await refreshCalendarData();
      setConfirmCancelId(null);
      if (viewingEvent?.id === eventId) {
        setViewingEvent(await response.json().catch(() => null));
      }
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to cancel event."
      );
    } finally {
      setPendingActionIds((prev) => {
        const next = { ...prev };
        delete next[eventId];
        return next;
      });
    }
  }

  async function handleDeleteEvent(eventId: number) {
    if (pendingActionIds[eventId]) return;

    setPendingActionIds((prev) => ({ ...prev, [eventId]: "deleting" }));
    setError(null);

    try {
      const response = await fetch(`/api/calendar/events/${eventId}`, {
        method: "DELETE",
      });
      if (!response.ok) {
        let detail = `Failed to delete event (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback status message.
        }
        throw new Error(detail);
      }
      await refreshCalendarData();
      setConfirmDeleteId(null);
      if (viewingEvent?.id === eventId) setViewingEvent(null);
      if (editingId === eventId) cancelEditing();
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Unable to delete event."
      );
    } finally {
      setPendingActionIds((prev) => {
        const next = { ...prev };
        delete next[eventId];
        return next;
      });
    }
  }

  const firstDayOfMonth = new Date(viewYear, viewMonth, 1).getDay();
  const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
  const monthLabel = new Date(viewYear, viewMonth, 1).toLocaleString(
    undefined,
    { month: "long", year: "numeric" }
  );

  const calendarCells: Array<{ day: number | null; dateKey: string | null }> =
    [];
  for (let i = 0; i < firstDayOfMonth; i += 1) {
    calendarCells.push({ day: null, dateKey: null });
  }
  for (let day = 1; day <= daysInMonth; day += 1) {
    const key = `${viewYear}-${pad2(viewMonth + 1)}-${pad2(day)}`;
    calendarCells.push({ day, dateKey: key });
  }

  const selectedDayEvents = events.filter((ev) =>
    eventOccursOnDate(ev, selectedDateKey)
  );

  return (
    <section
      id="calendar-section"
      className="saved-tasks-section"
      aria-label="Calendar"
    >
      <div className="saved-tasks-header">
        <div className="docs-header-left">
          <h2 className="plan-title">Calendar</h2>
          <span className="saved-count">{events.length} events</span>
        </div>
        <button
          type="button"
          className="create-doc-button"
          onClick={() => {
            if (!isCreating) {
              setCreateForm(buildDefaultDraft(selectedDateKey));
              setPrefillInfo(null);
            }
            setIsCreating((prev) => !prev);
            setCreateError(null);
          }}
          disabled={isSubmittingCreate}
        >
          {isCreating ? "Close Form" : "New Event"}
        </button>
      </div>

      {isCreating && (
        <form className="doc-form-panel" onSubmit={handleCreateSubmit} noValidate>
          <p className="approval-heading">Create a local calendar event</p>
          {prefillInfo && (
            <div
              className={
                prefillInfo.needsTitle
                  ? "cal-conflict-warning"
                  : "doc-download-success"
              }
              role="status"
            >
              <span>
                Prefilled from AI suggestion (Duration:{" "}
                <strong>{prefillInfo.durationMinutes} min</strong>).
              </span>
              {prefillInfo.needsTitle && (
                <span>
                  {" "}
                  Event title could not be determined — please enter a title
                  before saving.
                </span>
              )}
            </div>
          )}
          <div className="approval-grid">
            <div className="approval-row">
              <label className="field" htmlFor="cal-create-title">
                <span className="field-label">Title *</span>
                <input
                  id="cal-create-title"
                  name="title"
                  type="text"
                  className="field-input"
                  placeholder="Event title"
                  value={createForm.title}
                  onChange={(e) => {
                    const val = e.target.value;
                    setCreateForm({ ...createForm, title: val });
                    if (createError) setCreateError(null);
                    if (prefillInfo) {
                      setPrefillInfo({
                        ...prefillInfo,
                        needsTitle: !val.trim(),
                      });
                    }
                  }}
                  disabled={isSubmittingCreate}
                />
              </label>

              <label className="field" htmlFor="cal-create-location">
                <span className="field-label">Location (optional)</span>
                <input
                  id="cal-create-location"
                  name="location"
                  type="text"
                  className="field-input"
                  placeholder="e.g. Room 204"
                  value={createForm.location}
                  onChange={(e) =>
                    setCreateForm({ ...createForm, location: e.target.value })
                  }
                  disabled={isSubmittingCreate}
                />
              </label>
            </div>

            <label className="cal-checkbox-label" htmlFor="cal-create-allday">
              <input
                id="cal-create-allday"
                name="all_day"
                type="checkbox"
                checked={createForm.allDay}
                onChange={(e) => toggleCreateAllDay(e.target.checked)}
                disabled={isSubmittingCreate}
              />
              <span>All-day event</span>
            </label>

            <div className="cal-datetime-row">
              <label className="field" htmlFor="cal-create-start">
                <span className="field-label">
                  {createForm.allDay ? "Start date *" : "Start date & time *"}
                </span>
                <input
                  id="cal-create-start"
                  name="start_datetime"
                  type={createForm.allDay ? "date" : "datetime-local"}
                  className="field-input"
                  value={createForm.start}
                  onChange={(e) => {
                    setCreateForm({ ...createForm, start: e.target.value });
                    if (createError) setCreateError(null);
                  }}
                  disabled={isSubmittingCreate}
                />
              </label>

              <label className="field" htmlFor="cal-create-end">
                <span className="field-label">
                  {createForm.allDay ? "End date *" : "End date & time *"}
                </span>
                <input
                  id="cal-create-end"
                  name="end_datetime"
                  type={createForm.allDay ? "date" : "datetime-local"}
                  className="field-input"
                  value={createForm.end}
                  onChange={(e) => {
                    setCreateForm({ ...createForm, end: e.target.value });
                    if (createError) setCreateError(null);
                  }}
                  disabled={isSubmittingCreate}
                />
              </label>
            </div>

            <label className="field" htmlFor="cal-create-description">
              <span className="field-label">Description (optional)</span>
              <textarea
                id="cal-create-description"
                name="description"
                className="field-input field-textarea"
                rows={2}
                placeholder="Event notes or agenda..."
                value={createForm.description}
                onChange={(e) =>
                  setCreateForm({ ...createForm, description: e.target.value })
                }
                disabled={isSubmittingCreate}
              />
            </label>
          </div>

          {createError && (
            <div className="step-error" role="alert">
              {createError}
            </div>
          )}

          {createConflicts.length > 0 && (
            <div className="cal-conflict-warning" role="alert">
              <p className="cal-conflict-title">
                Scheduling conflict detected with {createConflicts.length}{" "}
                existing event(s):
              </p>
              <ul className="cal-conflict-list">
                {createConflicts.map((c) => (
                  <li key={c.id}>
                    #{c.id} <strong>{c.title}</strong> ({formatEventTimeRange(c)})
                  </li>
                ))}
              </ul>
              <div className="saved-task-actions">
                <button
                  type="button"
                  className="cal-cancel-event-button"
                  onClick={() => submitCreateEvent(true)}
                  disabled={isSubmittingCreate}
                >
                  {isSubmittingCreate
                    ? "Saving..."
                    : "Schedule Anyway (Override)"}
                </button>
                <button
                  type="button"
                  className="delete-confirm-cancel"
                  onClick={() => setCreateConflicts([])}
                  disabled={isSubmittingCreate}
                >
                  Keep Editing
                </button>
              </div>
            </div>
          )}

          <div className="saved-task-actions">
            <button
              type="submit"
              className="save-button"
              disabled={isSubmittingCreate}
            >
              {isSubmittingCreate ? "Saving..." : "Save Event"}
            </button>
            <button
              type="button"
              className="delete-confirm-cancel"
              onClick={() => {
                setIsCreating(false);
                setCreateError(null);
                setCreateConflicts([]);
                setPrefillInfo(null);
              }}
              disabled={isSubmittingCreate}
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      {error && (
        <div className="error-banner" role="alert">
          <strong>Calendar error:</strong> {error}
        </div>
      )}

      <div className="cal-toolbar">
        <h3 className="cal-month-heading">{monthLabel}</h3>
        <div className="cal-nav-buttons">
          <button
            type="button"
            className="view-button"
            onClick={goToPreviousMonth}
            aria-label="Previous month"
          >
            Previous
          </button>
          <button type="button" className="view-button" onClick={goToToday}>
            Today
          </button>
          <button
            type="button"
            className="view-button"
            onClick={goToNextMonth}
            aria-label="Next month"
          >
            Next
          </button>
        </div>
      </div>

      <div className="cal-grid" role="grid" aria-label={monthLabel}>
        {WEEKDAYS.map((weekday) => (
          <div key={weekday} className="cal-weekday" role="columnheader">
            {weekday}
          </div>
        ))}

        {calendarCells.map((cell, idx) => {
          if (!cell.day || !cell.dateKey) {
            return <div key={`empty-${idx}`} className="cal-day-empty" />;
          }
          const dayEvents = events.filter((ev) =>
            eventOccursOnDate(ev, cell.dateKey!)
          );
          const hasScheduled = dayEvents.some((e) => e.status === "scheduled");
          const hasCancelled = dayEvents.some((e) => e.status === "cancelled");
          const isToday = cell.dateKey === todayKey;
          const isSelected = cell.dateKey === selectedDateKey;

          return (
            <button
              key={cell.dateKey}
              type="button"
              className={`cal-day-cell ${isToday ? "cal-day-today" : ""} ${
                isSelected ? "cal-day-selected" : ""
              }`}
              onClick={() => setSelectedDateKey(cell.dateKey!)}
              aria-pressed={isSelected}
              aria-label={`${cell.dateKey}, ${dayEvents.length} events`}
            >
              <span className="cal-day-number">{cell.day}</span>
              {dayEvents.length > 0 && (
                <span className="cal-day-indicators">
                  {hasScheduled && (
                    <span className="cal-dot cal-dot-scheduled" />
                  )}
                  {hasCancelled && (
                    <span className="cal-dot cal-dot-cancelled" />
                  )}
                  <span className="cal-event-count">{dayEvents.length}</span>
                </span>
              )}
            </button>
          );
        })}
      </div>

      <div className="cal-day-events">
        <div className="saved-tasks-header">
          <h3 className="doc-receipts-title">
            Events for {selectedDateKey}
          </h3>
          <span className="saved-count">
            {selectedDayEvents.length} on selected day
          </span>
        </div>

        {loading && (
          <p className="saved-empty">Loading calendar events...</p>
        )}

        {!loading && selectedDayEvents.length === 0 && (
          <div className="empty-state-card">
            <p className="empty-state-title">
              No events scheduled for {selectedDateKey}
            </p>
            <p className="empty-state-desc">
              Click &ldquo;New Event&rdquo; above to schedule an event on your calendar.
            </p>
          </div>
        )}

        {!loading && selectedDayEvents.length > 0 && (
          <ul className="saved-tasks-list">
            {selectedDayEvents.map((ev) => {
              const pendingAction = pendingActionIds[ev.id];
              const isBusy = Boolean(pendingAction);
              const isViewing = viewingEvent?.id === ev.id;
              const isEditing = editingId === ev.id && editForm !== null;
              const isConfirmingCancel = confirmCancelId === ev.id;
              const isConfirmingDelete = confirmDeleteId === ev.id;

              return (
                <li
                  key={ev.id}
                  className={`doc-card ${
                    ev.status === "cancelled" ? "cal-event-cancelled" : ""
                  }`}
                >
                  <div className="saved-task-header-row">
                    <div className="saved-task-top">
                      <span className="doc-id">#{ev.id}</span>
                      <h4 className="step-title">{ev.title}</h4>
                    </div>
                    <span
                      className={`badge ${
                        ev.status === "scheduled"
                          ? "badge-status-completed"
                          : "badge-receipt-failed"
                      }`}
                    >
                      {ev.status}
                    </span>
                  </div>

                  {!isEditing ? (
                    <>
                      <p className="doc-timestamp">
                        {formatEventTimeRange(ev)}
                        {ev.location ? ` · Location: ${ev.location}` : ""}
                      </p>

                      {isViewing && viewingEvent && (
                        <div className="doc-full-content">
                          <p>
                            <strong>Description:</strong>{" "}
                            {viewingEvent.description ?? "None"}
                          </p>
                          <p>
                            <strong>Start:</strong>{" "}
                            {formatTimestamp(viewingEvent.start_datetime)}
                          </p>
                          <p>
                            <strong>End:</strong>{" "}
                            {formatTimestamp(viewingEvent.end_datetime)}
                          </p>
                          <p>
                            <strong>All-day:</strong>{" "}
                            {viewingEvent.all_day ? "Yes" : "No"}
                          </p>
                          <p>
                            <strong>Location:</strong>{" "}
                            {viewingEvent.location ?? "None"}
                          </p>
                          <p>
                            <strong>Updated:</strong>{" "}
                            {formatTimestamp(viewingEvent.updated_at)}
                          </p>
                        </div>
                      )}

                      <div className="saved-task-actions">
                        <button
                          type="button"
                          className="view-button"
                          onClick={() => handleViewEvent(ev.id)}
                          disabled={isBusy}
                        >
                          {pendingAction === "loading"
                            ? "Loading..."
                            : isViewing
                              ? "Hide Details"
                              : "View"}
                        </button>

                        <button
                          type="button"
                          className="edit-button"
                          onClick={() => startEditing(ev)}
                          disabled={isBusy}
                        >
                          Edit
                        </button>

                        {ev.status === "scheduled" &&
                          (!isConfirmingCancel ? (
                            <button
                              type="button"
                              className="cal-cancel-event-button"
                              onClick={() => {
                                setConfirmDeleteId(null);
                                setConfirmCancelId(ev.id);
                              }}
                              disabled={isBusy}
                            >
                              Cancel Event
                            </button>
                          ) : (
                            <div className="delete-confirm">
                              <span className="delete-confirm-text">
                                Cancel this event?
                              </span>
                              <button
                                type="button"
                                className="delete-confirm-yes"
                                onClick={() => handleCancelEvent(ev.id)}
                                disabled={isBusy}
                              >
                                {pendingAction === "cancelling"
                                  ? "Cancelling..."
                                  : "Yes, cancel"}
                              </button>
                              <button
                                type="button"
                                className="delete-confirm-cancel"
                                onClick={() => setConfirmCancelId(null)}
                                disabled={isBusy}
                              >
                                Keep
                              </button>
                            </div>
                          ))}

                        {!isConfirmingDelete ? (
                          <button
                            type="button"
                            className="delete-button"
                            onClick={() => {
                              setConfirmCancelId(null);
                              setConfirmDeleteId(ev.id);
                            }}
                            disabled={isBusy}
                          >
                            Delete
                          </button>
                        ) : (
                          <div className="delete-confirm">
                            <span className="delete-confirm-text">
                              Delete this event?
                            </span>
                            <button
                              type="button"
                              className="delete-confirm-yes"
                              onClick={() => handleDeleteEvent(ev.id)}
                              disabled={isBusy}
                            >
                              {pendingAction === "deleting"
                                ? "Deleting..."
                                : "Yes, delete"}
                            </button>
                            <button
                              type="button"
                              className="delete-confirm-cancel"
                              onClick={() => setConfirmDeleteId(null)}
                              disabled={isBusy}
                            >
                              Cancel
                            </button>
                          </div>
                        )}
                      </div>
                    </>
                  ) : (
                    <div className="edit-panel">
                      <div className="approval-grid">
                        <div className="approval-row">
                          <label
                            className="field"
                            htmlFor={`cal-edit-title-${ev.id}`}
                          >
                            <span className="field-label">Title *</span>
                            <input
                              id={`cal-edit-title-${ev.id}`}
                              name="title"
                              type="text"
                              className="field-input"
                              value={editForm.title}
                              onChange={(e) => {
                                setEditForm({
                                  ...editForm,
                                  title: e.target.value,
                                });
                                if (editError) setEditError(null);
                              }}
                              disabled={isBusy}
                            />
                          </label>

                          <label
                            className="field"
                            htmlFor={`cal-edit-location-${ev.id}`}
                          >
                            <span className="field-label">Location</span>
                            <input
                              id={`cal-edit-location-${ev.id}`}
                              name="location"
                              type="text"
                              className="field-input"
                              value={editForm.location}
                              onChange={(e) =>
                                setEditForm({
                                  ...editForm,
                                  location: e.target.value,
                                })
                              }
                              disabled={isBusy}
                            />
                          </label>
                        </div>

                        <label
                          className="cal-checkbox-label"
                          htmlFor={`cal-edit-allday-${ev.id}`}
                        >
                          <input
                            id={`cal-edit-allday-${ev.id}`}
                            name="all_day"
                            type="checkbox"
                            checked={editForm.allDay}
                            onChange={(e) => toggleEditAllDay(e.target.checked)}
                            disabled={isBusy}
                          />
                          <span>All-day event</span>
                        </label>

                        <div className="cal-datetime-row">
                          <label
                            className="field"
                            htmlFor={`cal-edit-start-${ev.id}`}
                          >
                            <span className="field-label">
                              {editForm.allDay
                                ? "Start date *"
                                : "Start date & time *"}
                            </span>
                            <input
                              id={`cal-edit-start-${ev.id}`}
                              name="start_datetime"
                              type={editForm.allDay ? "date" : "datetime-local"}
                              className="field-input"
                              value={editForm.start}
                              onChange={(e) => {
                                setEditForm({
                                  ...editForm,
                                  start: e.target.value,
                                });
                                if (editError) setEditError(null);
                              }}
                              disabled={isBusy}
                            />
                          </label>

                          <label
                            className="field"
                            htmlFor={`cal-edit-end-${ev.id}`}
                          >
                            <span className="field-label">
                              {editForm.allDay
                                ? "End date *"
                                : "End date & time *"}
                            </span>
                            <input
                              id={`cal-edit-end-${ev.id}`}
                              name="end_datetime"
                              type={editForm.allDay ? "date" : "datetime-local"}
                              className="field-input"
                              value={editForm.end}
                              onChange={(e) => {
                                setEditForm({
                                  ...editForm,
                                  end: e.target.value,
                                });
                                if (editError) setEditError(null);
                              }}
                              disabled={isBusy}
                            />
                          </label>
                        </div>

                        <label
                          className="field"
                          htmlFor={`cal-edit-desc-${ev.id}`}
                        >
                          <span className="field-label">Description</span>
                          <textarea
                            id={`cal-edit-desc-${ev.id}`}
                            name="description"
                            className="field-input field-textarea"
                            rows={2}
                            value={editForm.description}
                            onChange={(e) =>
                              setEditForm({
                                ...editForm,
                                description: e.target.value,
                              })
                            }
                            disabled={isBusy}
                          />
                        </label>
                      </div>

                      {editError && (
                        <div className="step-error" role="alert">
                          {editError}
                        </div>
                      )}

                      {editConflicts.length > 0 && (
                        <div className="cal-conflict-warning" role="alert">
                          <p className="cal-conflict-title">
                            Scheduling conflict detected with{" "}
                            {editConflicts.length} existing event(s):
                          </p>
                          <ul className="cal-conflict-list">
                            {editConflicts.map((c) => (
                              <li key={c.id}>
                                #{c.id} <strong>{c.title}</strong> (
                                {formatEventTimeRange(c)})
                              </li>
                            ))}
                          </ul>
                          <div className="saved-task-actions">
                            <button
                              type="button"
                              className="cal-cancel-event-button"
                              onClick={() => handleSaveEdit(ev, true)}
                              disabled={isBusy}
                            >
                              {pendingAction === "saving"
                                ? "Saving..."
                                : "Save Anyway (Override)"}
                            </button>
                            <button
                              type="button"
                              className="delete-confirm-cancel"
                              onClick={() => setEditConflicts([])}
                              disabled={isBusy}
                            >
                              Keep Editing
                            </button>
                          </div>
                        </div>
                      )}

                      <div className="saved-task-actions">
                        <button
                          type="button"
                          className="save-button"
                          onClick={() => {
                            setEditConflicts([]);
                            handleSaveEdit(ev, false);
                          }}
                          disabled={isBusy}
                        >
                          {pendingAction === "saving" ? "Saving..." : "Save"}
                        </button>
                        <button
                          type="button"
                          className="delete-confirm-cancel"
                          onClick={cancelEditing}
                          disabled={isBusy}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="cal-availability-panel">
        <div className="saved-tasks-header">
          <h3 className="doc-receipts-title">
            Available Slots ({selectedDateKey}, 08:00–20:00)
          </h3>
          <div className="cal-availability-controls">
            <label htmlFor="cal-avail-duration" className="sr-only">
              Minimum duration
            </label>
            <select
              id="cal-avail-duration"
              name="duration_minutes"
              className="field-input cal-duration-select"
              value={availabilityDuration}
              onChange={(e) => setAvailabilityDuration(Number(e.target.value))}
            >
              <option value={30}>30 min</option>
              <option value={60}>60 min</option>
              <option value={90}>90 min</option>
            </select>
            <button
              type="button"
              className="view-button"
              onClick={handleCheckAvailability}
              disabled={availabilityLoading}
            >
              {availabilityLoading ? "Checking..." : "Find Available Slots"}
            </button>
          </div>
        </div>

        {availabilityError && (
          <div className="step-error" role="alert">
            {availabilityError}
          </div>
        )}

        {availableSlots !== null && availableSlots.length === 0 && (
          <p className="saved-empty">
            No available {availabilityDuration}-minute slots between 08:00 and
            20:00 on {selectedDateKey}.
          </p>
        )}

        {availableSlots !== null && availableSlots.length > 0 && (
          <ul className="cal-slots-list">
            {availableSlots.map((slot) => (
              <li key={slot.start_datetime} className="cal-slot-item">
                <span>
                  {new Date(slot.start_datetime).toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                  })}{" "}
                  –{" "}
                  {new Date(slot.end_datetime).toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                  })}
                </span>
                <span className="badge badge-status-completed">
                  {slot.duration_minutes} min free
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="cal-availability-panel">
        <div className="saved-tasks-header">
          <h3 className="doc-receipts-title">AI Smart Scheduling</h3>
        </div>
        <form onSubmit={handleSmartScheduleSubmit} noValidate>
          <label className="field" htmlFor="cal-smart-request">
            <span className="field-label">
              Describe what you want to schedule
            </span>
            <input
              id="cal-smart-request"
              name="smart_request"
              type="text"
              className="field-input"
              placeholder='e.g. "Schedule a team meeting tomorrow afternoon for 1 hour"'
              value={smartRequest}
              onChange={(e) => {
                setSmartRequest(e.target.value);
                if (smartError) {
                  setSmartError(null);
                  setCanRetrySmart(false);
                }
              }}
              disabled={smartLoading}
            />
          </label>
          <div className="saved-task-actions">
            <button
              type="submit"
              className="ai-doc-button"
              disabled={smartLoading}
            >
              {smartLoading ? "Finding Slots..." : "Find Best Slots"}
            </button>
          </div>
        </form>

        {smartLoading && (
          <div className="loading-banner" role="status" aria-live="polite">
            <span className="spinner" aria-hidden="true" />
            <span>
              Interpreting request with Sarvam 105B and checking calendar...
            </span>
          </div>
        )}

        {smartError && (
          <div className="step-error" role="alert">
            <span>{smartError}</span>
            {canRetrySmart && (
              <div className="saved-task-actions">
                <button
                  type="button"
                  className="edit-button"
                  onClick={() =>
                    runSmartSchedule(lastSmartPayload ?? undefined)
                  }
                  disabled={smartLoading}
                >
                  {smartLoading ? "Retrying..." : "Retry"}
                </button>
              </div>
            )}
          </div>
        )}

        {smartResult && !smartLoading && (
          <div className="ai-draft-review">
            {smartResult.constraints_summary && (
              <p className="doc-timestamp">
                {smartResult.constraints_summary}
              </p>
            )}

            {smartResult.needs_clarification ? (
              <div className="cal-conflict-warning" role="status">
                <strong>Clarification needed:</strong>{" "}
                {smartResult.clarification_question}
              </div>
            ) : smartResult.suggested_slots.length === 0 ? (
              <p className="saved-empty">
                No free {smartResult.duration_minutes}-minute slots found in the
                requested window.
              </p>
            ) : (
              <ul className="cal-slots-list">
                {smartResult.suggested_slots.map((slot) => (
                  <li key={slot.start_datetime} className="cal-slot-item">
                    <span>
                      {new Date(slot.start_datetime).toLocaleString([], {
                        month: "short",
                        day: "numeric",
                        hour: "2-digit",
                        minute: "2-digit",
                      })}{" "}
                      –{" "}
                      {new Date(slot.end_datetime).toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}{" "}
                      ({slot.duration_minutes} min)
                    </span>
                    <button
                      type="button"
                      className="edit-button"
                      onClick={() => handleUseSuggestedSlot(slot)}
                    >
                      Use This Slot
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      {receipts.length > 0 && (
        <div className="doc-receipts-section">
          <div className="saved-tasks-header">
            <h3 className="doc-receipts-title">Calendar Execution Receipts</h3>
            <span className="saved-count">{receipts.length} recorded</span>
          </div>
          <ul className="saved-tasks-list">
            {receipts.map((receipt) => (
              <li
                key={receipt.execution_id}
                className={`doc-receipt-card ${
                  receipt.execution_status === "succeeded"
                    ? "doc-receipt-saved"
                    : "doc-receipt-failed"
                }`}
              >
                <div className="saved-task-header-row">
                  <span className="doc-receipt-id">
                    Exec: {receipt.execution_id}
                  </span>
                  <div className="step-badges">
                    <span className="badge badge-tool">{receipt.operation}</span>
                    <span
                      className={`badge ${
                        receipt.execution_status === "succeeded"
                          ? "badge-status-completed"
                          : "badge-receipt-failed"
                      }`}
                    >
                      {receipt.execution_status}
                    </span>
                  </div>
                </div>

                <dl className="receipt-details doc-receipt-meta">
                  <div>
                    <dt>Summary</dt>
                    <dd>{receipt.summary}</dd>
                  </div>
                  <div>
                    <dt>Event ID</dt>
                    <dd>
                      {receipt.event_id !== null ? `#${receipt.event_id}` : "None"}
                    </dd>
                  </div>
                  <div>
                    <dt>Timestamp</dt>
                    <dd>{formatTimestamp(receipt.executed_at)}</dd>
                  </div>
                </dl>

                {receipt.error_message && (
                  <div className="step-error" role="alert">
                    {receipt.error_message}
                  </div>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
