from dataclasses import dataclass
from typing import Any, Callable, Literal
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from backend.app.schemas import (
    CalendarEventCreate,
    DocumentCreate,
    DocumentType,
    EmailDraftCreate,
    EmailGenerateRequest,
    ReminderCreate,
    SmartScheduleRequest,
    TaskCreate,
    TaskPriority,
    normalize_remind_at_to_utc,
    parse_tz_aware_iso,
)
from backend.app.services import (
    calendar_service,
    document_receipt_service,
    document_service,
    email_receipt_service,
    email_service,
    reminder_service,
    research_service,
    sarvam_service,
    scheduling_service,
    task_service,
)
from backend.app.services.calendar_service import CalendarConflictError


class ToolNotRegisteredError(Exception):
    """Raised when a workflow references an unregistered or unsupported tool."""


class ToolExecutionError(Exception):
    """Safe, sanitized error raised when a registered tool fails."""


class WebResearchToolInput(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    max_results: int = Field(default=5, ge=1, le=10)

    @field_validator("query")
    @classmethod
    def query_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("query must not be empty.")
        return cleaned


class CreateTaskToolInput(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    description: str | None = None
    deadline: str | None = None
    priority: TaskPriority = "normal"

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned


class CreateDocumentToolInput(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    content: str | None = None
    instruction: str | None = Field(default=None, max_length=2000)
    document_type: DocumentType = "note"
    use_prior_research: bool = True

    @model_validator(mode="after")
    def require_content_or_instruction(self) -> "CreateDocumentToolInput":
        has_direct = bool(self.title and self.title.strip()) and bool(
            self.content and self.content.strip()
        )
        has_instruction = bool(self.instruction and self.instruction.strip())
        if not (has_direct or has_instruction):
            raise ValueError(
                "create_document requires either (title and content) or instruction."
            )
        return self


class DraftEmailToolInput(BaseModel):
    recipient: str = Field(..., min_length=1, max_length=255)
    cc: str | None = Field(default=None, max_length=500)
    subject: str | None = Field(default=None, max_length=300)
    body: str | None = None
    purpose: str | None = Field(default=None, max_length=1000)
    key_points: str | None = Field(default=None, max_length=1000)
    tone: str | None = Field(default=None, max_length=100)
    use_prior_research: bool = True

    @field_validator("recipient")
    @classmethod
    def recipient_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("recipient must not be empty.")
        return cleaned

    @model_validator(mode="after")
    def require_body_or_purpose(self) -> "DraftEmailToolInput":
        has_direct = bool(self.subject and self.subject.strip()) and bool(
            self.body and self.body.strip()
        )
        has_purpose = bool(self.purpose and self.purpose.strip())
        if not (has_direct or has_purpose):
            raise ValueError(
                "draft_email requires either (subject and body) or purpose."
            )
        return self


class ManageCalendarToolInput(BaseModel):
    action: Literal["find_slots", "create_event", "cancel_event"]
    request: str | None = Field(default=None, max_length=500)
    local_now: str | None = None
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    start_datetime: str | None = None
    end_datetime: str | None = None
    all_day: bool = False
    location: str | None = Field(default=None, max_length=255)
    allow_conflict: bool = False
    event_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_action_fields(self) -> "ManageCalendarToolInput":
        if self.action == "find_slots":
            if not (self.request and self.request.strip()):
                raise ValueError("find_slots requires request.")
            if not (self.local_now and self.local_now.strip()):
                raise ValueError("find_slots requires local_now.")
            parse_tz_aware_iso(self.local_now, "local_now")
        elif self.action == "create_event":
            if not (self.title and self.title.strip()):
                raise ValueError("create_event requires title.")
            if not self.start_datetime or not self.end_datetime:
                raise ValueError(
                    "create_event requires start_datetime and end_datetime."
                )
        elif self.action == "cancel_event":
            if self.event_id is None:
                raise ValueError("cancel_event requires event_id.")
        return self


@dataclass(frozen=True)
class RegisteredTool:
    name: str
    input_model: type[BaseModel]
    default_requires_approval: bool
    idempotent_on_retry: bool
    handler: Callable[[BaseModel, dict[str, Any]], dict[str, Any]]


def _build_research_context(context: dict[str, Any]) -> str:
    prior = context.get("prior_outputs") or []
    snippets: list[str] = []
    for item in prior:
        if item.get("tool_name") == "web_research":
            out = item.get("output_data") or {}
            summary = out.get("summary")
            conclusion = out.get("conclusion")
            if summary:
                snippets.append(f"Research Summary: {summary}")
            if conclusion:
                snippets.append(f"Research Conclusion: {conclusion}")
    return "\n".join(snippets)


def _handle_web_research(
    payload: WebResearchToolInput, context: dict[str, Any]
) -> dict[str, Any]:
    uid = _require_context_user_id(context)
    res = research_service.execute_research(
        payload.query, max_results=payload.max_results, user_id=uid
    )
    return {
        "research_id": res.record.id,
        "query": res.record.query,
        "status": res.record.status,
        "summary": res.record.summary,
        "conclusion": res.record.conclusion,
        "source_count": len(res.record.sources),
        "sources": [s.model_dump() for s in res.record.sources],
        "execution_id": res.receipt.execution_id,
    }


def _require_context_user_id(context: dict[str, Any]) -> int:
    uid = context.get("user_id") if isinstance(context, dict) else None
    if not isinstance(uid, int) or isinstance(uid, bool) or uid <= 0:
        raise ToolExecutionError(
            "Authenticated user_id is required in tool execution context."
        )
    return uid


def _handle_create_task(
    payload: CreateTaskToolInput, context: dict[str, Any]
) -> dict[str, Any]:
    task = task_service.create_task(
        TaskCreate(
            title=payload.title,
            description=payload.description,
            deadline=payload.deadline,
            priority=payload.priority,
        ),
        user_id=_require_context_user_id(context),
    )
    return {
        "task_id": task.id,
        "title": task.title,
        "status": task.status,
        "priority": task.priority,
        "deadline": task.deadline,
    }


def _handle_create_document(
    payload: CreateDocumentToolInput, context: dict[str, Any]
) -> dict[str, Any]:
    uid = _require_context_user_id(context)
    if payload.title and payload.content:
        doc = document_service.create_document(
            DocumentCreate(
                title=payload.title,
                content=payload.content,
                document_type=payload.document_type,
            ),
            user_id=uid,
        )
        return {
            "document_id": doc.id,
            "title": doc.title,
            "document_type": doc.document_type,
        }

    instruction = payload.instruction or ""
    if payload.use_prior_research:
        research_ctx = _build_research_context(context)
        if research_ctx:
            instruction = f"{instruction}\n\nUse these verified findings:\n{research_ctx}"

    draft = sarvam_service.generate_document_draft(instruction)
    receipt = document_receipt_service.create_receipt(
        instruction=payload.instruction or instruction[:500],
        generation_status="succeeded",
        generated_title=draft.title,
        document_type=draft.document_type,
        save_status="pending",
        user_id=uid,
    )
    doc = document_service.create_document(
        DocumentCreate(
            title=draft.title,
            content=draft.content,
            document_type=draft.document_type,
        ),
        user_id=uid,
    )
    document_receipt_service.update_receipt_save_result(
        receipt.execution_id,
        saved_document_id=doc.id,
        save_status="saved",
        generated_title=doc.title,
        document_type=doc.document_type,
        error_message=None,
        user_id=uid,
    )
    return {
        "document_id": doc.id,
        "title": doc.title,
        "document_type": doc.document_type,
        "execution_id": receipt.execution_id,
    }


def _handle_draft_email(
    payload: DraftEmailToolInput, context: dict[str, Any]
) -> dict[str, Any]:
    uid = _require_context_user_id(context)
    if payload.subject and payload.body:
        draft = email_service.create_email_draft(
            EmailDraftCreate(
                recipient=payload.recipient,
                cc=payload.cc,
                subject=payload.subject,
                body=payload.body,
            ),
            user_id=uid,
        )
        return {
            "email_id": draft.id,
            "recipient": draft.recipient,
            "subject": draft.subject,
            "status": draft.status,
        }

    key_points = payload.key_points or ""
    if payload.use_prior_research:
        research_ctx = _build_research_context(context)
        if research_ctx:
            key_points = f"{key_points}\n\n{research_ctx}".strip()

    gen = sarvam_service.generate_email_draft(
        EmailGenerateRequest(
            recipient=payload.recipient,
            purpose=payload.purpose or "Follow up",
            key_points=key_points or None,
            tone=payload.tone,
        )
    )
    receipt = email_receipt_service.create_receipt(
        purpose=payload.purpose or "Follow up",
        recipient_context=payload.recipient,
        generation_status="succeeded",
        generated_subject=gen.subject,
        save_status="pending",
        user_id=uid,
    )
    saved = email_service.create_email_draft_with_receipt(
        EmailDraftCreate(
            recipient=payload.recipient,
            cc=payload.cc,
            subject=gen.subject,
            body=gen.body,
            execution_id=receipt.execution_id,
        ),
        receipt.execution_id,
        user_id=uid,
    )
    return {
        "email_id": saved.id,
        "recipient": saved.recipient,
        "subject": saved.subject,
        "status": saved.status,
        "execution_id": receipt.execution_id,
    }


def _handle_manage_calendar(
    payload: ManageCalendarToolInput, context: dict[str, Any]
) -> dict[str, Any]:
    uid = _require_context_user_id(context)
    if payload.action == "find_slots":
        res = scheduling_service.suggest_schedule(
            SmartScheduleRequest(
                request=payload.request or "",
                local_now=payload.local_now or "",
            ),
            user_id=uid,
        )
        return {
            "action": "find_slots",
            "needs_clarification": res.needs_clarification,
            "clarification_question": res.clarification_question,
            "suggested_slots": [s.model_dump() for s in res.suggested_slots],
        }

    if payload.action == "create_event":
        event = calendar_service.create_event(
            CalendarEventCreate(
                title=payload.title or "",
                description=payload.description,
                start_datetime=payload.start_datetime or "",
                end_datetime=payload.end_datetime or "",
                all_day=payload.all_day,
                location=payload.location,
                allow_conflict=payload.allow_conflict,
            ),
            user_id=uid,
        )
        return {
            "action": "create_event",
            "event_id": event.id,
            "title": event.title,
            "start_datetime": event.start_datetime,
            "end_datetime": event.end_datetime,
            "status": event.status,
        }

    cancelled = calendar_service.cancel_event(payload.event_id or 0, user_id=uid)
    if cancelled is None:
        raise ToolExecutionError(f"Calendar event {payload.event_id} not found.")
    return {
        "action": "cancel_event",
        "event_id": cancelled.id,
        "status": cancelled.status,
    }


class CreateReminderToolInput(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    remind_at: str
    timezone: str = Field(default="UTC", min_length=1, max_length=100)

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @model_validator(mode="after")
    def validate_timestamp(self) -> "CreateReminderToolInput":
        normalize_remind_at_to_utc(self.remind_at, self.timezone)
        return self


def _handle_create_reminder(
    payload: CreateReminderToolInput, context: dict[str, Any]
) -> dict[str, Any]:
    reminder = reminder_service.create_reminder(
        ReminderCreate(
            title=payload.title,
            description=payload.description,
            remind_at=payload.remind_at,
            timezone=payload.timezone,
            source="workflow",
            idempotency_key=context.get("idempotency_key"),
        ),
        user_id=_require_context_user_id(context),
    )
    return {
        "reminder_id": reminder.id,
        "title": reminder.title,
        "remind_at_utc": reminder.remind_at_utc,
        "timezone": reminder.timezone,
        "status": reminder.status,
    }


TOOL_REGISTRY: dict[str, RegisteredTool] = {
    "web_research": RegisteredTool(
        name="web_research",
        input_model=WebResearchToolInput,
        default_requires_approval=False,
        idempotent_on_retry=True,
        handler=_handle_web_research,  # type: ignore[arg-type]
    ),
    "create_task": RegisteredTool(
        name="create_task",
        input_model=CreateTaskToolInput,
        default_requires_approval=True,
        idempotent_on_retry=False,
        handler=_handle_create_task,  # type: ignore[arg-type]
    ),
    "create_document": RegisteredTool(
        name="create_document",
        input_model=CreateDocumentToolInput,
        default_requires_approval=True,
        idempotent_on_retry=False,
        handler=_handle_create_document,  # type: ignore[arg-type]
    ),
    "draft_email": RegisteredTool(
        name="draft_email",
        input_model=DraftEmailToolInput,
        default_requires_approval=True,
        idempotent_on_retry=False,
        handler=_handle_draft_email,  # type: ignore[arg-type]
    ),
    "manage_calendar": RegisteredTool(
        name="manage_calendar",
        input_model=ManageCalendarToolInput,
        default_requires_approval=True,
        idempotent_on_retry=False,
        handler=_handle_manage_calendar,  # type: ignore[arg-type]
    ),
    "create_reminder": RegisteredTool(
        name="create_reminder",
        input_model=CreateReminderToolInput,
        default_requires_approval=True,
        idempotent_on_retry=True,
        handler=_handle_create_reminder,  # type: ignore[arg-type]
    ),
}


def validate_tool_input(tool_name: str, raw_input: dict[str, Any]) -> BaseModel:
    """Validate raw step input against the registered tool's Pydantic schema."""
    tool = TOOL_REGISTRY.get(tool_name)
    if tool is None:
        raise ToolNotRegisteredError(f"Tool '{tool_name}' is not registered.")
    return tool.input_model.model_validate(raw_input)


def execute_registered_tool(
    tool_name: str, raw_input: dict[str, Any], context: dict[str, Any]
) -> dict[str, Any]:
    """Validate inputs, require authenticated user_id context, and execute a registered tool."""
    _require_context_user_id(context)
    tool = TOOL_REGISTRY.get(tool_name)
    if tool is None:
        raise ToolNotRegisteredError(f"Tool '{tool_name}' is not registered.")

    try:
        validated = tool.input_model.model_validate(raw_input)
    except ValidationError as exc:
        raise ToolExecutionError("Step inputs failed validation.") from exc

    try:
        return tool.handler(validated, context)
    except ToolExecutionError:
        raise
    except CalendarConflictError as exc:
        raise ToolExecutionError(
            "Calendar conflict detected for the requested time."
        ) from exc
    except (
        sarvam_service.SarvamConfigurationError,
        research_service.SearchConfigurationError,
    ) as exc:
        raise ToolExecutionError(str(exc)) from exc
    except (
        sarvam_service.SarvamUpstreamError,
        research_service.SearchProviderError,
        ValueError,
    ) as exc:
        raise ToolExecutionError(str(exc)) from exc
    except Exception as exc:
        raise ToolExecutionError(
            f"Tool '{tool_name}' failed to execute."
        ) from exc
