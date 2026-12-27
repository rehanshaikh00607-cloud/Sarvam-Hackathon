from contextlib import asynccontextmanager
import base64
import os
from pathlib import Path as FsPath, PurePosixPath
from typing import Any
from urllib.parse import unquote
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.app import db
from backend.app.db import init_db
from backend.app.schemas import (
    CalendarAvailabilityRequest,
    CalendarAvailabilityResponse,
    CalendarConflictCheckRequest,
    CalendarConflictCheckResponse,
    CalendarEventCreate,
    CalendarEventResponse,
    CalendarEventStatus,
    CalendarEventUpdate,
    CalendarReceiptResponse,
    DailyBriefingResponse,
    DocumentCreate,
    DocumentExecuteRequest,
    DocumentExecuteResponse,
    DocumentGenerateRequest,
    DocumentGenerateWithReceiptResponse,
    DocumentReceiptResponse,
    DocumentResponse,
    DocumentUpdate,
    EmailDraftCreate,
    EmailDraftResponse,
    EmailDraftUpdate,
    EmailDraftWithReceiptResponse,
    EmailGenerateRequest,
    EmailGenerateWithReceiptResponse,
    EmailReceiptResponse,
    ExecuteTaskRequest,
    ExecuteTaskResponse,
    FollowThroughReport,
    GoalBreakdownResponse,
    GoalCreate,
    GoalPlanRequest,
    GoalResponse,
    GoalStatusUpdate,
    GoalStepExecuteRequest,
    GoalStepUpdate,
    MissionApproveStepRequest,
    MissionCreateRequest,
    MissionPlanRequest,
    MissionPlanResponse,
    MissionResponse,
    MissionStepUpdate,
    LanguageCapability,
    MemoryCaptureConfirmRequest,
    MemoryCaptureRequest,
    MemoryCaptureResult,
    MemoryCreate,
    MemoryResponse,
    MemorySearchRequest,
    MemoryType,
    MemoryUpdate,
    PlanRequest,
    PlanResponse,
    ProactiveInsight,
    ProactiveSettingsResponse,
    ProactiveSettingsUpdate,
    ReminderCreate,
    ReminderFilter,
    ReminderInterpretRequest,
    ReminderInterpretResponse,
    ReminderResponse,
    ReminderUpdate,
    ResearchExecuteResponse,
    ResearchReceiptResponse,
    ResearchRecordResponse,
    ResearchRequest,
    SmartScheduleRequest,
    SmartScheduleResponse,
    TaskCreate,
    TaskResponse,
    TaskUpdate,
    VoiceSynthesizeRequest,
    VoiceSynthesizeResponse,
    VoiceTranscribeRequest,
    VoiceTranscribeResponse,
    WorkflowCreateRequest,
    WorkflowPlanRequest,
    WorkflowPlanResponse,
    WorkflowResponse,
    WorkflowStepApproveRequest,
)
from backend.app.services import (
    auth_service,
    calendar_service,
    document_receipt_service,
    document_service,
    email_receipt_service,
    email_service,
    goal_service,
    language_registry,
    memory_service,
    mission_service,
    proactive_service,
    reminder_service,
    research_service,
    scheduling_service,
    task_service,
    voice_service,
    workflow_service,
)
from backend.app.services.auth_service import (
    AuthConfigurationError,
    AuthValidationError,
    DuplicateEmailError,
)
from backend.app.services.voice_service import VoiceUnsupportedLanguageError
from backend.app.services.tool_registry import (
    ToolExecutionError,
    ToolNotRegisteredError,
)
from backend.app.services.calendar_service import CalendarConflictError
from backend.app.services.research_service import (
    SearchConfigurationError,
    SearchProviderError,
)
from backend.app.services.sarvam_service import (
    SarvamConfigurationError,
    SarvamUpstreamError,
    _load_root_dotenv,
    generate_document_draft,
    generate_email_draft,
    generate_plan,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Validate configuration and initialize SQLite database on startup."""
    _load_root_dotenv()
    auth_service.validate_startup_configuration(db.DB_PATH)
    init_db()
    yield


_enable_api_docs = os.environ.get("DOIT_ENABLE_API_DOCS", "").strip().lower() in {
    "1",
    "true",
    "yes",
}
app = FastAPI(
    title="DOIT AI",
    lifespan=lifespan,
    docs_url="/docs" if _enable_api_docs else None,
    redoc_url="/redoc" if _enable_api_docs else None,
    openapi_url="/openapi.json" if _enable_api_docs else None,
)

_allowed_origins = [
    origin.strip()
    for origin in os.environ.get("DOIT_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]

_PUBLIC_API_ROUTES = frozenset(
    {
        ("POST", "/api/auth/login"),
        ("POST", "/api/auth/register"),
        ("POST", "/api/auth/logout"),
        ("GET", "/api/auth/status"),
    }
)


_AI_ENDPOINT_RATE_LIMITS: dict[tuple[str, str], tuple[int, int]] = {
    ("POST", "/api/voice/transcribe"): (20, 60),
    ("POST", "/api/research"): (10, 60),
    ("POST", "/api/agent/plan"): (20, 60),
    ("POST", "/api/workflows/plan"): (20, 60),
    ("POST", "/api/missions/plan"): (20, 60),
}


@app.middleware("http")
async def enforce_owner_authentication(request: Request, call_next):
    """Protect all /api/* routes by default using signed HttpOnly session cookies."""
    path = request.url.path
    if request.method == "OPTIONS":
        return await call_next(request)

    is_api_path = path == "/api" or path.startswith("/api/")
    if not is_api_path:
        return await call_next(request)

    _load_root_dotenv()
    trust_proxy = auth_service.trust_proxy_headers()

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if not auth_service.is_same_origin_request(
            origin_header=request.headers.get("origin"),
            referer_header=request.headers.get("referer"),
            host_header=request.headers.get("host"),
            scheme=request.url.scheme,
            forwarded_proto=request.headers.get("x-forwarded-proto") if trust_proxy else None,
            forwarded_host=request.headers.get("x-forwarded-host") if trust_proxy else None,
            allowed_origins=_allowed_origins,
        ):
            return JSONResponse(
                status_code=403,
                content={"detail": "Cross-origin request rejected."},
            )

    if (request.method, path) in _PUBLIC_API_ROUTES:
        return await call_next(request)

    token = request.cookies.get(auth_service.SESSION_COOKIE_NAME, "")
    session_payload = auth_service.verify_session_token(token)
    if session_payload is None:
        return JSONResponse(
            status_code=401,
            content={"detail": "Authentication required."},
        )
    request.state.session = session_payload
    request.state.user_id = session_payload.get("user_id")
    request.state.user_role = session_payload.get("role")

    rate_rule = _AI_ENDPOINT_RATE_LIMITS.get((request.method, path))
    if rate_rule is not None:
        max_reqs, window_secs = rate_rule
        retry_after = auth_service.check_endpoint_rate_limit(
            path,
            _get_client_ip(request),
            max_requests=max_reqs,
            window_seconds=window_secs,
        )
        if retry_after is not None:
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Please try again shortly."},
                headers={"Retry-After": str(retry_after)},
            )

    return await call_next(request)


if _allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )


class OwnerLoginRequest(BaseModel):
    email: str | None = Field(default=None, max_length=254)
    password: str = Field(..., min_length=1, max_length=512)


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=512)
    display_name: str | None = Field(default=None, max_length=100)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=512)
    new_password: str = Field(..., min_length=1, max_length=512)


def _should_use_secure_cookie(request: Request) -> bool:
    override = os.environ.get("DOIT_COOKIE_SECURE", "").strip().lower()
    if override in {"1", "true", "yes"}:
        return True
    if override in {"0", "false", "no"}:
        return False
    if auth_service.is_production_mode():
        return True
    if auth_service.trust_proxy_headers():
        forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if forwarded_proto == "https":
            return True
    return request.url.scheme == "https"


@app.get("/health")
def health() -> dict[str, object]:
    """Return service health status separately from AI provider configuration."""
    _load_root_dotenv()
    ai_configured = bool(os.environ.get("SARVAM_API_KEY", "").strip())
    return {
        "status": "ok",
        "app": "DOIT AI",
        "ai_provider_configured": ai_configured,
    }


@app.get("/api/auth/status")
def auth_status(request: Request) -> dict[str, bool]:
    """Return minimal authentication state without exposing secrets or user data."""
    _load_root_dotenv()
    token = request.cookies.get(auth_service.SESSION_COOKIE_NAME, "")
    return {
        "authenticated": auth_service.verify_session_token(token) is not None,
        "auth_configured": auth_service.is_auth_configured(),
        "registration_enabled": auth_service.is_registration_enabled(),
    }


def _get_client_ip(request: Request) -> str:
    if auth_service.trust_proxy_headers():
        forwarded_for = (request.headers.get("x-forwarded-for") or "").strip()
        if forwarded_for:
            return forwarded_for.split(",")[0].strip() or "unknown"
    return request.client.host if request.client and request.client.host else "unknown"


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=auth_service.SESSION_COOKIE_NAME,
        value=token,
        max_age=auth_service.get_session_ttl_seconds(),
        httponly=True,
        secure=_should_use_secure_cookie(request),
        samesite="lax",
        path="/",
    )


def get_required_user_id(request: Request) -> int:
    """Resolve the verified authenticated user's database ID from the session.

    Never reads user_id from query parameters, request bodies, or headers, and
    never auto-creates or falls back to another user account.
    """
    session_payload = getattr(request.state, "session", None)
    if session_payload is None:
        token = request.cookies.get(auth_service.SESSION_COOKIE_NAME, "")
        session_payload = auth_service.verify_session_token(token)

    user_id = auth_service.resolve_session_user_id(session_payload)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )
    return user_id


@app.post("/api/auth/register", status_code=status.HTTP_201_CREATED)
def register_account(
    payload: RegisterRequest, request: Request, response: Response
) -> dict[str, Any]:
    """Register a new user account when signup is enabled and issue a session cookie."""
    _load_root_dotenv()
    if not auth_service.is_registration_enabled():
        raise HTTPException(
            status_code=403,
            detail="Public registration is disabled.",
        )

    client_ip = _get_client_ip(request)
    retry_after = auth_service.check_endpoint_rate_limit(
        "/api/auth/register",
        client_ip,
        max_requests=10,
        window_seconds=300,
    )
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail="Too many registration attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    try:
        user_dict, token = auth_service.register_user(
            email=payload.email,
            password=payload.password,
            display_name=payload.display_name,
        )
    except AuthConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Authentication service is not configured.",
        ) from exc
    except DuplicateEmailError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuthValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    existing_token = request.cookies.get(auth_service.SESSION_COOKIE_NAME, "")
    if existing_token:
        auth_service.revoke_session_token(existing_token)

    _set_session_cookie(response, request, token)
    return {"authenticated": True, "user": user_dict}


@app.post("/api/auth/login")
def owner_login(payload: OwnerLoginRequest, request: Request, response: Response) -> dict[str, Any]:
    """Authenticate an email/password user or legacy owner password and issue a session cookie."""
    _load_root_dotenv()
    client_ip = _get_client_ip(request)

    if payload.email is not None and payload.email.strip():
        norm_key = f"{client_ip}:{payload.email.strip().lower()}"
        retry_after = auth_service.check_login_rate_limit(norm_key) or auth_service.check_login_rate_limit(client_ip)
        if retry_after is not None:
            raise HTTPException(
                status_code=429,
                detail="Too many failed login attempts. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )
        try:
            auth_result = auth_service.authenticate_user(payload.email, payload.password)
        except AuthConfigurationError as exc:
            raise HTTPException(
                status_code=503,
                detail="Authentication service is not configured.",
            ) from exc

        if auth_result is None:
            auth_service.record_failed_login(norm_key)
            auth_service.record_failed_login(client_ip)
            raise HTTPException(status_code=401, detail="Invalid email or password.")

        user_dict, token = auth_result
        auth_service.clear_login_failures(norm_key)
        auth_service.clear_login_failures(client_ip)
        existing_token = request.cookies.get(auth_service.SESSION_COOKIE_NAME, "")
        if existing_token:
            auth_service.revoke_session_token(existing_token)
        _set_session_cookie(response, request, token)
        return {"authenticated": True, "user": user_dict}

    retry_after = auth_service.check_login_rate_limit(client_ip)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail="Too many failed login attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    try:
        token = auth_service.authenticate_owner(payload.password)
    except AuthConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Authentication service is not configured.",
        ) from exc

    if token is None:
        auth_service.record_failed_login(client_ip)
        raise HTTPException(status_code=401, detail="Invalid password.")

    auth_service.clear_login_failures(client_ip)
    existing_token = request.cookies.get(auth_service.SESSION_COOKIE_NAME, "")
    if existing_token:
        auth_service.revoke_session_token(existing_token)

    _set_session_cookie(response, request, token)
    return {"authenticated": True}


@app.get("/api/auth/me")
def auth_me(request: Request) -> dict[str, Any]:
    """Return the currently authenticated user profile without sensitive fields."""
    user_id = getattr(request.state, "user_id", None)
    if user_id is None:
        user_id = auth_service.resolve_session_user_id(getattr(request.state, "session", None))
    if user_id is None:
        session = getattr(request.state, "session", None)
        if isinstance(session, dict) and session.get("sub") == "owner":
            return {
                "id": None,
                "email": None,
                "display_name": "Owner",
                "role": "owner",
                "is_active": True,
            }
        raise HTTPException(status_code=401, detail="Authentication required.")
    user = auth_service.get_user_by_id(int(user_id))
    if user is None or not bool(user.get("is_active", True)):
        raise HTTPException(status_code=401, detail="Authentication required.")
    return user


@app.post("/api/auth/change-password")
def change_password(
    payload: ChangePasswordRequest, request: Request, response: Response
) -> dict[str, Any]:
    """Change password for an authenticated user and revoke all prior sessions."""
    user_id = getattr(request.state, "user_id", None)
    if user_id is None:
        user_id = auth_service.resolve_session_user_id(getattr(request.state, "session", None))
    if user_id is None:
        raise HTTPException(
            status_code=400,
            detail="Password change is only available for database-backed user accounts.",
        )
    try:
        result = auth_service.change_user_password(
            user_id=int(user_id),
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
    except AuthValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if result is None:
        raise HTTPException(status_code=401, detail="Current password is incorrect.")

    user_dict, new_token = result
    old_token = request.cookies.get(auth_service.SESSION_COOKIE_NAME, "")
    if old_token:
        auth_service.revoke_session_token(old_token)
    _set_session_cookie(response, request, new_token)
    return {"authenticated": True, "user": user_dict}


@app.post("/api/auth/logout-all")
def logout_all_sessions(request: Request, response: Response) -> dict[str, bool]:
    """Invalidate all active sessions for the current user and clear cookie."""
    token = request.cookies.get(auth_service.SESSION_COOKIE_NAME, "")
    if token:
        auth_service.revoke_session_token(token)
    user_id = getattr(request.state, "user_id", None)
    if user_id is None:
        user_id = auth_service.resolve_session_user_id(getattr(request.state, "session", None))
    if user_id is not None:
        auth_service.revoke_all_user_sessions(int(user_id))
    response.delete_cookie(
        key=auth_service.SESSION_COOKIE_NAME,
        httponly=True,
        secure=_should_use_secure_cookie(request),
        samesite="lax",
        path="/",
    )
    return {"authenticated": False}


@app.post("/api/auth/logout")
def owner_logout(request: Request, response: Response) -> dict[str, bool]:
    """Invalidate the active session token and clear the session cookie."""
    token = request.cookies.get(auth_service.SESSION_COOKIE_NAME, "")
    if token:
        auth_service.revoke_session_token(token)
    response.delete_cookie(
        key=auth_service.SESSION_COOKIE_NAME,
        httponly=True,
        secure=_should_use_secure_cookie(request),
        samesite="lax",
        path="/",
    )
    return {"authenticated": False}


@app.post("/api/agent/plan", response_model=PlanResponse)
def create_agent_plan(payload: PlanRequest) -> PlanResponse:
    """Generate a structured execution plan using Sarvam 105B."""
    try:
        return generate_plan(payload.request)
    except SarvamConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc





@app.post(
    "/api/agent/execute",
    response_model=ExecuteTaskResponse,
    status_code=status.HTTP_201_CREATED,
)
def execute_approved_task(
    payload: ExecuteTaskRequest,
    user_id: int = Depends(get_required_user_id),
) -> ExecuteTaskResponse:
    """Persist a user-approved task in SQLite and return an execution receipt."""
    task = task_service.create_task(
        TaskCreate(
            title=payload.title,
            description=payload.description,
            deadline=payload.deadline,
            priority=payload.priority,
        ),
        user_id=user_id,
    )
    return ExecuteTaskResponse(status="executed", tool="tasks", task=task)


@app.post("/api/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def create_task(
    payload: TaskCreate,
    user_id: int = Depends(get_required_user_id),
) -> TaskResponse:
    """Create a persistent task."""
    return task_service.create_task(payload, user_id=user_id)


@app.get("/api/tasks", response_model=list[TaskResponse])
def list_tasks(user_id: int = Depends(get_required_user_id)) -> list[TaskResponse]:
    """List all tasks."""
    return task_service.list_tasks(user_id=user_id)


@app.get("/api/tasks/{task_id}", response_model=TaskResponse)
def get_task(
    task_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> TaskResponse:
    """Retrieve a single task by ID."""
    task = task_service.get_task(task_id, user_id=user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found.")
    return task


@app.patch("/api/tasks/{task_id}", response_model=TaskResponse)
def update_task(
    payload: TaskUpdate,
    task_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> TaskResponse:
    """Update one or more fields on an existing task."""
    try:
        task = task_service.update_task(task_id, payload, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found.")
    return task


@app.patch("/api/tasks/{task_id}/complete", response_model=TaskResponse)
def complete_task(
    task_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> TaskResponse:
    """Mark an existing task as completed."""
    task = task_service.complete_task(task_id, user_id=user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found.")
    return task


@app.delete("/api/tasks/{task_id}")
def delete_task(
    task_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> dict[str, object]:
    """Delete a task by ID."""
    deleted = task_service.delete_task(task_id, user_id=user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found.")
    return {"status": "deleted", "id": task_id}


@app.post(
    "/api/documents/generate",
    response_model=DocumentGenerateWithReceiptResponse,
)
def generate_document(
    payload: DocumentGenerateRequest,
    user_id: int = Depends(get_required_user_id),
) -> DocumentGenerateWithReceiptResponse:
    """Generate a note or document draft using Sarvam 105B with a pending receipt."""
    try:
        draft = generate_document_draft(payload.instruction)
    except SarvamConfigurationError as exc:
        document_receipt_service.create_receipt(
            instruction=payload.instruction,
            generation_status="failed",
            save_status="not_attempted",
            error_message=str(exc),
            user_id=user_id,
        )
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        document_receipt_service.create_receipt(
            instruction=payload.instruction,
            generation_status="failed",
            save_status="not_attempted",
            error_message=str(exc),
            user_id=user_id,
        )
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    receipt = document_receipt_service.create_receipt(
        instruction=payload.instruction,
        generation_status="succeeded",
        generated_title=draft.title,
        document_type=draft.document_type,
        save_status="pending",
        user_id=user_id,
    )
    return DocumentGenerateWithReceiptResponse(
        title=draft.title,
        content=draft.content,
        document_type=draft.document_type,
        receipt=receipt,
    )


@app.post(
    "/api/documents/execute",
    response_model=DocumentExecuteResponse,
    status_code=status.HTTP_201_CREATED,
)
def execute_document_save(
    payload: DocumentExecuteRequest,
    user_id: int = Depends(get_required_user_id),
) -> DocumentExecuteResponse:
    """Persist an approved AI-generated document and update its execution receipt."""
    existing = document_receipt_service.get_receipt(
        payload.execution_id, user_id=user_id
    )
    if existing is None:
        raise HTTPException(
            status_code=404,
            detail=f"Execution receipt {payload.execution_id} not found.",
        )
    if existing.generation_status != "succeeded":
        raise HTTPException(
            status_code=409,
            detail="Cannot save a document for a failed generation.",
        )
    if existing.save_status == "saved":
        raise HTTPException(
            status_code=409,
            detail="This execution has already been saved.",
        )

    try:
        saved_doc = document_service.create_document(
            DocumentCreate(
                title=payload.title,
                content=payload.content,
                document_type=payload.document_type,
            ),
            user_id=user_id,
        )
    except Exception as exc:
        document_receipt_service.update_receipt_save_result(
            payload.execution_id,
            saved_document_id=None,
            save_status="failed",
            generated_title=payload.title,
            document_type=payload.document_type,
            error_message="Failed to save document to database.",
            user_id=user_id,
        )
        raise HTTPException(
            status_code=500,
            detail="Failed to save document to database.",
        ) from exc

    updated_receipt = document_receipt_service.update_receipt_save_result(
        payload.execution_id,
        saved_document_id=saved_doc.id,
        save_status="saved",
        generated_title=saved_doc.title,
        document_type=saved_doc.document_type,
        error_message=None,
        user_id=user_id,
    )
    assert updated_receipt is not None
    return DocumentExecuteResponse(document=saved_doc, receipt=updated_receipt)


@app.get("/api/documents/receipts", response_model=list[DocumentReceiptResponse])
def list_document_receipts(
    user_id: int = Depends(get_required_user_id),
) -> list[DocumentReceiptResponse]:
    """List persisted document execution receipts."""
    return document_receipt_service.list_receipts(user_id=user_id)


@app.post(
    "/api/documents",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_document(
    payload: DocumentCreate,
    user_id: int = Depends(get_required_user_id),
) -> DocumentResponse:
    """Create a persistent note or document."""
    return document_service.create_document(payload, user_id=user_id)


@app.get("/api/documents", response_model=list[DocumentResponse])
def list_documents(
    user_id: int = Depends(get_required_user_id),
) -> list[DocumentResponse]:
    """List all notes and documents."""
    return document_service.list_documents(user_id=user_id)


@app.get("/api/documents/{document_id}", response_model=DocumentResponse)
def get_document(
    document_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> DocumentResponse:
    """Retrieve a single note or document by ID."""
    doc = document_service.get_document(document_id, user_id=user_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document {document_id} not found.")
    return doc


@app.patch("/api/documents/{document_id}", response_model=DocumentResponse)
def update_document(
    payload: DocumentUpdate,
    document_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> DocumentResponse:
    """Update title, content, or document_type on an existing document."""
    try:
        doc = document_service.update_document(document_id, payload, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document {document_id} not found.")
    return doc


@app.delete("/api/documents/{document_id}")
def delete_document(
    document_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> dict[str, object]:
    """Delete a note or document by ID."""
    deleted = document_service.delete_document(document_id, user_id=user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Document {document_id} not found.")
    return {"status": "deleted", "id": document_id}


@app.post("/api/emails/generate", response_model=EmailGenerateWithReceiptResponse)
def generate_email(
    payload: EmailGenerateRequest,
    user_id: int = Depends(get_required_user_id),
) -> EmailGenerateWithReceiptResponse:
    """Generate a reviewable email draft using Sarvam 105B with a pending receipt."""
    recipient_context = (
        payload.recipient.strip() if payload.recipient and payload.recipient.strip() else None
    )
    try:
        draft = generate_email_draft(payload)
    except SarvamConfigurationError as exc:
        email_receipt_service.create_receipt(
            purpose=payload.purpose,
            recipient_context=recipient_context,
            generation_status="failed",
            save_status="not_attempted",
            error_message=str(exc),
            user_id=user_id,
        )
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        email_receipt_service.create_receipt(
            purpose=payload.purpose,
            recipient_context=recipient_context,
            generation_status="failed",
            save_status="not_attempted",
            error_message=str(exc),
            user_id=user_id,
        )
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    receipt = email_receipt_service.create_receipt(
        purpose=payload.purpose,
        recipient_context=recipient_context,
        generation_status="succeeded",
        generated_subject=draft.subject,
        save_status="pending",
        user_id=user_id,
    )
    return EmailGenerateWithReceiptResponse(
        subject=draft.subject,
        body=draft.body,
        execution_id=receipt.execution_id,
        receipt=receipt,
    )


@app.get("/api/emails/receipts", response_model=list[EmailReceiptResponse])
def list_email_receipts(
    user_id: int = Depends(get_required_user_id),
) -> list[EmailReceiptResponse]:
    """List persisted email execution receipts."""
    return email_receipt_service.list_receipts(user_id=user_id)


@app.post(
    "/api/emails",
    response_model=EmailDraftWithReceiptResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_email(
    payload: EmailDraftCreate,
    user_id: int = Depends(get_required_user_id),
) -> EmailDraftWithReceiptResponse:
    """Save a new email draft in SQLite (updating execution receipt if AI-generated)."""
    if payload.execution_id is not None:
        existing_receipt = email_receipt_service.get_receipt(
            payload.execution_id, user_id=user_id
        )
        if existing_receipt is None:
            raise HTTPException(
                status_code=404,
                detail=f"Email execution receipt {payload.execution_id} not found.",
            )
        if existing_receipt.generation_status != "succeeded":
            raise HTTPException(
                status_code=409,
                detail="Cannot save an email draft for a failed generation.",
            )
        if existing_receipt.save_status == "saved":
            raise HTTPException(
                status_code=409,
                detail="This email execution has already been saved.",
            )

    try:
        if payload.execution_id is not None:
            return email_service.create_email_draft_with_receipt(
                payload, payload.execution_id, user_id=user_id
            )
        saved_draft = email_service.create_email_draft(payload, user_id=user_id)
        return EmailDraftWithReceiptResponse(
            **saved_draft.model_dump(),
            receipt=None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        if payload.execution_id is not None:
            email_receipt_service.update_receipt_save_result(
                payload.execution_id,
                saved_email_id=None,
                save_status="failed",
                generated_subject=payload.subject,
                error_message="Failed to save email draft to database.",
                user_id=user_id,
            )
        raise HTTPException(
            status_code=500,
            detail="Failed to save email draft to database.",
        ) from exc


@app.get("/api/emails", response_model=list[EmailDraftResponse])
def list_emails(
    user_id: int = Depends(get_required_user_id),
) -> list[EmailDraftResponse]:
    """List all saved email drafts."""
    return email_service.list_email_drafts(user_id=user_id)


@app.get("/api/emails/{email_id}", response_model=EmailDraftResponse)
def get_email(
    email_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> EmailDraftResponse:
    """Retrieve a single saved email draft by ID."""
    draft = email_service.get_email_draft(email_id, user_id=user_id)
    if draft is None:
        raise HTTPException(status_code=404, detail=f"Email draft {email_id} not found.")
    return draft


@app.patch("/api/emails/{email_id}", response_model=EmailDraftResponse)
def update_email(
    payload: EmailDraftUpdate,
    email_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> EmailDraftResponse:
    """Update fields on an existing email draft."""
    try:
        draft = email_service.update_email_draft(email_id, payload, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if draft is None:
        raise HTTPException(status_code=404, detail=f"Email draft {email_id} not found.")
    return draft


@app.delete("/api/emails/{email_id}")
def delete_email(
    email_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> dict[str, object]:
    """Delete an email draft by ID."""
    deleted = email_service.delete_email_draft(email_id, user_id=user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Email draft {email_id} not found.")
    return {"status": "deleted", "id": email_id}


@app.post("/api/research", response_model=ResearchExecuteResponse)
def run_research(
    payload: ResearchRequest,
    user_id: int = Depends(get_required_user_id),
) -> ResearchExecuteResponse:
    """Execute a web research query with configured search provider + Sarvam 105B."""
    try:
        return research_service.execute_research(
            payload.query, max_results=payload.max_results, user_id=user_id
        )
    except (SearchConfigurationError, SarvamConfigurationError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (SearchProviderError, SarvamUpstreamError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/research/history", response_model=list[ResearchRecordResponse])
def list_research_history(
    user_id: int = Depends(get_required_user_id),
) -> list[ResearchRecordResponse]:
    """Retrieve previous research records."""
    return research_service.list_research_records(user_id=user_id)


@app.get("/api/research/receipts", response_model=list[ResearchReceiptResponse])
def list_research_receipts(
    user_id: int = Depends(get_required_user_id),
) -> list[ResearchReceiptResponse]:
    """Retrieve research execution receipts."""
    return research_service.list_research_receipts(user_id=user_id)


@app.get("/api/research/{research_id}", response_model=ResearchRecordResponse)
def get_research(
    research_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> ResearchRecordResponse:
    """Retrieve one saved research record by ID."""
    record = research_service.get_research_record(research_id, user_id=user_id)
    if record is None:
        raise HTTPException(
            status_code=404, detail=f"Research record {research_id} not found."
        )
    return record


@app.delete("/api/research/{research_id}")
def delete_research(
    research_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> dict[str, object]:
    """Delete a saved research record by ID."""
    deleted = research_service.delete_research_record(research_id, user_id=user_id)
    if not deleted:
        raise HTTPException(
            status_code=404, detail=f"Research record {research_id} not found."
        )
    return {"status": "deleted", "id": research_id}


@app.post(
    "/api/calendar/conflicts/check",
    response_model=CalendarConflictCheckResponse,
)
def check_calendar_conflicts(
    payload: CalendarConflictCheckRequest,
    user_id: int = Depends(get_required_user_id),
) -> CalendarConflictCheckResponse:
    """Check whether a proposed time range conflicts with scheduled events."""
    conflicts = calendar_service.find_conflicts(
        payload.start_datetime,
        payload.end_datetime,
        all_day=payload.all_day,
        exclude_event_id=payload.exclude_event_id,
        user_id=user_id,
    )
    return CalendarConflictCheckResponse(
        has_conflict=len(conflicts) > 0,
        conflicts=conflicts,
    )


@app.post(
    "/api/calendar/availability",
    response_model=CalendarAvailabilityResponse,
)
def get_calendar_availability(
    payload: CalendarAvailabilityRequest,
    user_id: int = Depends(get_required_user_id),
) -> CalendarAvailabilityResponse:
    """Find available time slots within a requested date range and duration."""
    return calendar_service.find_available_slots(
        payload.start_datetime,
        payload.end_datetime,
        duration_minutes=payload.duration_minutes,
        user_id=user_id,
    )


@app.post(
    "/api/calendar/smart-schedule",
    response_model=SmartScheduleResponse,
)
def smart_schedule(
    payload: SmartScheduleRequest,
    user_id: int = Depends(get_required_user_id),
) -> SmartScheduleResponse:
    """Interpret a natural-language scheduling request and suggest free slots."""
    try:
        return scheduling_service.suggest_schedule(payload, user_id=user_id)
    except SarvamConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post(
    "/api/calendar/events",
    response_model=CalendarEventResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_calendar_event(
    payload: CalendarEventCreate,
    user_id: int = Depends(get_required_user_id),
) -> CalendarEventResponse:
    """Create a local SQLite calendar event."""
    try:
        return calendar_service.create_event(payload, user_id=user_id)
    except CalendarConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Scheduling conflict detected.",
                "conflicts": [c.model_dump() for c in exc.conflicts],
            },
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail="Failed to create calendar event."
        ) from exc


@app.get("/api/calendar/events", response_model=list[CalendarEventResponse])
def list_calendar_events(
    start_after: str | None = Query(default=None),
    end_before: str | None = Query(default=None),
    event_status: CalendarEventStatus | None = Query(default=None, alias="status"),
    user_id: int = Depends(get_required_user_id),
) -> list[CalendarEventResponse]:
    """List local calendar events with optional date-range and status filters."""
    try:
        return calendar_service.list_events(
            start_after=start_after,
            end_before=end_before,
            status=event_status,
            user_id=user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/calendar/receipts", response_model=list[CalendarReceiptResponse])
def list_calendar_receipts(
    user_id: int = Depends(get_required_user_id),
) -> list[CalendarReceiptResponse]:
    """List calendar execution receipts."""
    return calendar_service.list_receipts(user_id=user_id)


@app.get("/api/calendar/events/{event_id}", response_model=CalendarEventResponse)
def get_calendar_event(
    event_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> CalendarEventResponse:
    """Retrieve a single calendar event by ID."""
    event = calendar_service.get_event(event_id, user_id=user_id)
    if event is None:
        raise HTTPException(
            status_code=404, detail=f"Calendar event {event_id} not found."
        )
    return event


@app.patch("/api/calendar/events/{event_id}", response_model=CalendarEventResponse)
def update_calendar_event(
    payload: CalendarEventUpdate,
    event_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> CalendarEventResponse:
    """Update fields on an existing calendar event."""
    try:
        event = calendar_service.update_event(event_id, payload, user_id=user_id)
    except CalendarConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Scheduling conflict detected.",
                "conflicts": [c.model_dump() for c in exc.conflicts],
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if event is None:
        raise HTTPException(
            status_code=404, detail=f"Calendar event {event_id} not found."
        )
    return event


@app.post(
    "/api/calendar/events/{event_id}/cancel",
    response_model=CalendarEventResponse,
)
def cancel_calendar_event(
    event_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> CalendarEventResponse:
    """Cancel a calendar event without deleting its historical record."""
    event = calendar_service.cancel_event(event_id, user_id=user_id)
    if event is None:
        raise HTTPException(
            status_code=404, detail=f"Calendar event {event_id} not found."
        )
    return event


@app.delete("/api/calendar/events/{event_id}")
def delete_calendar_event(
    event_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> dict[str, object]:
    """Delete a calendar event by ID while retaining its execution receipt."""
    deleted = calendar_service.delete_event(event_id, user_id=user_id)
    if not deleted:
        raise HTTPException(
            status_code=404, detail=f"Calendar event {event_id} not found."
        )
    return {"status": "deleted", "id": event_id}


@app.post(
    "/api/agent/workflows/plan",
    response_model=WorkflowPlanResponse,
)
def plan_agent_workflow(
    payload: WorkflowPlanRequest,
    user_id: int = Depends(get_required_user_id),
) -> WorkflowPlanResponse:
    """Plan a structured multi-step workflow without persisting or executing tools."""
    try:
        return workflow_service.plan_workflow(payload, user_id=user_id)
    except SarvamConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc




    except (ToolNotRegisteredError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post(
    "/api/workflows",
    response_model=WorkflowResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_workflow(
    payload: WorkflowCreateRequest,
    user_id: int = Depends(get_required_user_id),
) -> WorkflowResponse:
    """Plan a structured multi-step workflow and execute eligible steps."""
    try:
        return workflow_service.create_workflow(payload, user_id=user_id)
    except SarvamConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc




    except (ToolNotRegisteredError, ToolExecutionError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/workflows", response_model=list[WorkflowResponse])
def list_workflows(user_id: int = Depends(get_required_user_id)) -> list[WorkflowResponse]:
    """List persisted workflows ordered newest first."""
    return workflow_service.list_workflows(user_id=user_id)


@app.get("/api/workflows/{workflow_id}", response_model=WorkflowResponse)
def get_workflow(
    workflow_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> WorkflowResponse:
    """Retrieve a persisted workflow and its steps."""
    wf = workflow_service.get_workflow(workflow_id, user_id=user_id)
    if wf is None:
        raise HTTPException(status_code=404, detail=f"Workflow {workflow_id} not found.")
    return wf


@app.post("/api/workflows/{workflow_id}/run", response_model=WorkflowResponse)
def run_workflow(
    workflow_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> WorkflowResponse:
    """Resume executing eligible pending steps of a persisted workflow."""
    try:
        return workflow_service.run_workflow(workflow_id, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post(
    "/api/workflows/{workflow_id}/steps/{step_id}/approve",
    response_model=WorkflowResponse,
)
def approve_workflow_step(
    payload: WorkflowStepApproveRequest,
    workflow_id: int = Path(..., gt=0),
    step_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> WorkflowResponse:
    """Approve or reject a paused workflow step and resume execution."""
    try:
        return workflow_service.approve_workflow_step(
            workflow_id, step_id, payload.approved, payload.inputs, user_id=user_id
        )
    except ValueError as exc:
        msg = str(exc)
        code = 404 if "not found" in msg.lower() else 422
        raise HTTPException(status_code=code, detail=msg) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/workflows/{workflow_id}/cancel", response_model=WorkflowResponse)
def cancel_workflow(
    workflow_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> WorkflowResponse:
    """Cancel a workflow and skip remaining unexecuted steps."""
    wf = workflow_service.cancel_workflow(workflow_id, user_id=user_id)
    if wf is None:
        raise HTTPException(status_code=404, detail=f"Workflow {workflow_id} not found.")
    return wf


@app.post(
    "/api/workflows/{workflow_id}/steps/{step_id}/retry",
    response_model=WorkflowResponse,
)
def retry_workflow_step(
    workflow_id: int = Path(..., gt=0),
    step_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> WorkflowResponse:
    """Safely retry an eligible failed workflow step."""
    try:
        return workflow_service.retry_workflow_step(workflow_id, step_id, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (RuntimeError, ToolNotRegisteredError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/reminders/interpret", response_model=ReminderInterpretResponse)
def interpret_reminder(payload: ReminderInterpretRequest) -> ReminderInterpretResponse:
    """Interpret a natural-language reminder in English, Hindi, or Marathi."""
    try:
        return reminder_service.interpret_reminder(payload)
    except SarvamConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc





@app.post(
    "/api/reminders",
    response_model=ReminderResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_reminder(
    payload: ReminderCreate,
    user_id: int = Depends(get_required_user_id),
) -> ReminderResponse:
    """Create a persistent one-time reminder stored in UTC."""
    return reminder_service.create_reminder(payload, user_id=user_id)


@app.get("/api/reminders", response_model=list[ReminderResponse])
def list_reminders(
    filter_type: ReminderFilter = Query(default="all", alias="filter"),
    now_utc: str | None = Query(default=None),
    user_id: int = Depends(get_required_user_id),
) -> list[ReminderResponse]:
    """List reminders filtered by all, upcoming, overdue, due, completed, or dismissed."""
    try:
        return reminder_service.list_reminders(
            filter_type=filter_type, now_utc=now_utc, user_id=user_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/reminders/upcoming", response_model=list[ReminderResponse])
def list_upcoming_reminders(
    now_utc: str | None = Query(default=None),
    user_id: int = Depends(get_required_user_id),
) -> list[ReminderResponse]:
    """Retrieve pending reminders scheduled in the future (UTC)."""
    try:
        return reminder_service.list_reminders(
            filter_type="upcoming", now_utc=now_utc, user_id=user_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/reminders/overdue", response_model=list[ReminderResponse])
def list_overdue_reminders(
    now_utc: str | None = Query(default=None),
    user_id: int = Depends(get_required_user_id),
) -> list[ReminderResponse]:
    """Retrieve pending reminders whose scheduled UTC time has passed."""
    try:
        return reminder_service.list_reminders(
            filter_type="overdue", now_utc=now_utc, user_id=user_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/reminders/due", response_model=list[ReminderResponse])
def list_due_reminders(
    now_utc: str | None = Query(default=None),
    user_id: int = Depends(get_required_user_id),
) -> list[ReminderResponse]:
    """Retrieve pending reminders due for notification."""
    try:
        return reminder_service.list_due_reminders(now_utc=now_utc, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/reminders/{reminder_id}", response_model=ReminderResponse)
def get_reminder(
    reminder_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> ReminderResponse:
    """Retrieve a single reminder by ID."""
    reminder = reminder_service.get_reminder(reminder_id, user_id=user_id)
    if reminder is None:
        raise HTTPException(
            status_code=404, detail=f"Reminder {reminder_id} not found."
        )
    return reminder


@app.patch("/api/reminders/{reminder_id}", response_model=ReminderResponse)
def update_reminder(
    payload: ReminderUpdate,
    reminder_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> ReminderResponse:
    """Update an existing reminder."""
    try:
        reminder = reminder_service.update_reminder(reminder_id, payload, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if reminder is None:
        raise HTTPException(
            status_code=404, detail=f"Reminder {reminder_id} not found."
        )
    return reminder


@app.post("/api/reminders/{reminder_id}/complete", response_model=ReminderResponse)
def complete_reminder(
    reminder_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> ReminderResponse:
    """Mark a reminder as completed."""
    reminder = reminder_service.complete_reminder(reminder_id, user_id=user_id)
    if reminder is None:
        raise HTTPException(
            status_code=404, detail=f"Reminder {reminder_id} not found."
        )
    return reminder


@app.post("/api/reminders/{reminder_id}/dismiss", response_model=ReminderResponse)
def dismiss_reminder(
    reminder_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> ReminderResponse:
    """Dismiss a reminder without deleting its history."""
    reminder = reminder_service.dismiss_reminder(reminder_id, user_id=user_id)
    if reminder is None:
        raise HTTPException(
            status_code=404, detail=f"Reminder {reminder_id} not found."
        )
    return reminder


@app.delete("/api/reminders/{reminder_id}")
def delete_reminder(
    reminder_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> dict[str, object]:
    """Delete a reminder by ID."""
    deleted = reminder_service.delete_reminder(reminder_id, user_id=user_id)
    if not deleted:
        raise HTTPException(
            status_code=404, detail=f"Reminder {reminder_id} not found."
        )
    return {"status": "deleted", "id": reminder_id}


@app.get("/api/languages", response_model=list[LanguageCapability])
def list_languages() -> list[LanguageCapability]:
    """Return provider-verified language capabilities for STT, TTS, and text execution."""
    return language_registry.list_language_capabilities()


@app.post("/api/voice/transcribe", response_model=VoiceTranscribeResponse)
def transcribe_voice(payload: VoiceTranscribeRequest) -> VoiceTranscribeResponse:
    """Transcribe speech audio with Saaras v4 (supports auto-detect and code-mixing)."""
    try:
        audio_bytes = base64.b64decode(payload.audio_base64, validate=True)
    except Exception as exc:
        raise HTTPException(
            status_code=422, detail="audio_base64 must be valid base64."
        ) from exc

    try:
        return voice_service.transcribe_audio(
            audio_bytes=audio_bytes,
            filename=payload.filename,
            language_code=payload.language_code,
            mode=payload.mode,
        )
    except VoiceUnsupportedLanguageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SarvamConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc





@app.post("/api/voice/synthesize", response_model=VoiceSynthesizeResponse)
def synthesize_voice(payload: VoiceSynthesizeRequest) -> VoiceSynthesizeResponse:
    """Synthesize speech audio with Bulbul v4 Flash for verified languages."""
    try:
        return voice_service.synthesize_speech(
            text=payload.text,
            language_code=payload.language_code,
            speaker=payload.speaker,
        )
    except VoiceUnsupportedLanguageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SarvamConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc



@app.post(
    "/api/memories",
    response_model=MemoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_memory(
    payload: MemoryCreate,
    user_id: int = Depends(get_required_user_id),
) -> MemoryResponse:
    """Save a user-approved personal memory (rejects secrets/credentials)."""
    try:
        return memory_service.create_memory(payload, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/memories", response_model=list[MemoryResponse])
def list_memories(
    memory_type: MemoryType | None = Query(default=None),
    memory_status: str = Query(default="active", alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    user_id: int = Depends(get_required_user_id),
) -> list[MemoryResponse]:
    """List saved personal memories."""
    return memory_service.list_memories(
        memory_type=memory_type, status=memory_status, limit=limit, user_id=user_id
    )


@app.post("/api/memories/search", response_model=list[MemoryResponse])
def search_memories(
    payload: MemorySearchRequest,
    user_id: int = Depends(get_required_user_id),
) -> list[MemoryResponse]:
    """Retrieve bounded relevant active memories for a query."""
    return memory_service.search_memories(
        payload.query, limit=payload.limit, user_id=user_id
    )


@app.get("/api/memories/{memory_id}", response_model=MemoryResponse)
def get_memory(
    memory_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> MemoryResponse:
    """Retrieve a single memory by ID."""
    mem = memory_service.get_memory(memory_id, user_id=user_id)
    if mem is None:
        raise HTTPException(status_code=404, detail=f"Memory {memory_id} not found.")
    return mem


@app.patch("/api/memories/{memory_id}", response_model=MemoryResponse)
def update_memory(
    payload: MemoryUpdate,
    memory_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> MemoryResponse:
    """Edit or archive an existing memory."""
    try:
        mem = memory_service.update_memory(memory_id, payload, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if mem is None:
        raise HTTPException(status_code=404, detail=f"Memory {memory_id} not found.")
    return mem


@app.delete("/api/memories/{memory_id}")
def delete_memory(
    memory_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> dict[str, object]:
    """Delete a memory by ID."""
    deleted = memory_service.delete_memory(memory_id, user_id=user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Memory {memory_id} not found.")
    return {"status": "deleted", "id": memory_id}


@app.post("/api/memories/capture", response_model=MemoryCaptureResult)
def capture_conversational_memory(
    payload: MemoryCaptureRequest,
    user_id: int = Depends(get_required_user_id),
) -> MemoryCaptureResult:
    """Evaluate a user instruction for explicit, edit, delete, or inferred memory capture."""
    return memory_service.process_conversational_memory(
        payload.instruction, language=payload.language, user_id=user_id
    )


@app.post("/api/memories/capture/confirm", response_model=MemoryCaptureResult)
def confirm_conversational_memory(
    payload: MemoryCaptureConfirmRequest,
    user_id: int = Depends(get_required_user_id),
) -> MemoryCaptureResult:
    """Save or decline an inferred memory suggestion after user confirmation."""
    try:
        return memory_service.confirm_memory_suggestion(payload, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/agent/briefing", response_model=DailyBriefingResponse)
def get_daily_briefing(
    local_now: str | None = Query(default=None),
    language: str | None = Query(default=None),
    user_id: int = Depends(get_required_user_id),
) -> DailyBriefingResponse:
    """Return an on-demand, source-referenced personal daily briefing."""
    try:
        return proactive_service.generate_daily_briefing(
            local_now=local_now, language=language, user_id=user_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/agent/insights", response_model=list[ProactiveInsight])
def get_proactive_insights(
    local_now: str | None = Query(default=None),
    user_id: int = Depends(get_required_user_id),
) -> list[ProactiveInsight]:
    """Return deterministic, reviewable proactive insights."""
    try:
        return proactive_service.generate_insights(local_now=local_now, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/agent/insights/{insight_id}/dismiss")
def dismiss_proactive_insight(
    insight_id: str = Path(..., min_length=1),
    user_id: int = Depends(get_required_user_id),
) -> dict[str, str]:
    """Dismiss a proactive insight so it does not reappear."""
    try:
        return proactive_service.dismiss_insight(insight_id, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/agent/proactive/settings", response_model=ProactiveSettingsResponse)
def get_proactive_settings(
    user_id: int = Depends(get_required_user_id),
) -> ProactiveSettingsResponse:
    """Retrieve user-controlled proactive assistant settings."""
    return proactive_service.get_settings(user_id=user_id)


@app.patch("/api/agent/proactive/settings", response_model=ProactiveSettingsResponse)
def update_proactive_settings(
    payload: ProactiveSettingsUpdate,
    user_id: int = Depends(get_required_user_id),
) -> ProactiveSettingsResponse:
    """Update user-controlled proactive assistant settings."""
    return proactive_service.update_settings(payload, user_id=user_id)


@app.post("/api/goals/plan", response_model=GoalBreakdownResponse)
def plan_goal(
    payload: GoalPlanRequest,
    user_id: int = Depends(get_required_user_id),
) -> GoalBreakdownResponse:
    """Generate a structured goal breakdown without persisting or executing."""
    try:
        return goal_service.plan_goal(payload.instruction, user_id=user_id)
    except SarvamConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc




@app.post("/api/goals", response_model=GoalResponse, status_code=status.HTTP_201_CREATED)
def create_goal(
    payload: GoalCreate,
    user_id: int = Depends(get_required_user_id),
) -> GoalResponse:
    """Persist an approved goal and its ordered milestone steps."""
    try:
        return goal_service.create_goal(payload, user_id=user_id)
    except ValueError as exc:
        msg = str(exc)
        code = 404 if "not found" in msg.lower() else 422
        raise HTTPException(status_code=code, detail=msg) from exc


@app.get("/api/goals", response_model=list[GoalResponse])
def list_goals(user_id: int = Depends(get_required_user_id)) -> list[GoalResponse]:
    """List persisted goals with deterministic progress."""
    return goal_service.list_goals(user_id=user_id)


@app.get("/api/goals/follow-through", response_model=FollowThroughReport)
def get_goals_follow_through(
    local_now: str | None = Query(default=None),
    user_id: int = Depends(get_required_user_id),
) -> FollowThroughReport:
    """Return deterministic follow-through alerts across active goals."""
    try:
        return goal_service.analyze_follow_through(local_now=local_now, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/goals/{goal_id}", response_model=GoalResponse)
def get_goal(
    goal_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> GoalResponse:
    """Retrieve a persisted goal by ID."""
    goal = goal_service.get_goal(goal_id, user_id=user_id)
    if goal is None:
        raise HTTPException(status_code=404, detail=f"Goal {goal_id} not found.")
    return goal


@app.patch("/api/goals/{goal_id}/status", response_model=GoalResponse)
def update_goal_status(
    payload: GoalStatusUpdate,
    goal_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> GoalResponse:
    """Pause, resume, cancel, or complete a goal (blocks completion if steps remain)."""
    try:
        goal = goal_service.update_goal_status(goal_id, payload, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if goal is None:
        raise HTTPException(status_code=404, detail=f"Goal {goal_id} not found.")
    return goal


@app.patch("/api/goals/{goal_id}/steps/{step_id}", response_model=GoalResponse)
def update_goal_step(
    payload: GoalStepUpdate,
    goal_id: int = Path(..., gt=0),
    step_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> GoalResponse:
    """Update a goal step's status or linked task/workflow."""
    try:
        goal = goal_service.update_goal_step(goal_id, step_id, payload, user_id=user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        msg = str(exc)
        code = 404 if "not found" in msg.lower() else 422
        raise HTTPException(status_code=code, detail=msg) from exc
    if goal is None:
        raise HTTPException(status_code=404, detail=f"Goal {goal_id} not found.")
    return goal


@app.post("/api/goals/{goal_id}/steps/{step_id}/execute", response_model=GoalResponse)
def execute_goal_step(
    payload: GoalStepExecuteRequest,
    goal_id: int = Path(..., gt=0),
    step_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> GoalResponse:
    """Execute an approved goal step via the Unified AI Execution Engine."""
    try:
        return goal_service.execute_goal_step_via_workflow(
            goal_id, step_id, payload.approved, local_now=payload.local_now, user_id=user_id
        )
    except ValueError as exc:
        msg = str(exc)
        code = 404 if "not found" in msg.lower() else 422
        raise HTTPException(status_code=code, detail=msg) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SarvamConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# =========================================================
# Mission Mode Endpoints (Flagship)
# =========================================================
@app.post("/api/missions/plan", response_model=MissionPlanResponse)
def plan_mission_endpoint(
    payload: MissionPlanRequest,
    user_id: int = Depends(get_required_user_id),
) -> MissionPlanResponse:
    """Interpret an objective into an editable multi-step mission plan."""
    try:
        return mission_service.plan_mission(payload, user_id=user_id)
    except ToolNotRegisteredError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SarvamConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SarvamUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post(
    "/api/missions",
    response_model=MissionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_mission_endpoint(
    payload: MissionCreateRequest,
    user_id: int = Depends(get_required_user_id),
) -> MissionResponse:
    """Persist a mission and optionally start execution."""
    try:
        return mission_service.create_mission(payload, user_id=user_id)
    except ToolNotRegisteredError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/missions", response_model=list[MissionResponse])
def list_missions_endpoint(
    user_id: int = Depends(get_required_user_id),
) -> list[MissionResponse]:
    """List persisted missions ordered newest first."""
    return mission_service.list_missions(user_id=user_id)


@app.get("/api/missions/{mission_id}", response_model=MissionResponse)
def get_mission_endpoint(
    mission_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> MissionResponse:
    """Retrieve a mission with live synchronized step states and linked resources."""
    mission = mission_service.get_mission(mission_id, user_id=user_id)
    if mission is None:
        raise HTTPException(status_code=404, detail=f"Mission {mission_id} not found.")
    return mission


@app.patch(
    "/api/missions/{mission_id}/steps/{step_id}", response_model=MissionResponse
)
def update_mission_step_endpoint(
    payload: MissionStepUpdate,
    mission_id: int = Path(..., gt=0),
    step_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> MissionResponse:
    """Edit a draft mission step before execution."""
    try:
        mission = mission_service.update_draft_step(
            mission_id, step_id, payload, user_id=user_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if mission is None:
        raise HTTPException(status_code=404, detail=f"Mission {mission_id} not found.")
    return mission


@app.post("/api/missions/{mission_id}/start", response_model=MissionResponse)
def start_mission_endpoint(
    mission_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> MissionResponse:
    """Start executing a draft mission via the Unified AI Execution Engine."""
    try:
        return mission_service.start_mission(mission_id, user_id=user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post(
    "/api/missions/{mission_id}/steps/{step_id}/approve",
    response_model=MissionResponse,
)
def approve_mission_step_endpoint(
    payload: MissionApproveStepRequest,
    mission_id: int = Path(..., gt=0),
    step_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> MissionResponse:
    """Explicitly approve and execute a mission step."""
    try:
        return mission_service.approve_mission_step(
            mission_id, step_id, payload, user_id=user_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post(
    "/api/missions/{mission_id}/steps/{step_id}/retry",
    response_model=MissionResponse,
)
def retry_mission_step_endpoint(
    mission_id: int = Path(..., gt=0),
    step_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> MissionResponse:
    """Safely retry an eligible failed mission step."""
    try:
        return mission_service.retry_mission_step(mission_id, step_id, user_id=user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/missions/{mission_id}/pause", response_model=MissionResponse)
def pause_mission_endpoint(
    mission_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> MissionResponse:
    try:
        mission = mission_service.pause_mission(mission_id, user_id=user_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if mission is None:
        raise HTTPException(status_code=404, detail=f"Mission {mission_id} not found.")
    return mission


@app.post("/api/missions/{mission_id}/resume", response_model=MissionResponse)
def resume_mission_endpoint(
    mission_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> MissionResponse:
    try:
        mission = mission_service.resume_mission(mission_id, user_id=user_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if mission is None:
        raise HTTPException(status_code=404, detail=f"Mission {mission_id} not found.")
    return mission


@app.post("/api/missions/{mission_id}/cancel", response_model=MissionResponse)
def cancel_mission_endpoint(
    mission_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> MissionResponse:
    try:
        mission = mission_service.cancel_mission(mission_id, user_id=user_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if mission is None:
        raise HTTPException(status_code=404, detail=f"Mission {mission_id} not found.")
    return mission


@app.delete("/api/missions/{mission_id}")
def delete_mission_endpoint(
    mission_id: int = Path(..., gt=0),
    user_id: int = Depends(get_required_user_id),
) -> dict[str, Any]:
    if not mission_service.delete_mission(mission_id, user_id=user_id):
        raise HTTPException(status_code=404, detail=f"Mission {mission_id} not found.")
    return {"status": "deleted", "mission_id": mission_id}


# =========================================================
# Production Frontend Static Serving & SPA Fallback
# =========================================================
_FRONTEND_DIST_DIR = (
    FsPath(__file__).resolve().parents[2] / "frontend" / "dist"
).resolve()
_FRONTEND_ASSETS_DIR = _FRONTEND_DIST_DIR / "assets"

if _FRONTEND_ASSETS_DIR.is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=str(_FRONTEND_ASSETS_DIR)),
        name="frontend-assets",
    )


_SENSITIVE_SUFFIXES = frozenset(
    {
        ".env",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".py",
        ".pyc",
        ".pyo",
        ".pyd",
        ".bak",
        ".backup",
        ".old",
        ".orig",
        ".swp",
        ".swo",
        ".tmp",
        ".temp",
        ".sql",
        ".log",
        ".key",
        ".pem",
        ".crt",
        ".cer",
        ".p12",
        ".pfx",
        ".sh",
        ".bash",
        ".zsh",
        ".ps1",
        ".bat",
        ".cmd",
    }
)
_SENSITIVE_COMPOUND_ENDINGS = (
    ".db-wal",
    ".db-shm",
    ".db-journal",
    ".sqlite-wal",
    ".sqlite-shm",
    ".sqlite-journal",
    "~",
)
_BLOCKED_ROOT_SEGMENTS = frozenset(
    {"backend", "frontend", "node_modules", "__pycache__", "tests"}
)


def _is_blocked_spa_path(raw_path: str, full_path: str) -> bool:
    """Return True if the request targets a hidden, traversal, or sensitive path."""
    candidates: list[str] = []
    for initial in (raw_path.split("?", 1)[0], full_path):
        current = initial
        for _ in range(3):
            if current not in candidates:
                candidates.append(current)
            decoded = unquote(current)
            if decoded == current:
                break
            current = decoded
        if current not in candidates:
            candidates.append(current)

    for candidate in candidates:
        if "\x00" in candidate or "\\" in candidate:
            return True
        stripped = candidate.lstrip("/")
        if not stripped:
            continue
        segments = [seg for seg in stripped.split("/") if seg != ""]
        if not segments:
            continue
        if segments[0].lower() in _BLOCKED_ROOT_SEGMENTS:
            return True
        for seg in segments:
            seg_lower = seg.lower()
            if seg == ".." or seg.startswith("."):
                return True
            if seg_lower.endswith(_SENSITIVE_COMPOUND_ENDINGS):
                return True
            if any(suffix.lower() in _SENSITIVE_SUFFIXES for suffix in PurePosixPath(seg).suffixes):
                return True
    return False


@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa_frontend(request: Request, full_path: str) -> FileResponse:
    """Serve built frontend static files and SPA routes without exposing backend files."""
    if full_path.startswith("api/") or full_path == "api" or full_path == "health":
        raise HTTPException(status_code=404, detail="Not found.")
    if not _enable_api_docs and full_path in {"docs", "redoc", "openapi.json"}:
        raise HTTPException(status_code=404, detail="Not found.")

    raw_path = request.scope.get("raw_path", b"").decode("latin-1", errors="ignore")
    if _is_blocked_spa_path(raw_path, full_path):
        raise HTTPException(status_code=404, detail="Not found.")

    index_file = _FRONTEND_DIST_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(
            status_code=404,
            detail="Frontend production build not found. Run 'npm --prefix frontend run build'.",
        )

    if full_path:
        candidate = (_FRONTEND_DIST_DIR / full_path).resolve()
        if (
            candidate.is_file()
            and _FRONTEND_DIST_DIR in candidate.parents
            and not any(part.startswith(".") for part in candidate.relative_to(_FRONTEND_DIST_DIR).parts)
            and candidate.suffix.lower() not in _SENSITIVE_SUFFIXES
        ):
            return FileResponse(str(candidate))

    return FileResponse(str(index_file))
