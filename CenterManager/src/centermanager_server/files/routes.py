"""``/api/v1/files``: one request for one file, checked and saved at once (AD-09)."""

from __future__ import annotations

import logging
import os
import time
import traceback
import uuid
from collections.abc import AsyncIterator, Callable, Container, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path as FilePath
from typing import Annotated, BinaryIO
from urllib.parse import quote

from fastapi import Depends, FastAPI, Path, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from centermanager.core.current_user import CurrentUserContext
from centermanager.core.stored_files import (
    MAX_UPLOAD_BYTES,
    FileTooLargeError,
    StoredFileNotFoundError,
    UploadRejectedError,
    clean_file_name,
    file_type_of,
)
from centermanager.models.user import User
from centermanager.services.permission_service import PermissionService
from centermanager.wire import encode as wire_encode
from centermanager.wire import encode_exception as wire_encode_exception
from centermanager_server.changes import ChangeLog, notice_stored_rows
from centermanager_server.files.registry import FILE_KINDS, FileKind
from centermanager_server.files.service import FileService, ReceivedFile
from centermanager_server.files.storage import FileStorage, full_disk_is_reported
from centermanager_server.rpc.arguments import is_argument_error
from centermanager_server.rpc.events import collect_events
from centermanager_server.rpc.privacy import limited_attributes

logger = logging.getLogger(__name__)

# What a request may hold besides the file: three short texts and the part headers.
_MAX_TEXT_BYTES = 16 * 1024
_MAX_BODY_BYTES = MAX_UPLOAD_BYTES + 64 * 1024
_TEXTS = ("upload_id", "document_type", "description")
_BLOCK = 256 * 1024

_RecordId = Annotated[int, Path(ge=1, le=2**31 - 1)]


def add_file_routes(
    app: FastAPI,
    *,
    services: Mapping[str, object],
    storage: FileStorage,
    permission_service: PermissionService,
    change_log: ChangeLog,
    current_user: Callable,
    error_status: Callable[[Exception], int | None],
) -> None:
    files = FileService(services, permission_service)

    @app.post("/api/v1/files/{kind}/{owner_id}")
    async def upload(
        kind: str, owner_id: _RecordId, request: Request, user: User = Depends(current_user)
    ) -> Response:
        call = FileCall("upload", kind, user, error_status)

        def check() -> FileKind:
            with CurrentUserContext(user):
                policy = files.require_upload(kind, owner_id)
            storage.require_space()
            return policy

        def save(form: FormData, policy: FileKind):
            content, name, received = _read_form(form, policy)
            with CurrentUserContext(user), storage.received(content, name) as path:
                limited = limited_attributes(policy.view, permission_service)
                with notice_stored_rows() as stored:
                    try:
                        with collect_events() as published:
                            row = files.add(kind, owner_id, received(path))
                    finally:
                        # What is saved now stays saved, whatever happens to the answer.
                        if stored.anything:
                            change_log.record(policy.areas, request.state.session_id)
            return row, published, limited

        with call.logged():
            try:
                policy = await run_in_threadpool(check)
                form = await _receive(request)
                try:
                    row, published, limited = await run_in_threadpool(save, form, policy)
                finally:
                    await form.close()
            except ClientDisconnect:
                return call.interrupted()
            except Exception as exc:
                return call.refused(exc)
            try:
                content = {
                    "result": wire_encode(row, limited=limited),
                    "events": [wire_encode(event, limited=limited) for event in published],
                    "request_id": call.request_id,
                }
            except Exception as exc:
                # The file is saved, so the client must not hear that it is not.
                return call.failed(exc, "WRITE_RESULT_LOST")
            return JSONResponse(content)

    @app.get("/api/v1/files/{kind}/{file_id}")
    async def download(
        kind: str, file_id: _RecordId, user: User = Depends(current_user)
    ) -> Response:
        call = FileCall("download", kind, user, error_status)

        def open_file() -> tuple[str, BinaryIO, int]:
            with CurrentUserContext(user):
                file = files.open(kind, file_id)
            try:
                stream = file.path.open("rb")
            except FileNotFoundError:
                raise StoredFileNotFoundError() from None  # deleted a moment ago
            return file.name, stream, os.fstat(stream.fileno()).st_size

        with call.logged():
            try:
                name, stream, size = await run_in_threadpool(open_file)
            except Exception as exc:
                return call.refused(exc)
            known = file_type_of(name)
            return StreamingResponse(
                read_blocks(stream),
                media_type=known.mime if known else "application/octet-stream",
                headers={
                    "Content-Length": str(size),
                    # Only this form, because names are Vietnamese.
                    "Content-Disposition": f"attachment; filename*=utf-8''{quote(name, safe='')}",
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "no-store",
                },
            )


