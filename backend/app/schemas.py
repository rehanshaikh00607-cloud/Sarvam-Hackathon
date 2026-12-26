from datetime import date, datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator, model_validator

ToolName = Literal[
    "tasks",
    "documents",
    "email",
    "research",
    "calendar",
    "none",
]

TaskPriority = Literal["low", "normal", "high"]
TaskStatus = Literal["pending", "completed"]


def _normalize_iso_deadline(value: str | date | datetime | None) -> str | None:
    """Validate and normalize a deadline into an ISO 8601 string."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("deadline must not be blank; omit or pass null instead.")
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(
            "deadline must be a valid ISO 8601 date or datetime string."
        ) from exc
    return parsed.isoformat()


class PlanRequest(BaseModel):
    """Input payload for generating an execution plan."""

    request: str = Field(..., min_length=1, description="Natural-language user request.")

    @field_validator("request")
    @classmethod
    def request_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("request must not be empty.")
        return cleaned


class PlanStep(BaseModel):
    """Single planned step returned by the DOIT AI planning agent."""

    title: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    tool: ToolName
    requires_approval: bool


class PlanResponse(BaseModel):
    """Structured plan returned by POST /api/agent/plan."""

    summary: str = Field(..., min_length=1)
    steps: list[PlanStep] = Field(..., min_length=1)


class TaskCreate(BaseModel):
    """Payload for creating a new task."""

    title: str = Field(..., min_length=1)
    description: str | None = None
    deadline: str | None = None
    priority: TaskPriority = "normal"
    status: TaskStatus = "pending"

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("deadline")
    @classmethod
    def validate_deadline(cls, value: str | None) -> str | None:
        return _normalize_iso_deadline(value)


class TaskUpdate(BaseModel):
    """Payload for partially updating an existing task."""

    title: str | None = None
    description: str | None = None
    deadline: str | None = None
    priority: TaskPriority | None = None
    status: TaskStatus | None = None

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("deadline")
    @classmethod
    def validate_deadline(cls, value: str | None) -> str | None:
        return _normalize_iso_deadline(value)


class TaskResponse(BaseModel):
    """Serialized task record returned by the API."""

    id: int
    title: str
    description: str | None
    deadline: str | None
    priority: TaskPriority
    status: TaskStatus
    created_at: str
    updated_at: str


class ExecuteTaskRequest(BaseModel):
    """Explicit user-approved request to create a task."""

    tool: Literal["tasks"] = "tasks"
    approved: Literal[True]
    title: str = Field(..., min_length=1)
    description: str | None = None
    deadline: str | None = None
    priority: TaskPriority = "normal"

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("deadline")
    @classmethod
    def validate_deadline(cls, value: str | None) -> str | None:
        return _normalize_iso_deadline(value)


class ExecuteTaskResponse(BaseModel):
    """Execution receipt backed by the actual persisted SQLite task."""

    status: Literal["executed"]
    tool: Literal["tasks"]
    task: TaskResponse


DocumentType = Literal["note", "document"]


class DocumentCreate(BaseModel):
    """Payload for creating a new note or document."""

    title: str = Field(..., min_length=1)
    content: str | None = None
    document_type: DocumentType = "note"

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned


class DocumentUpdate(BaseModel):
    """Payload for partially updating an existing note or document."""

    title: str | None = None
    content: str | None = None
    document_type: DocumentType | None = None

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned


class DocumentResponse(BaseModel):
    """Serialized note or document record returned by the API."""

    id: int
    title: str
    content: str | None
    document_type: DocumentType
    created_at: str
    updated_at: str


class DocumentGenerateRequest(BaseModel):
    """Natural-language instruction for generating a note or document draft."""

    instruction: str = Field(..., min_length=1)

    @field_validator("instruction")
    @classmethod
    def instruction_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("instruction must not be empty.")
        return cleaned


class DocumentGenerateResponse(BaseModel):
    """Validated AI-generated note or document draft (not yet persisted)."""

    title: str = Field(..., min_length=1)
    content: str = Field(..., min_length=1)
    document_type: DocumentType

    @field_validator("title", "content")
    @classmethod
    def fields_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("generated field must not be empty.")
        return cleaned


GenerationStatus = Literal["succeeded", "failed"]
SaveStatus = Literal["pending", "saved", "failed", "not_attempted"]


class DocumentReceiptResponse(BaseModel):
    """Evidence-backed execution receipt for AI document generation and saving."""

    execution_id: str
    instruction: str
    generation_status: GenerationStatus
    generated_title: str | None
    document_type: DocumentType | None
    saved_document_id: int | None
    save_status: SaveStatus
    error_message: str | None
    executed_at: str


class DocumentGenerateWithReceiptResponse(DocumentGenerateResponse):
    """AI-generated draft paired with its initial pending execution receipt."""

    receipt: DocumentReceiptResponse


class DocumentExecuteRequest(BaseModel):
    """Explicit user-approved request to persist an AI-generated document."""

    execution_id: str = Field(..., min_length=1)
    approved: Literal[True]
    title: str = Field(..., min_length=1)
    content: str | None = None
    document_type: DocumentType

    @field_validator("execution_id", "title")
    @classmethod
    def required_fields_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field must not be empty.")
        return cleaned


class DocumentExecuteResponse(BaseModel):
    """Confirmed document creation paired with its updated execution receipt."""

    document: DocumentResponse
    receipt: DocumentReceiptResponse


EmailStatus = Literal["draft"]


class EmailGenerateRequest(BaseModel):
    """Inputs for generating a reviewable email draft with Sarvam 105B."""

    recipient: str | None = Field(default=None, max_length=320)
    purpose: str = Field(..., min_length=1, max_length=500)
    key_points: str | None = Field(default=None, max_length=2000)
    tone: str | None = Field(default=None, max_length=100)

    @field_validator("purpose")
    @classmethod
    def purpose_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("purpose must not be empty.")
        return cleaned


class EmailGenerateResponse(BaseModel):
    """Validated AI-generated email draft (not saved automatically)."""

    subject: str = Field(..., min_length=1)
    body: str = Field(..., min_length=1)

    @field_validator("subject", "body")
    @classmethod
    def generated_fields_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("generated field must not be empty.")
        return cleaned


class EmailDraftCreate(BaseModel):
    """Payload for saving a new email draft."""

    recipient: str = Field(..., min_length=1, max_length=320)
    cc: str | None = Field(default=None, max_length=500)
    subject: str = Field(..., min_length=1, max_length=255)
    body: str = Field(..., min_length=1, max_length=20000)
    execution_id: str | None = Field(default=None, max_length=64)

    @field_validator("recipient", "subject", "body")
    @classmethod
    def required_fields_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field must not be empty.")
        return cleaned

    @field_validator("cc", "execution_id")
    @classmethod
    def clean_optional_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class EmailDraftUpdate(BaseModel):
    """Payload for partially updating an existing email draft."""

    recipient: str | None = Field(default=None, max_length=320)
    cc: str | None = Field(default=None, max_length=500)
    subject: str | None = Field(default=None, max_length=255)
    body: str | None = Field(default=None, max_length=20000)

    @field_validator("recipient", "subject", "body")
    @classmethod
    def optional_required_fields_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field must not be empty.")
        return cleaned

    @field_validator("cc")
    @classmethod
    def clean_cc(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class EmailDraftResponse(BaseModel):
    """Serialized email draft record returned by the API."""

    id: int
    recipient: str
    cc: str | None
    subject: str
    body: str
    status: EmailStatus
    created_at: str
    updated_at: str


class EmailReceiptResponse(BaseModel):
    """Evidence-backed execution receipt for AI email draft generation and saving."""

    execution_id: str
    purpose: str
    recipient_context: str | None
    generation_status: GenerationStatus
    generated_subject: str | None
    save_status: SaveStatus
    saved_email_id: int | None
    error_message: str | None
    executed_at: str


class EmailGenerateWithReceiptResponse(EmailGenerateResponse):
    """AI-generated email draft paired with its execution ID and pending receipt."""

    execution_id: str
    receipt: EmailReceiptResponse


class EmailDraftWithReceiptResponse(EmailDraftResponse):
    """Saved email draft with optional execution receipt (present for AI-generated drafts)."""

    receipt: EmailReceiptResponse | None = None


ResearchStatus = Literal["completed", "no_results", "failed"]
ResearchSearchStatus = Literal["succeeded", "empty", "failed"]
ResearchSynthesisStatus = Literal["succeeded", "skipped", "failed"]


class ResearchRequest(BaseModel):
    """Input payload for executing a web research query."""

    query: str = Field(..., min_length=1, max_length=500)
    max_results: int = Field(default=5, ge=1, le=10)

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("query must not be empty.")
        return cleaned


class ResearchSource(BaseModel):
    """Normalized source metadata returned by a web search provider."""

    title: str | None = None
    url: str
    snippet: str
    domain: str
    published_date: str | None = None


class ResearchFinding(BaseModel):
    """Key finding synthesized from retrieved sources."""

    statement: str = Field(..., min_length=1)
    source_urls: list[str] = Field(default_factory=list)
    is_conflicting: bool = False


class ResearchSynthesis(BaseModel):
    """Structured research synthesis returned by Sarvam 105B."""

    summary: str = Field(..., min_length=1)
    findings: list[ResearchFinding] = Field(default_factory=list)
    conflicts: str | None = None
    conclusion: str = Field(..., min_length=1)


class ResearchRecordResponse(BaseModel):
    """Persisted web research record."""

    id: int
    query: str
    summary: str | None
    findings: list[ResearchFinding]
    sources: list[ResearchSource]
    conflicts: str | None
    conclusion: str | None
    status: ResearchStatus
    error_message: str | None
    created_at: str


class ResearchReceiptResponse(BaseModel):
    """Evidence-backed execution receipt for a web research request."""

    execution_id: str
    query: str
    search_status: ResearchSearchStatus
    source_count: int
    synthesis_status: ResearchSynthesisStatus
    research_record_id: int | None
    error_message: str | None
    executed_at: str


class ResearchExecuteResponse(BaseModel):
    """Combined saved research record and execution receipt."""

    record: ResearchRecordResponse
    receipt: ResearchReceiptResponse


CalendarEventStatus = Literal["scheduled", "cancelled"]
CalendarOperation = Literal["create", "update", "cancel", "delete"]
CalendarReceiptStatus = Literal["succeeded", "failed"]


def parse_tz_aware_iso(value: str, field_name: str) -> datetime:
    """Parse an ISO 8601 datetime string and require an explicit timezone."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty.")
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(
            f"{field_name} must be a valid ISO 8601 datetime string."
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(
            f"{field_name} must include a timezone offset (e.g. 'Z' or '+05:30')."
        )
    return parsed.astimezone(timezone.utc)


def validate_event_time_range(
    start_dt: datetime, end_dt: datetime, all_day: bool
) -> None:
    """Ensure end_datetime is valid relative to start_datetime."""
    if all_day:
        if end_dt < start_dt:
            raise ValueError(
                "end_datetime must be on or after start_datetime for all-day events."
            )
    elif end_dt <= start_dt:
        raise ValueError(
            "end_datetime must be later than start_datetime for timed events."
        )


class CalendarEventCreate(BaseModel):
    """Payload for creating a local SQLite calendar event."""

    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    start_datetime: str
    end_datetime: str
    all_day: bool = False
    location: str | None = Field(default=None, max_length=255)
    allow_conflict: bool = False

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @field_validator("description", "location")
    @classmethod
    def clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("start_datetime")
    @classmethod
    def validate_start(cls, value: str) -> str:
        return parse_tz_aware_iso(value, "start_datetime").isoformat()

    @field_validator("end_datetime")
    @classmethod
    def validate_end(cls, value: str) -> str:
        return parse_tz_aware_iso(value, "end_datetime").isoformat()

    @model_validator(mode="after")
    def validate_range(self) -> "CalendarEventCreate":
        start_dt = datetime.fromisoformat(self.start_datetime)
        end_dt = datetime.fromisoformat(self.end_datetime)
        validate_event_time_range(start_dt, end_dt, self.all_day)
        return self


class CalendarEventUpdate(BaseModel):
    """Payload for partially updating an existing calendar event."""

    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    start_datetime: str | None = None
    end_datetime: str | None = None
    all_day: bool | None = None
    location: str | None = Field(default=None, max_length=255)
    allow_conflict: bool = False

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @field_validator("description", "location")
    @classmethod
    def clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("start_datetime")
    @classmethod
    def validate_start(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return parse_tz_aware_iso(value, "start_datetime").isoformat()

    @field_validator("end_datetime")
    @classmethod
    def validate_end(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return parse_tz_aware_iso(value, "end_datetime").isoformat()


class CalendarEventResponse(BaseModel):
    """Serialized calendar event returned by the API."""

    id: int
    title: str
    description: str | None
    start_datetime: str
    end_datetime: str
    all_day: bool
    location: str | None
    status: CalendarEventStatus
    created_at: str
    updated_at: str


class CalendarReceiptResponse(BaseModel):
    """Evidence-backed execution receipt for calendar operations."""

    execution_id: str
    operation: CalendarOperation
    summary: str
    execution_status: CalendarReceiptStatus
    event_id: int | None
    error_message: str | None
    executed_at: str


class CalendarConflictCheckRequest(BaseModel):
    """Input payload for checking scheduling conflicts."""

    start_datetime: str
    end_datetime: str
    all_day: bool = False
    exclude_event_id: int | None = Field(default=None, gt=0)

    @field_validator("start_datetime")
    @classmethod
    def validate_start(cls, value: str) -> str:
        return parse_tz_aware_iso(value, "start_datetime").isoformat()

    @field_validator("end_datetime")
    @classmethod
    def validate_end(cls, value: str) -> str:
        return parse_tz_aware_iso(value, "end_datetime").isoformat()

    @model_validator(mode="after")
    def validate_range(self) -> "CalendarConflictCheckRequest":
        validate_event_time_range(
            datetime.fromisoformat(self.start_datetime),
            datetime.fromisoformat(self.end_datetime),
            self.all_day,
        )
        return self


class CalendarConflictCheckResponse(BaseModel):
    """Result of checking a proposed time range against scheduled events."""

    has_conflict: bool
    conflicts: list[CalendarEventResponse]


class CalendarAvailabilityRequest(BaseModel):
    """Input payload for finding available time slots in a range."""

    start_datetime: str
    end_datetime: str
    duration_minutes: int = Field(default=30, ge=5, le=1440)

    @field_validator("start_datetime")
    @classmethod
    def validate_start(cls, value: str) -> str:
        return parse_tz_aware_iso(value, "start_datetime").isoformat()

    @field_validator("end_datetime")
    @classmethod
    def validate_end(cls, value: str) -> str:
        return parse_tz_aware_iso(value, "end_datetime").isoformat()

    @model_validator(mode="after")
    def validate_range(self) -> "CalendarAvailabilityRequest":
        start_dt = datetime.fromisoformat(self.start_datetime)
        end_dt = datetime.fromisoformat(self.end_datetime)
        if end_dt <= start_dt:
            raise ValueError("end_datetime must be later than start_datetime.")
        return self


class AvailableTimeSlot(BaseModel):
    """A contiguous available interval."""

    start_datetime: str
    end_datetime: str
    duration_minutes: int


class CalendarAvailabilityResponse(BaseModel):
    """Available time slots within the requested window."""

    range_start: str
    range_end: str
    duration_minutes: int
    available_slots: list[AvailableTimeSlot]


class SmartScheduleRequest(BaseModel):
    """Natural-language scheduling request with user's explicit local time."""

    request: str = Field(..., min_length=1, max_length=500)
    local_now: str

    @field_validator("request")
    @classmethod
    def request_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("request must not be empty.")
        return cleaned

    @field_validator("local_now")
    @classmethod
    def validate_local_now(cls, value: str) -> str:
        # Preserve original offset while verifying timezone awareness.
        parse_tz_aware_iso(value, "local_now")
        return value.strip()


class SmartScheduleInterpretation(BaseModel):
    """Validated scheduling constraints extracted by Sarvam 105B."""

    needs_clarification: bool = False
    clarification_question: str | None = None
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    location: str | None = Field(default=None, max_length=255)
    time_period: (
        Literal[
            "early_morning",
            "morning",
            "afternoon",
            "evening",
            "night",
            "flexible",
            "specific",
        ]
        | None
    ) = None
    range_start: str | None = None
    range_end: str | None = None
    duration_minutes: int = Field(default=60, ge=5, le=1440)
    constraints_summary: str | None = None


class SuggestedSlot(BaseModel):
    """Concrete suggested event slot backed by deterministic availability."""

    start_datetime: str
    end_datetime: str
    duration_minutes: int
    window_end_datetime: str


class SmartScheduleResponse(BaseModel):
    """Smart scheduling result returned to the frontend (never auto-creates events)."""

    needs_clarification: bool
    clarification_question: str | None = None
    title: str | None = None
    description: str | None = None
    location: str | None = None
    duration_minutes: int
    range_start: str | None = None
    range_end: str | None = None
    constraints_summary: str | None = None
    suggested_slots: list[SuggestedSlot] = Field(default_factory=list)


WorkflowToolName = Literal[
    "web_research",
    "create_task",
    "create_document",
    "draft_email",
    "manage_calendar",
    "create_reminder",
]

WorkflowStatus = Literal[
    "pending",
    "running",
    "awaiting_approval",
    "completed",
    "partially_completed",
    "failed",
    "cancelled",
]

WorkflowStepStatus = Literal[
    "pending",
    "running",
    "awaiting_approval",
    "completed",
    "failed",
    "skipped",
]

MAX_WORKFLOW_STEPS = 10

APPROVAL_REQUIRED_WORKFLOW_TOOLS: frozenset[str] = frozenset(
    {
        "create_task",
        "create_document",
        "draft_email",
        "manage_calendar",
        "create_reminder",
    }
)


class WorkflowPlanStep(BaseModel):
    """Validated step emitted by the AI workflow planner."""

    step_number: int = Field(..., ge=1, le=MAX_WORKFLOW_STEPS)
    tool_name: WorkflowToolName
    description: str = Field(..., min_length=1, max_length=1000)
    inputs: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[int] = Field(default_factory=list)
    requires_approval: bool = True

    @field_validator("description")
    @classmethod
    def description_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("description must not be empty.")
        return cleaned

    @model_validator(mode="after")
    def enforce_tool_approval_policy(self) -> "WorkflowPlanStep":
        # Never allow the model to bypass explicit approval for consequential tools.
        if self.tool_name in APPROVAL_REQUIRED_WORKFLOW_TOOLS:
            if (
                self.tool_name == "manage_calendar"
                and self.inputs.get("action") == "find_slots"
            ):
                return self
            self.requires_approval = True
        return self


class WorkflowPlanResponse(BaseModel):
    """Structured workflow plan validated before persistence or execution."""

    needs_clarification: bool = False
    clarification_question: str | None = None
    detected_language: str | None = None
    goal: str = Field(..., min_length=1, max_length=500)
    steps: list[WorkflowPlanStep] = Field(default_factory=list, max_length=MAX_WORKFLOW_STEPS)

    @field_validator("goal")
    @classmethod
    def goal_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("goal must not be empty.")
        return cleaned

    @model_validator(mode="after")
    def validate_step_sequence_and_deps(self) -> "WorkflowPlanResponse":
        if self.needs_clarification:
            if not (self.clarification_question and self.clarification_question.strip()):
                self.clarification_question = (
                    "Please provide the missing details so I can plan this workflow."
                )
            return self

        if not self.steps:
            raise ValueError("steps must contain at least one step when not clarifying.")

        for expected_num, step in enumerate(self.steps, start=1):
            if step.step_number != expected_num:
                raise ValueError(
                    f"step_number must be sequential (expected {expected_num}, got {step.step_number})."
                )
            for dep in step.depends_on:
                if dep < 1 or dep >= step.step_number:
                    raise ValueError(
                        f"Step {step.step_number} has invalid dependency {dep}."
                    )
        return self


class ConversationTurn(BaseModel):
    """Single conversational turn for context-aware workflow follow-ups."""

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=1000)


class WorkflowPlanRequest(BaseModel):
    """Stateless request to plan a workflow without persisting or executing."""

    instruction: str = Field(..., min_length=1, max_length=2000)
    local_now: str | None = None
    preferred_language: str | None = Field(default=None, max_length=32)
    conversation_history: list[ConversationTurn] | None = Field(
        default=None, max_length=10
    )

    @field_validator("instruction")
    @classmethod
    def instruction_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("instruction must not be empty.")
        return cleaned

    @field_validator("local_now")
    @classmethod
    def validate_local_now(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        parse_tz_aware_iso(cleaned, "local_now")
        return cleaned


class WorkflowCreateRequest(BaseModel):
    """User request to plan and optionally start a unified AI workflow."""

    instruction: str = Field(..., min_length=1, max_length=2000)
    local_now: str | None = None
    preferred_language: str | None = Field(default=None, max_length=32)
    auto_run: bool = True
    conversation_history: list[ConversationTurn] | None = Field(
        default=None, max_length=10
    )

    @field_validator("instruction")
    @classmethod
    def instruction_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("instruction must not be empty.")
        return cleaned

    @field_validator("local_now")
    @classmethod
    def validate_local_now(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        parse_tz_aware_iso(cleaned, "local_now")
        return cleaned


class WorkflowStepApproveRequest(BaseModel):
    """Explicit user approval (or rejection) for a paused workflow step."""

    approved: bool
    inputs: dict[str, Any] | None = None


class WorkflowStepResponse(BaseModel):
    """Persisted workflow step returned to API callers."""

    id: int
    workflow_id: int
    step_number: int
    tool_name: WorkflowToolName
    description: str
    input_data: dict[str, Any]
    depends_on: list[int]
    output_data: dict[str, Any] | None = None
    status: WorkflowStepStatus
    requires_approval: bool
    approved_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    error_message: str | None = None
    retry_count: int
    idempotency_key: str


class WorkflowResponse(BaseModel):
    """Persisted workflow with ordered steps and execution report."""

    id: int
    user_instruction: str
    goal: str
    status: WorkflowStatus
    clarification_question: str | None = None
    created_at: str
    updated_at: str
    completed_at: str | None = None
    final_report: str | None = None
    steps: list[WorkflowStepResponse] = Field(default_factory=list)


ReminderStatus = Literal["pending", "completed", "dismissed"]
ReminderSource = Literal["manual", "ai_interpret", "workflow"]
ReminderFilter = Literal["all", "upcoming", "overdue", "due", "completed", "dismissed"]


_TIMEZONE_ALIASES: dict[str, str] = {
    "asia/calcutta": "Asia/Kolkata",
    "asia/katmandu": "Asia/Kathmandu",
    "asia/saigon": "Asia/Ho_Chi_Minh",
    "asia/rangoon": "Asia/Yangon",
    "europe/kiev": "Europe/Kyiv",
    "us/eastern": "America/New_York",
    "us/central": "America/Chicago",
    "us/mountain": "America/Denver",
    "us/pacific": "America/Los_Angeles",
}


def normalize_timezone_name(timezone_name: str) -> str:
    """Normalize legacy IANA timezone aliases and validate via ZoneInfo."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    tz_clean = timezone_name.strip()
    if not tz_clean:
        raise ValueError("timezone must not be empty.")
    canonical = _TIMEZONE_ALIASES.get(tz_clean.lower(), tz_clean)
    try:
        ZoneInfo(canonical)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown timezone '{tz_clean}'.") from exc
    return canonical


def normalize_remind_at_to_utc(value: str, timezone_name: str | None = None) -> str:
    """Validate a reminder timestamp (supporting IANA DST zones or explicit offsets) and return UTC ISO."""
    from zoneinfo import ZoneInfo

    cleaned = value.strip()
    if not cleaned:
        raise ValueError("remind_at must not be empty.")
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError("remind_at must be a valid ISO 8601 datetime.") from exc

    if timezone_name and timezone_name.strip():
        tz_clean = timezone_name.strip()
        try:
            canonical_tz = normalize_timezone_name(tz_clean)
        except ValueError as exc:
            if parsed.tzinfo is None:
                raise ValueError(
                    f"Unknown timezone '{tz_clean}' and remind_at has no UTC offset."
                ) from exc
            raise
        iana_tz = ZoneInfo(canonical_tz)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=iana_tz)
        else:
            parsed = parsed.astimezone(iana_tz)
    elif parsed.tzinfo is None:
        raise ValueError("remind_at must include a timezone offset or IANA timezone.")

    return parsed.astimezone(timezone.utc).isoformat()


class ReminderInterpretRequest(BaseModel):
    """Natural-language reminder request in English, Hindi/Hinglish, or Marathi."""

    request: str = Field(..., min_length=1, max_length=500)
    local_now: str
    timezone_name: str | None = Field(default=None, max_length=100)
    preferred_language: str | None = Field(default=None, max_length=32)

    @field_validator("request")
    @classmethod
    def request_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("request must not be empty.")
        return cleaned

    @field_validator("local_now")
    @classmethod
    def validate_local_now(cls, value: str) -> str:
        parse_tz_aware_iso(value, "local_now")
        return value.strip()

    @field_validator("timezone_name")
    @classmethod
    def normalize_tz_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        return normalize_timezone_name(cleaned)


class ReminderInterpretModelOutput(BaseModel):
    """Validated JSON structure returned by Sarvam 105B for reminder NLU."""

    needs_clarification: bool = False
    clarification_question: str | None = None
    is_recurring: bool = False
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    remind_at_local: str | None = None
    timezone: str | None = Field(default=None, max_length=100)


class ReminderInterpretResponse(BaseModel):
    """Backend-validated reminder interpretation returned to the frontend."""

    needs_clarification: bool
    clarification_question: str | None = None
    is_recurring: bool = False
    title: str | None = None
    description: str | None = None
    remind_at_local: str | None = None
    remind_at_utc: str | None = None
    timezone: str | None = None


class ReminderCreate(BaseModel):
    """Payload to persist a one-time reminder."""

    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    remind_at: str
    timezone: str = Field(default="UTC", min_length=1, max_length=100)
    source: ReminderSource = "manual"
    idempotency_key: str | None = Field(default=None, max_length=200)

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("timezone")
    @classmethod
    def validate_and_normalize_timezone(cls, value: str) -> str:
        return normalize_timezone_name(value)

    @model_validator(mode="after")
    def normalize_utc(self) -> "ReminderCreate":
        self.remind_at = normalize_remind_at_to_utc(self.remind_at, self.timezone)
        return self


class ReminderUpdate(BaseModel):
    """Payload to update an existing reminder."""

    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    remind_at: str | None = None
    timezone: str | None = Field(default=None, max_length=100)

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned

    @field_validator("timezone")
    @classmethod
    def validate_and_normalize_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_timezone_name(value)


class ReminderResponse(BaseModel):
    """Persisted reminder record."""

    id: int
    title: str
    description: str | None = None
    remind_at_utc: str
    timezone: str
    status: ReminderStatus
    created_at: str
    updated_at: str
    completed_at: str | None = None
    source: ReminderSource
    idempotency_key: str | None = None


LanguageAvailabilityStatus = Literal[
    "full_voice_and_text",
    "text_only_fallback",
    "unavailable",
]


class LanguageCapability(BaseModel):
    """Provider-verified capability entry for a language."""

    name: str
    native_name: str
    code: str
    transcription_supported: bool
    tts_supported: bool
    auto_detect_supported: bool
    codemix_supported: bool
    text_execution_supported: bool
    availability_status: LanguageAvailabilityStatus
    default_speaker: str | None = None
    fallback_message: str | None = None


MAX_VOICE_AUDIO_BASE64_LENGTH = 14_000_000  # ~10 MB decoded


class VoiceTranscribeRequest(BaseModel):
    """Base64-encoded audio payload for Saaras v4 transcription."""

    audio_base64: str = Field(..., min_length=1, max_length=MAX_VOICE_AUDIO_BASE64_LENGTH)
    filename: str = Field(default="audio.webm", max_length=120)
    language_code: str = Field(default="unknown", max_length=20)
    mode: Literal["transcribe", "translate", "verbatim", "translit", "codemix"] = "codemix"


class VoiceTranscribeResponse(BaseModel):
    """Result of Saaras v4 speech-to-text transcription."""

    transcript: str
    detected_language_code: str | None = None
    mode: str
    model: str


class VoiceSynthesizeRequest(BaseModel):
    """Request to synthesize speech with Bulbul v4 Flash."""

    text: str = Field(..., min_length=1, max_length=2500)
    language_code: str = Field(..., min_length=2, max_length=20)
    speaker: str | None = Field(default=None, max_length=100)

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("text must not be empty.")
        return cleaned


class VoiceSynthesizeResponse(BaseModel):
    """Synthesized speech audio payload."""

    audio_base64: str
    content_type: str = "audio/wav"
    language_code: str
    speaker: str
    model: str


MemoryType = Literal[
    "preference",
    "fact",
    "project",
    "work_context",
    "recurring_instruction",
    "communication_preference",
]
MemorySource = Literal["user_explicit", "user_confirmed", "manual"]
MemoryStatus = Literal["active", "archived"]


class MemoryCreate(BaseModel):
    """Payload for saving a user-approved memory."""

    memory_type: MemoryType = "preference"
    content: str = Field(..., min_length=1, max_length=1000)
    normalized_key: str | None = Field(default=None, max_length=200)
    language: str = Field(default="en-IN", min_length=2, max_length=32)
    source: MemorySource = "user_explicit"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    expires_at: str | None = None

    @field_validator("content")
    @classmethod
    def content_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("content must not be empty.")
        return cleaned

    @field_validator("expires_at")
    @classmethod
    def validate_expires_at(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        parse_tz_aware_iso(cleaned, "expires_at")
        return datetime.fromisoformat(cleaned).astimezone(timezone.utc).isoformat()


class MemoryUpdate(BaseModel):
    """Payload for editing an existing memory."""

    memory_type: MemoryType | None = None
    content: str | None = Field(default=None, min_length=1, max_length=1000)
    language: str | None = Field(default=None, min_length=2, max_length=32)
    status: MemoryStatus | None = None
    expires_at: str | None = None

    @field_validator("content")
    @classmethod
    def content_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("content must not be empty.")
        return cleaned

    @field_validator("expires_at")
    @classmethod
    def validate_expires_at(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        parse_tz_aware_iso(cleaned, "expires_at")
        return datetime.fromisoformat(cleaned).astimezone(timezone.utc).isoformat()


class MemoryResponse(BaseModel):
    """Persisted personal agent memory record."""

    id: int
    memory_type: MemoryType
    content: str
    normalized_key: str
    language: str
    source: MemorySource
    confidence: float
    created_at: str
    updated_at: str
    last_used_at: str | None = None
    status: MemoryStatus
    expires_at: str | None = None


class MemorySearchRequest(BaseModel):
    """Query to retrieve relevant bounded memories."""

    query: str = Field(..., min_length=1, max_length=500)
    limit: int = Field(default=5, ge=1, le=10)

    @field_validator("query")
    @classmethod
    def query_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("query must not be empty.")
        return cleaned


MemoryCaptureAction = Literal[
    "none",
    "saved",
    "suggest_confirm",
    "updated",
    "deleted",
    "clarify",
    "rejected",
]


class MemoryCaptureRequest(BaseModel):
    """Natural-language instruction checked for explicit, inferred, or edit memory intents."""

    instruction: str = Field(..., min_length=1, max_length=2000)
    language: str | None = Field(default=None, max_length=32)

    @field_validator("instruction")
    @classmethod
    def instruction_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("instruction must not be empty.")
        return cleaned


class MemoryCaptureResult(BaseModel):
    """Result of conversational memory capture evaluation."""

    action: MemoryCaptureAction
    message: str
    memory: MemoryResponse | None = None
    suggested_memory: MemoryCreate | None = None
    suggestion_key: str | None = None


class MemoryCaptureConfirmRequest(BaseModel):
    """User confirmation or dismissal of an inferred memory suggestion."""

    accepted: bool
    memory: MemoryCreate | None = None
    suggestion_key: str | None = Field(default=None, max_length=200)


SuggestionFrequency = Literal["low", "balanced", "high"]


class ProactiveSettingsResponse(BaseModel):
    """User-controlled proactive assistant preferences."""

    enabled: bool = True
    preferred_briefing_time: str = "09:00"
    preferred_language: str = "auto"
    suggestion_frequency: SuggestionFrequency = "balanced"
    updated_at: str


class ProactiveSettingsUpdate(BaseModel):
    """Partial update for proactive assistant settings."""

    enabled: bool | None = None
    preferred_briefing_time: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    preferred_language: str | None = Field(default=None, min_length=2, max_length=32)
    suggestion_frequency: SuggestionFrequency | None = None


class BriefingItem(BaseModel):
    """Factual item included in a daily briefing with explicit source reference."""

    title: str
    detail: str
    source_ref: str


class ProactiveInsight(BaseModel):
    """Deterministic, reviewable, and dismissible proactive suggestion."""

    id: str
    category: Literal[
        "overdue_task",
        "overdue_reminder",
        "approaching_reminder",
        "approaching_deadline",
        "calendar_conflict",
        "unscheduled_task",
        "project_pending",
        "goal_overdue",
        "goal_blocked",
        "goal_milestone_due",
        "failed_workflow",
    ]
    severity: Literal["high", "medium", "low"]
    title: str
    explanation: str
    suggested_action: str
    source_refs: list[str]
    requires_approval: bool = True


class DailyBriefingResponse(BaseModel):
    """On-demand personal daily briefing grounded in SQLite records."""

    generated_at_utc: str
    language: str
    summary: str
    priority_items: list[BriefingItem] = Field(default_factory=list)
    todays_events: list[BriefingItem] = Field(default_factory=list)
    upcoming_reminders: list[BriefingItem] = Field(default_factory=list)
    overdue_items: list[BriefingItem] = Field(default_factory=list)
    pending_tasks: list[BriefingItem] = Field(default_factory=list)
    recently_completed: list[BriefingItem] = Field(default_factory=list)
    project_context: list[BriefingItem] = Field(default_factory=list)
    active_goals: list[BriefingItem] = Field(default_factory=list)
    failed_workflows: list[BriefingItem] = Field(default_factory=list)
    suggested_next_actions: list[str] = Field(default_factory=list)


GoalStatus = Literal["active", "paused", "completed", "cancelled"]
GoalStepStatus = Literal["pending", "in_progress", "completed", "blocked"]


class GoalPlanRequest(BaseModel):
    instruction: str = Field(..., min_length=1, max_length=2000)

    @field_validator("instruction")
    @classmethod
    def instruction_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("instruction must not be empty.")
        return cleaned


class GoalBreakdownStep(BaseModel):
    position: int = Field(..., ge=1, le=20)
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    suggested_tool: WorkflowToolName | None = None


class GoalBreakdownResponse(BaseModel):
    needs_clarification: bool = False
    clarification_question: str | None = None
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    priority: TaskPriority = "normal"
    steps: list[GoalBreakdownStep] = Field(default_factory=list, max_length=20)


class GoalStepCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    suggested_tool: WorkflowToolName | None = None
    linked_task_id: int | None = Field(default=None, gt=0)
    linked_workflow_id: int | None = Field(default=None, gt=0)


class GoalCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    priority: TaskPriority = "normal"
    target_date: str | None = None
    steps: list[GoalStepCreate] = Field(..., min_length=1, max_length=20)

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty.")
        return cleaned


class GoalStatusUpdate(BaseModel):
    status: GoalStatus
    completion_summary: str | None = Field(default=None, max_length=2000)


class GoalStepUpdate(BaseModel):
    status: GoalStepStatus | None = None
    linked_task_id: int | None = Field(default=None, gt=0)
    linked_workflow_id: int | None = Field(default=None, gt=0)


class GoalStepExecuteRequest(BaseModel):
    approved: bool = True
    local_now: str | None = None


class GoalStepResponse(BaseModel):
    id: int
    goal_id: int
    title: str
    description: str | None = None
    status: GoalStepStatus
    suggested_tool: WorkflowToolName | None = None
    linked_task_id: int | None = None
    linked_workflow_id: int | None = None
    position: int
    created_at: str
    updated_at: str
    completed_at: str | None = None


class GoalResponse(BaseModel):
    id: int
    title: str
    description: str | None = None
    status: GoalStatus
    priority: TaskPriority
    created_at: str
    updated_at: str
    target_date: str | None = None
    completion_summary: str | None = None
    completed_steps: int
    total_steps: int
    progress_percent: int
    steps: list[GoalStepResponse] = Field(default_factory=list)


class FollowThroughAlert(BaseModel):
    goal_id: int
    goal_title: str
    alert_type: Literal[
        "blocked_steps",
        "approaching_target",
        "overdue_target",
        "stale_progress",
        "ready_next_step",
    ]
    message: str
    suggested_next_step: str | None = None


class FollowThroughReport(BaseModel):
    active_goals: int
    completed_milestones: int
    alerts: list[FollowThroughAlert] = Field(default_factory=list)


MissionStatus = Literal[
    "draft",
    "awaiting_approval",
    "active",
    "paused",
    "completed",
    "failed",
    "cancelled",
]
MissionStepStatus = Literal[
    "pending",
    "awaiting_approval",
    "running",
    "completed",
    "failed",
    "skipped",
]


class MissionPlanRequest(BaseModel):
    """Request to interpret an objective into an editable multi-step mission plan."""

    objective: str = Field(..., min_length=1, max_length=2000)
    local_now: str | None = None
    preferred_language: str | None = Field(default=None, max_length=32)
    conversation_history: list[ConversationTurn] | None = Field(
        default=None, max_length=10
    )

    @field_validator("objective")
    @classmethod
    def objective_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("objective must not be empty.")
        return cleaned

    @field_validator("local_now")
    @classmethod
    def validate_local_now(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        parse_tz_aware_iso(cleaned, "local_now")
        return cleaned


class MissionPlanStep(BaseModel):
    """Single validated step inside a proposed or persisted mission."""

    step_number: int = Field(..., ge=1, le=12)
    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=1, max_length=600)
    tool_name: WorkflowToolName
    inputs: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[int] = Field(default_factory=list)
    requires_approval: bool = True

    @field_validator("title", "description")
    @classmethod
    def text_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Field must not be empty.")
        return cleaned

    @model_validator(mode="after")
    def enforce_safe_approval_policy(self) -> "MissionPlanStep":
        if self.tool_name in (
            "create_task",
            "create_document",
            "draft_email",
            "create_reminder",
        ):
            self.requires_approval = True
        elif self.tool_name == "manage_calendar":
            action = str(self.inputs.get("action", "")).strip()
            if action != "find_slots":
                self.requires_approval = True
        return self


class MissionPlanResponse(BaseModel):
    """Structured mission plan returned by Sarvam 105B."""

    needs_clarification: bool = False
    clarification_question: str | None = None
    detected_language: str | None = None
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    priority: TaskPriority = "normal"
    deadline: str | None = None
    steps: list[MissionPlanStep] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_steps_and_deps(self) -> "MissionPlanResponse":
        if self.needs_clarification:
            return self
        if not self.steps:
            raise ValueError(
                "Mission plan must include at least one step when needs_clarification is false."
            )
        seen: set[int] = set()
        for idx, step in enumerate(self.steps, start=1):
            if step.step_number != idx:
                raise ValueError(
                    f"Mission step numbers must be sequential starting at 1 (got {step.step_number} at position {idx})."
                )
            for dep in step.depends_on:
                if dep < 1 or dep >= step.step_number or dep not in seen:
                    raise ValueError(
                        f"Mission step {step.step_number} has invalid dependency {dep}."
                    )
            seen.add(step.step_number)
        return self


class MissionCreateRequest(BaseModel):
    """Request to persist a mission (with optional auto-start)."""

    objective: str = Field(..., min_length=1, max_length=2000)
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    priority: TaskPriority = "normal"
    deadline: str | None = None
    detected_language: str | None = Field(default=None, max_length=32)
    clarification_question: str | None = Field(default=None, max_length=500)
    local_now: str | None = None
    steps: list[MissionPlanStep] = Field(default_factory=list, max_length=12)
    auto_start: bool = False

    @field_validator("deadline")
    @classmethod
    def validate_deadline(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        parse_tz_aware_iso(cleaned, "deadline")
        return cleaned


class MissionStepUpdate(BaseModel):
    """Editable fields on a draft mission step before execution begins."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, min_length=1, max_length=600)
    inputs: dict[str, Any] | None = None


class MissionStepResponse(BaseModel):
    id: int
    mission_id: int
    step_number: int
    title: str
    description: str
    tool_name: WorkflowToolName
    input_data: dict[str, Any]
    depends_on: list[int]
    requires_approval: bool
    status: MissionStepStatus
    output_data: dict[str, Any] | None = None
    error_message: str | None = None
    linked_workflow_step_id: int | None = None
    linked_resource_type: str | None = None
    linked_resource_id: int | None = None
    idempotency_key: str
    created_at: str
    updated_at: str
    completed_at: str | None = None


class MissionResponse(BaseModel):
    id: int
    title: str
    description: str | None = None
    objective: str
    status: MissionStatus
    priority: TaskPriority
    deadline: str | None = None
    detected_language: str | None = None
    clarification_question: str | None = None
    linked_workflow_id: int | None = None
    final_report: str | None = None
    completed_steps: int
    total_steps: int
    progress_percent: int
    created_at: str
    updated_at: str
    completed_at: str | None = None
    steps: list[MissionStepResponse] = Field(default_factory=list)


class MissionApproveStepRequest(BaseModel):
    approved: bool = True
    modified_inputs: dict[str, Any] | None = None
