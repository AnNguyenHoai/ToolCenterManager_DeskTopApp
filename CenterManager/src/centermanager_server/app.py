"""FastAPI application factory and authentication API."""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from math import ceil
from typing import AsyncIterator, Deque
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from centermanager.core.clock import set_clock, zoned_clock
from centermanager.core.current_user import CurrentUserContext, get_current_user
from centermanager.core.semver import semantic_version
from centermanager.core.stored_files import (
    FileTooLargeError,
    StorageFullError,
    StoredFileNotFoundError,
    UploadConflictError,
)
from centermanager.models.user import User
from centermanager.services.permission_service import AuthenticationError
from centermanager.wire import (
    WireDecodeError,
    decode as wire_decode,
    encode as wire_encode,
    encode_exception as wire_encode_exception,
)
from centermanager_server.rpc.arguments import (
    bind_arguments,
    check_allowed_values,
    check_arguments,
    check_based_on,
    is_argument_error,
)
from centermanager_server.rpc.events import collect_events
from centermanager_server.rpc.privacy import limited_attributes
from centermanager_server.rpc.registry import RPCRegistry, Requires
from centermanager_server.auth.tokens import InvalidToken, verify_access_token_session
from centermanager_server.changes import (
    ChangeLog,
    keep_change_requests_out_of_the_access_log,
    notice_stored_rows,
)
from centermanager_server.client_address import client_address
from centermanager_server.composition import build_auth_services
from centermanager_server.db import create_database_engine, create_session_factory
from centermanager_server.files.exports import add_export_routes
from centermanager_server.files.routes import add_file_routes
from centermanager_server.files.storage import FileStorage
from centermanager_server.row_versions import edit_based_on
from centermanager_server.settings import Settings

logger = logging.getLogger(__name__)

_BEARER = HTTPBearer(auto_error=False)
_ACCESS_TOKEN_SECONDS = 15 * 60
_MAX_RPC_BODY_BYTES = 1024 * 1024
_MAX_RPC_JSON_DEPTH = 64
# What one page of the desktop app reads at most, with room to spare (D-030).
_MAX_BATCH_CALLS = 12




class StatedVersion(BaseModel):
    """A row the client's form shows, as it was when the form was filled."""

    model_config = ConfigDict(extra="forbid")

    type: str = Field(min_length=1, max_length=64)
    id: StrictInt
    updated_at: datetime


class RPCRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: str = Field(
        min_length=1, max_length=128, pattern=r"^[A-Za-z][A-Za-z0-9_]{0,127}$"
    )
    method: str = Field(
        min_length=1, max_length=128, pattern=r"^[A-Za-z][A-Za-z0-9_]{0,127}$"
    )
    # Positional args are wire-encoded as a tuple marker by the client.
    args: object = Field(default_factory=list)
    kwargs: object = Field(default_factory=dict)
    # The rows an edit is based on (D-017); absent from older clients, then unchecked.
    based_on: list[StatedVersion] | None = Field(default=None, max_length=1000)
    request_id: str | None = Field(
        default=None, max_length=128, pattern=r"^[A-Za-z0-9._:-]{1,128}$"
    )


class RPCBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    calls: list[RPCRequest] = Field(min_length=1, max_length=_MAX_BATCH_CALLS)


def _rpc_json_depth_is_valid(
    value: object, max_depth: int = _MAX_RPC_JSON_DEPTH
) -> bool:
    pending = [(value, 1)]
    while pending:
        current, depth = pending.pop()
        if depth > max_depth:
            return False
        if isinstance(current, dict):
            pending.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            pending.extend((item, depth + 1) for item in current)
    return True


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


class _RefusedBody(Exception):
    """A request body that is not looked at any further."""

    def __init__(self, status_code: int, error_type: str) -> None:
        super().__init__(error_type)
        self.status_code = status_code
        self.error_type = error_type


