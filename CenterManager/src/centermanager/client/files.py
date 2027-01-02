"""Send attached files to the server and fetch them (AD-09, D-019).

One request carries a whole file, which may take a minute on a slow line, so these
methods are called from a thread of their own. They can be: AuthClient, the event bus
and the observer accept calls from any thread.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Hashable, Mapping
from email.message import Message
from pathlib import Path
from uuid import uuid4

import httpx

from centermanager.client.auth import AuthClient, SessionExpired
from centermanager.client.progress import CountedContent
from centermanager.client.proxy import (
    CallObserver,
    json_object,
    remote_error,
    replay_events,
    report_outcome,
)
from centermanager.client.transport import RemoteHTTPError, WriteOutcomeUnknown
from centermanager.core.private_files import PrivateFiles
from centermanager.core.stored_files import (
    UPLOAD_SUFFIXES,
    FileTooLargeError,
    StorageFullError,
    StoredFile,
    StoredFileNotFoundError,
    UploadConflictError,
    UploadRejectedError,
    check_upload,
    file_type_of,
)
from centermanager.events.dispatcher import EventDispatcherProtocol
from centermanager.wire import WireDecodeError, decode, encode

# Each limit is for one step without any progress, not for the whole transfer. After the
# last byte is handed over, the operating system may still hold several MB of an upload:
# half a minute at 1 Mbit/s, before the server can begin to answer.
UPLOAD_TIMEOUT = httpx.Timeout(connect=5.0, write=60.0, read=120.0, pool=5.0)
DOWNLOAD_TIMEOUT = httpx.Timeout(connect=5.0, write=15.0, read=60.0, pool=5.0)
# The server builds the whole ZIP before its first byte.
EXPORT_TIMEOUT = httpx.Timeout(connect=5.0, write=15.0, read=300.0, pool=5.0)

# For an answer without an error of the server's own, such as the 413 of a proxy.
_ERROR_OF_STATUS = {
    404: StoredFileNotFoundError,
    409: UploadConflictError,
    413: FileTooLargeError,
    422: lambda: UploadRejectedError("Máy chủ không nhận file này."),
    507: StorageFullError,
}
# After these the server may still have the file of this or of an earlier try.
_OUTCOME_OPEN = (WriteOutcomeUnknown, RemoteHTTPError, SessionExpired, StorageFullError)


class RemoteFiles:
    """The file endpoint of the server."""

    def __init__(
        self,
        auth: AuthClient,
        folder: PrivateFiles,
        *,
        event_dispatcher: EventDispatcherProtocol | None = None,
        observer: CallObserver | None = None,
    ) -> None:
        self._auth = auth
        self._folder = folder
        self._event_dispatcher = event_dispatcher
        self._observer = observer
        self._upload_ids: dict[Hashable, str] = {}

    def upload(
        self,
        kind: str,
        owner_id: int,
        source: str | Path,
        name: str,
        *,
        document_type: str | None = None,
        description: str | None = None,
    ) -> object:
        """Add a file to a record and return its row.

        After WriteOutcomeUnknown the same call can simply be made again: until the
        outcome is known, the same content goes out under the same id, and the server
        answers a repetition with the row of the first try. The caller explains that to
        the user, so the observer is not told about it.
        """
        source = Path(source)
        kind_of_source = file_type_of(source.name)
        if kind_of_source is not None and kind_of_source is not file_type_of(name):
            # A large photo is sent as a smaller JPEG.
            name = Path(name).stem + source.suffix
        try:
            check_upload(source, name, UPLOAD_SUFFIXES[kind])
            content = source.read_bytes()
        except OSError as exc:
            raise UploadRejectedError("Không đọc được file trên máy này.") from exc
        texts = {
            key: value
            for key, value in (("document_type", document_type), ("description", description))
            if value
        }
        attempt = (kind, owner_id, hashlib.sha256(content).digest(), name, *texts.items())
        upload_id = self._upload_ids.setdefault(attempt, str(uuid4()))
        try:
            row, events = self._send(kind, owner_id, name, content, upload_id, texts)
        except Exception as exc:
            if not isinstance(exc, _OUTCOME_OPEN):
                self._upload_ids.pop(attempt, None)
            if not isinstance(exc, WriteOutcomeUnknown):
                report_outcome(self._observer, exc)
            raise
        self._upload_ids.pop(attempt, None)
        report_outcome(self._observer, None)
        replay_events(self._event_dispatcher, events, f"upload of {kind}")
        return row

    def _send(
        self, kind: str, owner_id: int, name: str, content: bytes, upload_id: str,
        texts: dict[str, str],
    ) -> tuple[object, object]:
        response = self._auth.request(
            "POST",
            f"/api/v1/files/{kind}/{owner_id}",
            files={"file": (name, CountedContent(content), "application/octet-stream")},
            data={"upload_id": upload_id, **texts},
            timeout=UPLOAD_TIMEOUT,
        )
        if response.status_code != 200:
            raise _error_of(response)
        try:
            payload = json_object(response)
            return decode(payload["result"], allow_import=True), payload.get("events")
        except (RemoteHTTPError, WireDecodeError, KeyError) as exc:
            # Success status: the file is saved, only its answer is not readable.
            raise WriteOutcomeUnknown() from exc

    def download(self, kind: str, file_id: int) -> StoredFile:
        """Fetch a file into the temporary folder of this process."""
        draft = self._folder.new_path("download")
        try:
            response = self._auth.request(
                "GET", f"/api/v1/files/{kind}/{file_id}", writes=False, timeout=DOWNLOAD_TIMEOUT,
                save_to=draft,
            )
            if response.status_code != 200:
                raise _error_of(response)
        except Exception as exc:
            self._folder.drop(draft)
            report_outcome(self._observer, exc)
            raise
        report_outcome(self._observer, None)
        name = _file_name(response)
        return StoredFile(self._folder.keep(name, draft), name)

    def download_export(self, kind: str, filters: Mapping[str, object], target: Path) -> None:
        """Fetch the ZIP of the filtered rows and their vouchers into ``target``."""
        try:
            response = self._auth.request(
                "GET", f"/api/v1/exports/{kind}", writes=False, timeout=EXPORT_TIMEOUT,
                headers={"X-Export-Filters": json.dumps(encode(dict(filters)))}, save_to=target,
            )
            if response.status_code != 200:
                raise _error_of(response)
        except Exception as exc:
            report_outcome(self._observer, exc)
            raise
        report_outcome(self._observer, None)


def _error_of(response: httpx.Response) -> Exception:
    try:
        error = remote_error(response)
    except (RemoteHTTPError, WireDecodeError):
        error = RemoteHTTPError(response.status_code)
    if isinstance(error, RemoteHTTPError) and response.status_code in _ERROR_OF_STATUS:
        return _ERROR_OF_STATUS[response.status_code]()
    return error


def _file_name(response: httpx.Response) -> str:
    header = Message()
    header["content-disposition"] = response.headers.get("content-disposition", "")
    return header.get_filename() or "file"


__all__ = ["DOWNLOAD_TIMEOUT", "EXPORT_TIMEOUT", "RemoteFiles", "UPLOAD_TIMEOUT"]