def read_blocks(stream: BinaryIO) -> Iterator[bytes]:
    """Read in the threadpool; the open file outlives its deletion by somebody else."""
    with stream:
        while block := stream.read(_BLOCK):
            yield block


async def _receive(request: Request) -> FormData:
    """The multipart body, given up as soon as it is larger than allowed."""

    async def limited() -> AsyncIterator[bytes]:
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > _MAX_BODY_BYTES:
                raise FileTooLargeError()
            yield chunk

    # The header is only good for refusing early; the count above decides.
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared) > _MAX_BODY_BYTES:
        raise FileTooLargeError()
    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        raise UploadRejectedError("The request must be multipart/form-data.")
    parser = MultiPartParser(
        request.headers, limited(),
        max_files=1, max_fields=len(_TEXTS), max_part_size=_MAX_TEXT_BYTES,
    )
    try:
        with full_disk_is_reported():
            return await parser.parse()
    except MultiPartException as exc:
        raise UploadRejectedError("The multipart request is malformed.") from exc


def _read_form(
    form: FormData, policy: FileKind
) -> tuple[BinaryIO, str, Callable[[FilePath], ReceivedFile]]:
    """The content, its name, and the whole upload once the content has a path."""
    parts = dict(form.multi_items())
    file = parts.pop("file", None)
    texts = _TEXTS if policy.type_length else _TEXTS[:1]
    if (
        len(form.multi_items()) != len(form.keys())
        or not isinstance(file, UploadFile)
        or not parts.keys() <= set(texts)
        or not all(isinstance(value, str) for value in parts.values())
    ):
        raise UploadRejectedError(f"Expected one file and only these texts: {', '.join(texts)}.")
    if len(parts.get("document_type", "")) > policy.type_length:
        raise UploadRejectedError(f"Loại tài liệu dài nhất {policy.type_length} ký tự.")
    if any("\0" in text for text in parts.values()):  # PostgreSQL cannot store it
        raise UploadRejectedError("The texts must not contain NUL characters.")
    try:
        upload_id = str(uuid.UUID(parts.pop("upload_id", "")))
    except ValueError:
        raise UploadRejectedError("upload_id must be a UUID.") from None
    name = clean_file_name(file.filename or "")
    return file.file, name, lambda path: ReceivedFile(path, name, upload_id, **parts)


class FileCall:
    """The error answers and the log line of one request.

    Neither a file name nor a path is logged. The text of an unexpected error can
    quote both, so only its class and the lines of code it passed are.
    """

    def __init__(
        self, action: str, kind: str, user: User,
        error_status: Callable[[Exception], int | None],
        kinds: Container[str] = FILE_KINDS,
    ) -> None:
        self.request_id = uuid.uuid4().hex
        self._action = action
        self._kind = kind if kind in kinds else "unknown"
        self._user_id = user.id
        self._error_status = error_status
        self._outcome = "success"

    @contextmanager
    def logged(self) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        except BaseException:
            self._outcome = "interrupted"
            raise
        finally:
            logger.info(
                "File %s user_id=%s kind=%s request_id=%s duration_ms=%.2f outcome=%s",
                self._action, self._user_id, self._kind, self.request_id,
                (time.perf_counter() - started) * 1000, self._outcome,
            )

    def interrupted(self) -> Response:
        """Nobody is left to read the answer, and nothing was saved."""
        self._outcome = "interrupted"
        return Response(status_code=400)

    def refused(self, exc: Exception) -> JSONResponse:
        if is_argument_error(exc):
            return self._answer(422, {"type": "INVALID_ARGUMENTS"})
        status = self._error_status(exc)
        if status is None:
            return self.failed(exc, "INTERNAL_ERROR")
        if status == 404:
            # The same words for a missing record and for one the user may not see.
            exc = StoredFileNotFoundError()
        return self._answer(status, wire_encode_exception(exc))

    def failed(self, exc: Exception, error_type: str) -> JSONResponse:
        logger.error(
            "File %s failed user_id=%s kind=%s request_id=%s error=%s\n%s",
            self._action, self._user_id, self._kind, self.request_id, type(exc).__name__,
            "".join(traceback.format_tb(exc.__traceback__)),
        )
        return self._answer(500, {"type": error_type})

    def _answer(self, status: int, error: object) -> JSONResponse:
        self._outcome = f"error_{status}"
        return JSONResponse({"error": error, "request_id": self.request_id}, status_code=status)


__all__ = ["FileCall", "add_file_routes", "read_blocks"]