async def _read_rpc_body(request: Request) -> object:
    """Read the JSON of an RPC request within the limits on size and depth."""
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            declared = int(content_length)
        except ValueError:
            raise _RefusedBody(422, "INVALID_RPC_REQUEST") from None
        if declared > _MAX_RPC_BODY_BYTES:
            raise _RefusedBody(413, "PAYLOAD_TOO_LARGE")

    chunks: list[bytes] = []
    body_size = 0
    async for chunk in request.stream():
        body_size += len(chunk)
        if body_size > _MAX_RPC_BODY_BYTES:
            raise _RefusedBody(413, "PAYLOAD_TOO_LARGE")
        chunks.append(chunk)

    try:
        payload = json.loads(b"".join(chunks), parse_constant=_reject_json_constant)
        if not _rpc_json_depth_is_valid(payload):
            raise _RefusedBody(422, "INVALID_RPC_REQUEST")
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
        raise _RefusedBody(422, "INVALID_RPC_REQUEST") from None
    return payload


def _rpc_refusal(status_code: int, error_type: str, request_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"type": error_type}, "request_id": request_id},
    )


def _rpc_error_status(exc: Exception) -> int | None:
    # Import service exception classes only when an RPC actually fails. Keeping
    # these imports lazy preserves TECH-103a's headless app-import boundary.
    from centermanager.services.permission_service import (
        PermissionDeniedError,
        UserNotFoundError,
    )
    from centermanager.services.exceptions import (
        ConcurrentModificationError,
        StudentAlreadyDeletedError,
        StudentNotDeletedError,
        StudentNotFoundError,
        StudentServiceError,
        StudentValidationError,
    )
    from centermanager.services.parent_service import (
        ParentNotFoundError,
        ParentValidationError,
    )
    from centermanager.services.assessment_service import (
        AssessmentNotFoundError,
        AssessmentServiceError,
        AssessmentValidationError,
    )
    from centermanager.services.class_service import ClassNotFoundError, ClassValidationError
    from centermanager.services.enrollment_service import (
        EnrollmentError,
        EnrollmentNotFoundError,
        EnrollmentValidationError,
    )
    from centermanager.services.enrollment_transfer_service import (
        EnrollmentTransferError,
        EnrollmentTransferValidationError,
    )
    from centermanager.services.enrollment_reconciliation_service import (
        EnrollmentReconciliationError,
        EnrollmentReconciliationValidationError,
    )
    from centermanager.services.expense_service import (
        ExpenseNotFoundError,
        ExpenseValidationError,
    )
    from centermanager.services.finance_attachment_service import (
        FinanceAttachmentError,
        FinanceAttachmentValidationError,
    )
    from centermanager.services.finance_csv_vouchers import VoucherExportError
    from centermanager.services.income_service import (
        IncomeNotFoundError,
        IncomeServiceError,
        IncomeValidationError,
    )
    from centermanager.services.session_note_service import (
        SessionNoteNotFoundError,
        SessionNoteServiceError,
        SessionNoteValidationError,
    )
    from centermanager.services.session_service import (
        SessionNotFoundError,
        SessionServiceError,
        SessionValidationError,
    )
    from centermanager.services.employee_admin_management_service import (
        EmployeeAdminManagementAccessDeniedError,
        EmployeeAdminManagementValidationError,
    )
    from centermanager.services.employee_schedule_service import (
        EmployeeScheduleAccessDeniedError,
        EmployeeScheduleValidationError,
    )
    from centermanager.services.employee_service import (
        EmployeeAccessDeniedError,
        EmployeeNotFoundError,
        EmployeeValidationError,
    )
    from centermanager.services.employee_work_registration_service import (
        EmployeeWorkRegistrationAccessDeniedError,
        EmployeeWorkRegistrationValidationError,
    )
    from centermanager.services.employee_working_time_service import (
        EmployeeWorkingTimeAccessDeniedError,
        EmployeeWorkingTimeValidationError,
    )
    from centermanager.services.teacher_service import (
        TeacherNotFoundError,
        TeacherServiceError,
        TeacherValidationError,
    )
    from centermanager.services.tuition_accrual_service import TuitionAccrualError
    from centermanager.services.tuition_adjustment_service import (
        TuitionAdjustmentError,
        TuitionAdjustmentValidationError,
    )
    from centermanager.services.tuition_detail_service import TuitionDetailNotFoundError
    from centermanager.services.wallet_transfer_service import (
        WalletTransferNotFoundError,
        WalletTransferValidationError,
    )

    if isinstance(
        exc,
        (
            PermissionDeniedError,
            EmployeeAccessDeniedError,
            EmployeeAdminManagementAccessDeniedError,
            EmployeeScheduleAccessDeniedError,
            EmployeeWorkRegistrationAccessDeniedError,
            EmployeeWorkingTimeAccessDeniedError,
        ),
    ):
        return 403
    if isinstance(exc, FileTooLargeError):
        return 413
    if isinstance(exc, StorageFullError):
        return 507
    if isinstance(exc, VoucherExportError):
        return 409
    if isinstance(
        exc,
        (
            StoredFileNotFoundError,
            StudentNotFoundError,
            ParentNotFoundError,
            AssessmentNotFoundError,
            ClassNotFoundError,
            SessionNotFoundError,
            EnrollmentNotFoundError,
            SessionNoteNotFoundError,
            TeacherNotFoundError,
            EmployeeNotFoundError,
            IncomeNotFoundError,
            ExpenseNotFoundError,
            WalletTransferNotFoundError,
            TuitionDetailNotFoundError,
            UserNotFoundError,
        ),
    ):
        return 404
    if isinstance(
        exc,
        (
            StudentValidationError,
            ParentValidationError,
            AssessmentValidationError,
            ClassValidationError,
            SessionValidationError,
            EnrollmentValidationError,
            EnrollmentTransferValidationError,
            EnrollmentReconciliationValidationError,
            SessionNoteValidationError,
            TuitionAdjustmentValidationError,
            TeacherValidationError,
            EmployeeValidationError,
            EmployeeAdminManagementValidationError,
            EmployeeScheduleValidationError,
            EmployeeWorkRegistrationValidationError,
            EmployeeWorkingTimeValidationError,
            IncomeValidationError,
            ExpenseValidationError,
            WalletTransferValidationError,
            FinanceAttachmentValidationError,
            ValueError,
            TypeError,
        ),
    ):
        return 422
    if isinstance(
        exc,
        (
            ConcurrentModificationError,
            StudentAlreadyDeletedError,
            StudentNotDeletedError,
            StudentServiceError,
            AssessmentServiceError,
            SessionServiceError,
            EnrollmentError,
            EnrollmentTransferError,
            EnrollmentReconciliationError,
            SessionNoteServiceError,
            TuitionAdjustmentError,
            TuitionAccrualError,
            TeacherServiceError,
            IncomeServiceError,
            FinanceAttachmentError,
            UploadConflictError,
        ),
    ):
        return 409
    return None


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=1024)
    client_version: str = Field(min_length=1, max_length=32)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=256)


class LogoutRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=256)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


class LoginRateLimiter:
    """Thread-safe, process-local sliding-window login limiter for one worker."""

    def __init__(self, window_seconds: float = 60.0) -> None:
        self._window = window_seconds
        self._lock = threading.Lock()
        self._by_ip: dict[str, Deque[float]] = {}
        self._by_username: dict[str, Deque[float]] = {}

    def check_and_record(self, ip: str, username: str) -> int | None:
        now = time.monotonic()
        user_key = username.casefold()
        with self._lock:
            ip_events = self._prune(self._by_ip.setdefault(ip, deque()), now)
            user_events = self._prune(
                self._by_username.setdefault(user_key, deque()), now
            )
            retry_at: float | None = None
            if len(ip_events) >= 10:
                retry_at = ip_events[0] + self._window
            if len(user_events) >= 5:
                user_retry_at = user_events[0] + self._window
                retry_at = max(retry_at or user_retry_at, user_retry_at)
            if retry_at is not None:
                return max(1, ceil(retry_at - now))
            ip_events.append(now)
            user_events.append(now)
            self._trim_empty(now)
            return None

    def _prune(self, events: Deque[float], now: float) -> Deque[float]:
        cutoff = now - self._window
        while events and events[0] <= cutoff:
            events.popleft()
        return events

    def _trim_empty(self, now: float) -> None:
        # Bound stale keys without adding a background task.
        if len(self._by_ip) + len(self._by_username) < 2048:
            return
        for mapping in (self._by_ip, self._by_username):
            stale = [
                key for key, events in mapping.items()
                if not events or now - events[-1] > self._window
            ]
            for key in stale:
                mapping.pop(key, None)


def _version_is_older(client_version: str, minimum: str) -> bool:
    try:
        return semantic_version(client_version) < semantic_version(minimum)
    except (AttributeError, ValueError):
        return True


def _unauthorized(detail: str = "Authentication required.") -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content={"detail": detail},
        headers={"WWW-Authenticate": "Bearer"},
    )


def _unauthorized_exception(detail: str = "Authentication required.") -> HTTPException:
    return HTTPException(
        status_code=401,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _user_payload(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "full_name": user.full_name,
        "role": user.role.name if user.role is not None else None,
    }


def _signed_in_user_payload(user: User) -> dict:
    """What the desktop needs to rebuild its current user; never credentials."""
    role = user.role
    return {
        "user": {
            **_user_payload(user),
            "email": user.email,
            "phone": user.phone,
            "is_active": user.is_active,
            "role_id": user.role_id,
            "force_password_change": user.force_password_change,
            "last_login": wire_encode(user.last_login),
        },
        "role": None if role is None else {
            "id": role.id,
            "name": role.name,
            "display_name": role.display_name,
            "description": role.description,
            "is_system": role.is_system,
            "permissions": [
                {
                    "id": permission.id,
                    "name": permission.name,
                    "description": permission.description,
                    "category": permission.category,
                }
                for permission in sorted(role.permissions, key=lambda item: item.name)
            ],
        },
    }


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build API routes and PostgreSQL-backed authentication services."""
    config = settings or Settings()
    # One server process serves one center, so its clock is process-wide.
    set_clock(zoned_clock(ZoneInfo(config.timezone)))
    engine = create_database_engine(config.database_url.get_secret_value())
    session_factory = create_session_factory(engine)
    permission_service, session_service = build_auth_services(session_factory, config)
    from centermanager_server.composition import build_rpc_services

    file_storage = FileStorage(config.files_dir)
    services = build_rpc_services(
        session_factory, permission_service, timezone=config.timezone,
        attachments_root=file_storage.attachments_root,
        backup_status_dir=config.backup_status_dir,
    )
    rpc_registry = RPCRegistry(services)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="CenterManager Server",
        lifespan=lifespan,
        docs_url="/docs" if config.api_docs else None,
        redoc_url="/redoc" if config.api_docs else None,
        openapi_url="/openapi.json" if config.api_docs else None,
    )
    app.state.settings = config
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.permission_service = permission_service
    app.state.session_service = session_service
    app.state.rpc_registry = rpc_registry
    app.state.login_rate_limiter = LoginRateLimiter()
    app.state.change_log = change_log = ChangeLog()
    keep_change_requests_out_of_the_access_log()

    async def current_user(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Depends(_BEARER),
    ):
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise _unauthorized_exception()
        try:
            user_id, family_id = verify_access_token_session(credentials.credentials, config)
        except InvalidToken:
            raise _unauthorized_exception("Invalid or expired access token.")
        user, family_active = await run_in_threadpool(
            lambda: (
                permission_service.get_user(user_id),
                session_service.is_family_active(user_id, family_id),
            )
        )
        if user is None or not user.is_active or not family_active:
            raise _unauthorized_exception("Invalid or expired access token.")
        request.state.session_id = family_id
        with CurrentUserContext(user):
            yield user


    @app.get("/api/v1/rpc/manifest")
    def rpc_manifest(user: User = Depends(current_user)) -> dict:
        methods = list(rpc_registry.manifest(user, permission_service))
        return {
            "methods": methods,
            # Lets the client avoid resending a write whose outcome is unknown.
            "access": {
                name: "write" if rpc_registry.is_write(*name.split(".")) else "read"
                for name in methods
            },
            # How many reads one request may carry; absent from older servers.
            "batch_limit": _MAX_BATCH_CALLS,
        }

    async def answer_call(
        payload: RPCRequest, request: Request, user: User, request_id: str
    ) -> tuple[int, dict]:
        """Run one call and write its log line; the same for one call and for a batch."""
        started = time.perf_counter()
        outcome = "invalid_request"
        request_id = payload.request_id or request_id
        service_method = f"{payload.service}.{payload.method}"
        try:
            method = rpc_registry.resolve(payload.service, payload.method)
            if method is None:
                outcome = "not_allowed"
                return 403, {"error": {"type": "RPC_NOT_ALLOWED"}, "request_id": request_id}

            try:
                args = wire_decode(payload.args)
                kwargs = wire_decode(payload.kwargs)
                if isinstance(args, tuple):
                    args = list(args)
                if not isinstance(args, list) or not isinstance(kwargs, dict):
                    raise WireDecodeError("RPC args and kwargs must decode to a positional sequence and object.")
            except WireDecodeError:
                outcome = "invalid_arguments"
                return 422, {"error": {"type": "INVALID_ARGUMENTS"}, "request_id": request_id}

            policy = rpc_registry.policy_for(payload.service, payload.method)
            edited_table = rpc_registry.edited_table(payload.service, payload.method)

            def invoke_service():
                with CurrentUserContext(user):
                    if isinstance(policy, Requires):
                        for capability in policy.capabilities:
                            permission_service.require_permission(capability.value)
                    supplied = bind_arguments(method, args, kwargs)
                    check_arguments(supplied)
                    if isinstance(policy, Requires):
                        for parameter, capability in policy.when_given:
                            if parameter in supplied:
                                permission_service.require_permission(capability.value)
                        check_allowed_values(supplied, policy.allowed_values)
                    limited = limited_attributes(policy, permission_service)
                    versions = check_based_on(payload.based_on, edited_table)
                    with notice_stored_rows() as stored:
                        try:
                            with (
                                collect_events() as published,
                                edit_based_on(
                                    session_factory, edited_table, versions,
                                    is_rule_error=lambda exc: (
                                        _rpc_error_status(exc) in {409, 422}
                                    ),
                                ),
                            ):
                                value = method(*args, **kwargs)
                        finally:
                            # What is saved now stays saved, whatever happens to the rest
                            # of the call, to the answer or to the connection.
                            if policy.writes and stored.anything:
                                change_log.record(
                                    rpc_registry.changed_areas(payload.service, payload.method),
                                    request.state.session_id,
                                )
                    return value, published, limited

            try:
                value, published, limited = await run_in_threadpool(invoke_service)
            except Exception as exc:
                if is_argument_error(exc):
                    # The database message can quote the value, so it is not sent.
                    outcome = "invalid_arguments"
                    return 422, {"error": {"type": "INVALID_ARGUMENTS"}, "request_id": request_id}
                status_code = _rpc_error_status(exc)
                if status_code is None:
                    logger.exception(
                        "RPC execution failed user_id=%s method=%s request_id=%s",
                        user.id, service_method, request_id,
                    )
                    outcome = "internal_error"
                    return 500, {"error": {"type": "INTERNAL_ERROR"}, "request_id": request_id}
                outcome = f"error_{status_code}"
                return status_code, {"error": wire_encode_exception(exc), "request_id": request_id}

            try:
                encoded = wire_encode(value, limited=limited)
            except Exception:
                logger.exception(
                    "RPC result encoding failed user_id=%s method=%s request_id=%s",
                    user.id, service_method, request_id,
                )
                outcome = "result_not_encoded"
                # A write is committed by now, so the client must not hear that it failed.
                error_type = "WRITE_RESULT_LOST" if policy.writes else "INTERNAL_ERROR"
                return 500, {"error": {"type": error_type}, "request_id": request_id}

            events = []
            for event in published:
                try:
                    events.append(wire_encode(event, limited=limited))
                except Exception:
                    # The write is committed: a lost refresh signal must not
                    # make the client believe that it failed.
                    logger.exception(
                        "RPC event encoding failed event=%s method=%s request_id=%s",
                        type(event).__name__, service_method, request_id,
                    )

            outcome = "success"
            return 200, {"result": encoded, "events": events, "request_id": request_id}
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "RPC call user_id=%s method=%s request_id=%s duration_ms=%.2f outcome=%s",
                user.id, service_method, request_id, elapsed_ms, outcome,
            )

    @app.post("/api/v1/rpc")
    async def rpc(request: Request, user: User = Depends(current_user)) -> JSONResponse:
        request_id = uuid.uuid4().hex
        try:
            payload = RPCRequest.model_validate(await _read_rpc_body(request))
        except _RefusedBody as refused:
            return _rpc_refusal(refused.status_code, refused.error_type, request_id)
        except (RecursionError, ValidationError):
            return _rpc_refusal(422, "INVALID_RPC_REQUEST", request_id)
        status_code, content = await answer_call(payload, request, user, request_id)
        return JSONResponse(status_code=status_code, content=content)

    @app.post("/api/v1/rpc/batch")
    async def rpc_batch(
        request: Request, user: User = Depends(current_user)
    ) -> JSONResponse:
        """Answer the reads of one page in one trip (D-030).

        Every call goes the way of ``/rpc`` and has its own status: one that fails
        does not take the others along. A write has to be sent on its own, because
        only then can its sender tell whether it was stored.
        """
        request_id = uuid.uuid4().hex

        def refuse(status_code: int, error_type: str) -> JSONResponse:
            logger.info(
                "RPC batch refused user_id=%s request_id=%s reason=%s",
                user.id, request_id, error_type,
            )
            return _rpc_refusal(status_code, error_type, request_id)

        try:
            batch = RPCBatchRequest.model_validate(await _read_rpc_body(request))
        except _RefusedBody as refused:
            return refuse(refused.status_code, refused.error_type)
        except (RecursionError, ValidationError):
            return refuse(422, "INVALID_RPC_REQUEST")
        if any(rpc_registry.is_write(call.service, call.method) for call in batch.calls):
            return refuse(422, "WRITE_IN_BATCH")

        answers = []
        for call in batch.calls:
            status_code, content = await answer_call(call, request, user, uuid.uuid4().hex)
            answers.append({"status": status_code, **content})
        return JSONResponse(
            status_code=200, content={"answers": answers, "request_id": request_id}
        )

    add_file_routes(
        app,
        services=services,
        storage=file_storage,
        permission_service=permission_service,
        change_log=change_log,
        current_user=current_user,
        error_status=_rpc_error_status,
    )

    add_export_routes(
        app,
        services=services,
        storage=file_storage,
        permission_service=permission_service,
        current_user=current_user,
        error_status=_rpc_error_status,
    )

    @app.get("/api/v1/changes")
    async def changes(
        request: Request, since: str | None = None, _user: User = Depends(current_user)
    ) -> dict:
        """Which areas other sessions changed since a mark; open to every role (D-018)."""
        mark, areas = change_log.since(since, request.state.session_id)
        return {"mark": mark, "all": areas is None, "areas": sorted(areas or ())}

    @app.get("/api/v1/health")
    def health() -> JSONResponse:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            logger.exception("Server health check could not reach PostgreSQL")
            return JSONResponse(
                status_code=503,
                content={"status": "degraded", "db": "error"},
            )
        return JSONResponse(status_code=200, content={"status": "ok", "db": "ok"})

    @app.get("/api/v1/caller")
    def caller(request: Request) -> dict:
        """The caller's own address as the sign-in limits see it.

        ``cm.sh tunnel`` compares it with the real one, so that a proxy which hides
        the callers is noticed before one of them locks all the others out.
        """
        return {"address": client_address(request, config)}

    @app.post("/api/v1/auth/login")
    def login(
        payload: LoginRequest,
        request: Request,
        x_client_version: str | None = Header(default=None, alias="X-Client-Version"),
    ) -> JSONResponse:
        client_version = (x_client_version or payload.client_version).strip()
        if _version_is_older(client_version, config.min_client_version):
            return JSONResponse(
                status_code=426,
                content={
                    "detail": (
                        "Phiên bản ứng dụng không còn được hỗ trợ. "
                        f"Vui lòng cập nhật lên phiên bản {config.min_client_version} hoặc mới hơn."
                    ),
                    "min_client_version": config.min_client_version,
                },
            )

        ip = client_address(request, config)
        retry_after = app.state.login_rate_limiter.check_and_record(
            ip, payload.username
        )
        if retry_after is not None:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many login attempts. Please try again later."},
                headers={"Retry-After": str(retry_after)},
            )

        try:
            user = permission_service.authenticate_user(
                payload.username, payload.password
            )
        except AuthenticationError:
            # Distinguish a real locked account (423) without exposing account
            # existence or password validity to the caller.
            failed_user = permission_service.get_user_by_username(payload.username)
            if failed_user is not None and failed_user.is_locked:
                return JSONResponse(
                    status_code=423,
                    content={"detail": "Account is locked. Please contact an administrator."},
                )
            return _unauthorized("Invalid username or password.")
        except Exception:
            # Authentication details and request bodies must never enter logs.
            logger.exception("Authentication service failed")
            return JSONResponse(
                status_code=500,
                content={"detail": "Authentication could not be completed."},
            )

        try:
            access_token, refresh_token = session_service.start(
                user.id, client_version, ip, password_hash=user.password_hash
            )
            refresh_expires_at = session_service.get_refresh_expires_at(refresh_token)
        except (InvalidToken, ValueError):
            return _unauthorized("Invalid username or password.")

        return JSONResponse(
            status_code=200,
            content={
                "access_token": access_token,
                "refresh_token": refresh_token,
                "expires_in": _ACCESS_TOKEN_SECONDS,
                "refresh_expires_at": _utc_iso(refresh_expires_at),
                "user": _user_payload(user),
            },
        )

    @app.post("/api/v1/auth/refresh")
    def refresh(payload: RefreshRequest) -> JSONResponse:
        try:
            access_token, refresh_token = session_service.rotate(payload.refresh_token)
            refresh_expires_at = session_service.get_refresh_expires_at(refresh_token)
        except InvalidToken:
            return _unauthorized("Invalid or expired refresh token.")
        return JSONResponse(
            status_code=200,
            content={
                "access_token": access_token,
                "refresh_token": refresh_token,
                "expires_in": _ACCESS_TOKEN_SECONDS,
                "refresh_expires_at": _utc_iso(refresh_expires_at),
            },
        )

    @app.post("/api/v1/auth/logout")
    def logout(payload: LogoutRequest) -> dict:
        session_service.revoke(payload.refresh_token)
        return {"ok": True}

    @app.post("/api/v1/auth/change-password", status_code=204)
    def change_password(
        payload: ChangePasswordRequest,
        request: Request,
        user: User = Depends(current_user),
    ) -> Response:
        ip = client_address(request, config)
        retry_after = app.state.login_rate_limiter.check_and_record(ip, user.username)
        if retry_after is not None:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many authentication attempts. Please try again later."},
                headers={"Retry-After": str(retry_after)},
            )
        try:
            permission_service.change_password(
                user.id, payload.current_password, payload.new_password
            )
        except AuthenticationError as exc:
            return JSONResponse(status_code=400, content={"detail": str(exc)})
        return Response(status_code=204)

    @app.post("/api/v1/auth/logout-all")
    def logout_all(user: User = Depends(current_user)) -> dict:
        revoked = session_service.revoke_all_for_user(user.id, "logout_all")
        return {"ok": True, "revoked_sessions": revoked}

    @app.get("/api/v1/auth/me")
    def me(user: User = Depends(current_user)) -> dict:
        # This also proves the dependency bound the request's user context.
        context_user = get_current_user()
        if context_user is None or context_user.id != user.id:
            raise RuntimeError("Current-user context was not bound for this request.")
        return {
            **_signed_in_user_payload(user),
            # Business dates on the desktop follow the center, not the computer.
            "timezone": config.timezone,
            # The desktop asks for changes after this moment, before it reads any data.
            "changes_mark": change_log.mark,
            "permissions": sorted(permission_service.get_user_permissions(user)),
        }

    return app
