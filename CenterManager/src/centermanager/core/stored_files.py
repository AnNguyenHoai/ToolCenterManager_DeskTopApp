# -*- coding: utf-8 -*-
"""Files that belong to a database row: their types, their paths, their writing.

The database keeps a path relative to the attachment folder. The local app and
the server read it with the same function, so a path written by an old version,
or on Windows, opens on both, and none leads out of the folder.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Optional, Protocol

logger = logging.getLogger(__name__)

_MB = 1024 * 1024
MAX_UPLOAD_BYTES = 5 * _MB
MAX_FILE_NAME = 255
# What stays free on the server's disk: the database, logs and backups may share it.
MIN_FREE_BYTES = 1024 * _MB
# A file that is being written; one that stays was left by a process that was killed.
UNFINISHED_PREFIX = ".storing_"
# Older rows start with the name of the folder itself, in one of two spellings.
_FOLDER_ALIASES = {"attachment", "attachments"}
_UPLOADS = "Uploads"


class StoredFileError(Exception):
    """An expected failure; its text is for the user."""


class UploadRejectedError(StoredFileError, ValueError):
    """The file or what came with it is not acceptable."""


class FileTooLargeError(StoredFileError):
    def __init__(self, message: str = "Mỗi file tối đa 5 MB.") -> None:
        super().__init__(message)


class UploadConflictError(StoredFileError):
    def __init__(
        self,
        message: str = "Mã tải lên này đã dùng cho một file hoặc hồ sơ khác. Hãy chọn lại file.",
    ) -> None:
        super().__init__(message)


class StorageFullError(StoredFileError):
    def __init__(
        self,
        message: str = (
            "Máy chủ sắp hết dung lượng nên tạm ngừng nhận file. "
            "File đã có vẫn mở được. Hãy báo quản trị viên."
        ),
    ) -> None:
        super().__init__(message)


class StoredFileNotFoundError(StoredFileError, ValueError):
    """Also the answer for a record the user may not see (D-019)."""

    def __init__(
        self, message: str = "Không tìm thấy file hoặc hồ sơ, hoặc bạn không có quyền xem."
    ) -> None:
        super().__init__(message)


@dataclass(frozen=True)
class StoredFile:
    """A file on disk and the name its user knows it by."""

    path: Path
    name: str


# --- Types ----------------------------------------------------------------------


@dataclass(frozen=True)
class FileType:
    mime: str
    extension: str
    signatures: tuple[bytes, ...]


_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP = b"PK\x03\x04"
_JPEG = FileType("image/jpeg", "jpg", (b"\xff\xd8\xff",))
_OPENXML = "application/vnd.openxmlformats-officedocument."

FILE_TYPES: Mapping[str, FileType] = {
    ".pdf": FileType("application/pdf", "pdf", (b"%PDF-",)),
    ".png": FileType("image/png", "png", (b"\x89PNG\r\n\x1a\n",)),
    ".jpg": _JPEG,
    ".jpeg": _JPEG,
    ".doc": FileType("application/msword", "doc", (_OLE,)),
    ".xls": FileType("application/vnd.ms-excel", "xls", (_OLE,)),
    # Office wraps a DOCX or XLSX that has a password in the older container.
    ".docx": FileType(_OPENXML + "wordprocessingml.document", "docx", (_ZIP, _OLE)),
    ".xlsx": FileType(_OPENXML + "spreadsheetml.sheet", "xlsx", (_ZIP, _OLE)),
}


_VOUCHERS = frozenset({".pdf", ".png", ".jpg", ".jpeg"})
_DOCUMENTS = _VOUCHERS | {".doc", ".docx", ".xls", ".xlsx"}
# What the server accepts for each kind of file; the client asks before it sends.
UPLOAD_SUFFIXES: Mapping[str, frozenset[str]] = {
    "income_voucher": _VOUCHERS,
    "expense_voucher": _VOUCHERS,
    "student_document": _DOCUMENTS,
    "student_photo": frozenset({".png", ".jpg", ".jpeg"}),
    "teacher_document": _DOCUMENTS,
    "employee_document": _DOCUMENTS,
}


def file_type_of(file_name: str) -> Optional[FileType]:
    return FILE_TYPES.get(Path(file_name).suffix.lower())


def check_upload(path: Path, file_name: str, suffixes: frozenset[str]) -> None:
    """The limits of D-019, which hold for uploads to the server only."""
    suffix = Path(file_name).suffix.lower()
    if suffix not in suffixes:
        accepted = ", ".join(sorted({FILE_TYPES[item].extension.upper() for item in suffixes}))
        raise UploadRejectedError(f"Chỉ nhận file {accepted}.")
    if path.stat().st_size > MAX_UPLOAD_BYTES:
        raise FileTooLargeError()
    with path.open("rb") as stream:
        head = stream.read(16)
    if not head:
        raise UploadRejectedError("File rỗng.")
    if not head.startswith(FILE_TYPES[suffix].signatures):
        raise UploadRejectedError("Nội dung file không đúng với đuôi file.")


def clean_file_name(name: str) -> str:
    """The last part of a client's file name, short enough for its column."""
    name = re.split(r"[/\\]", name)[-1]
    name = "".join(char for char in name if char.isprintable()).strip()
    suffix = Path(name).suffix
    if len(name) > MAX_FILE_NAME:
        suffix = suffix[:MAX_FILE_NAME]
        name = name[: MAX_FILE_NAME - len(suffix)] + suffix
    return name


# Names that Windows gives to devices, whatever extension follows.
_WINDOWS_DEVICES = re.compile(
    r"(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(COM|LPT)[1-9¹²³])\s*(\..*)?", re.IGNORECASE
)
# Windows limits the whole path to 260 characters, and this name comes after a folder.
_MAX_WINDOWS_NAME = 120


def windows_file_name(name: str) -> str:
    """The name of a stored file as one that Windows accepts, with its extension."""
    name = re.sub(r'[<>:"|?*]', "_", clean_file_name(name)).rstrip(". ")
    if not name:
        return "file"
    if _WINDOWS_DEVICES.fullmatch(name):
        name = f"_{name}"
    if len(name) > _MAX_WINDOWS_NAME:
        suffix = Path(name).suffix[:_MAX_WINDOWS_NAME // 2]
        name = name[: _MAX_WINDOWS_NAME - len(suffix)].rstrip(". ") + suffix
    return name


# --- Paths ----------------------------------------------------------------------


def path_below_folder(stored: str) -> Path:
    """A stored path without the name of the attachment folder in front."""
    path = Path(stored.replace("\\", "/"))
    if not path.is_absolute() and path.parts and path.parts[0].lower() in _FOLDER_ALIASES:
        path = Path(*path.parts[1:])
    return path


def resolve_stored_path(root: Path, stored: str) -> Path:
    """Where a stored path is on this machine; ValueError if outside ``root``."""
    path = Path(root) / path_below_folder(stored)
    # resolve() follows symbolic links, so one that leads outside is refused too.
    inside = path.resolve()
    folder = Path(root).resolve()
    if inside == folder or not inside.is_relative_to(folder):
        raise ValueError("The stored path is outside the attachments folder.")
    return path


def is_upload_path(stored: str) -> bool:
    """Whether ``Upload`` chose the path; older files lie in a folder per person."""
    return path_below_folder(stored).parts[:1] == (_UPLOADS,)


def open_stored_file(root: Path, stored: Optional[str], name: str) -> StoredFile:
    """The file of a row, or StoredFileNotFoundError."""
    try:
        path = resolve_stored_path(root, stored or "")
        if path.is_file():
            return StoredFile(path, clean_file_name(name) or path.name)
    except (OSError, ValueError):
        pass
    raise StoredFileNotFoundError()


# --- Writing --------------------------------------------------------------------


def store_file(source: Path, target: Path) -> None:
    """Copy ``source`` so that ``target`` is complete on the disk or not there."""
    with Path(source).open("rb") as reader:
        store_stream(reader, target)


def store_stream(reader: BinaryIO, target: Path) -> None:
    """The same for an open file; an error while reading leaves nothing behind."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=UNFINISHED_PREFIX, dir=target.parent)
    try:
        with os.fdopen(handle, "wb") as writer:
            shutil.copyfileobj(reader, writer, _MB)
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(temporary, target)
        _sync_folder(target.parent)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _sync_folder(folder: Path) -> None:
    """Make the new name survive a power failure; Windows has no such call."""
    if os.name == "nt":
        return
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def discard_file(root: Path, stored: str) -> None:
    """Delete a file that no row names any more; a leftover does no harm."""
    try:
        resolve_stored_path(root, stored).unlink(missing_ok=True)
    except (OSError, ValueError) as exc:
        # Without the text of the error, which quotes the path.
        logger.warning("A file without a record could not be deleted: %s", type(exc).__name__)


def file_sha256(path: Path) -> str:
    with Path(path).open("rb") as stream:
        return stream_sha256(stream)


def stream_sha256(stream: BinaryIO) -> str:
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(_MB), b""):
        digest.update(block)
    return digest.hexdigest()


# --- Uploads that can be repeated -----------------------------------------------


class UploadRows(Protocol):
    """Rows that own one file each (``repositories/uploaded_files.py``)."""

    def lock_upload(self, upload_id: str) -> None: ...
    def find_by_stored_path(self, beginning: str) -> Any: ...
    def stored_path_of(self, row: Any) -> str: ...


@dataclass(frozen=True)
class Upload:
    """An upload under an id that the client chose, so it can be sent again.

    The id names the file on the disk. Two rows therefore never share a file, no
    text of a client gets into a path, and a repetition finds the row of the first
    try. Ids are looked up among the rows of one table.
    """

    folder: str
    upload_id: str
    source: Path
    file_name: str

    @property
    def _beginning(self) -> str:
        return f"{_UPLOADS}/{self.folder}/{uuid.UUID(self.upload_id)}."

    @property
    def stored_path(self) -> str:
        kind = file_type_of(self.file_name)
        if kind is None:
            raise UploadRejectedError("Loại file này không được chấp nhận.")
        return self._beginning + kind.extension

    def earlier_row(
        self, rows: UploadRows, root: Path, *, same_owner: Callable[[Any], bool]
    ) -> Any:
        """What an earlier try has saved, after waiting for one still at work."""
        rows.lock_upload(self.upload_id)
        row = rows.find_by_stored_path(self._beginning)
        if row is None:
            return None
        if not same_owner(row) or not self._has_content_of(root, rows.stored_path_of(row)):
            raise UploadConflictError()
        return row

    def _has_content_of(self, root: Path, stored: str) -> bool:
        try:
            return file_sha256(resolve_stored_path(root, stored)) == file_sha256(self.source)
        except (OSError, ValueError):
            return False

    def store(self, root: Path) -> None:
        store_file(self.source, resolve_stored_path(root, self.stored_path))


@contextmanager
def undo_upload_on_error(
    upload: Optional[Upload],
    session_factory: Callable[[], Any],
    rows_of: Callable[[Any], UploadRows],
    root: Path,
) -> Iterator[None]:
    """Delete the stored file if the block fails; does nothing without an upload.

    Enter it before the session, so that the session is closed when it ends.
    """
    try:
        yield
    except Exception:
        if upload is not None:
            _discard_unless_saved(upload, session_factory, rows_of, root)
        raise


def _discard_unless_saved(
    upload: Upload,
    session_factory: Callable[[], Any],
    rows_of: Callable[[Any], UploadRows],
    root: Path,
) -> None:
    """A lost connection leaves the outcome of a commit open.

    The lock waits for it, and if the database cannot tell, the file stays.
    """
    try:
        with session_factory() as session:
            rows = rows_of(session)
            rows.lock_upload(upload.upload_id)
            if rows.find_by_stored_path(upload.stored_path) is None:
                discard_file(root, upload.stored_path)
    except Exception as exc:
        logger.warning("The file of a failed upload was kept: %s", type(exc).__name__)


__all__ = [
    "FILE_TYPES", "FileTooLargeError", "FileType", "MAX_UPLOAD_BYTES", "MIN_FREE_BYTES",
    "StorageFullError", "StoredFile", "StoredFileError", "StoredFileNotFoundError",
    "UNFINISHED_PREFIX", "Upload", "UPLOAD_SUFFIXES",
    "UploadConflictError", "UploadRejectedError", "check_upload", "clean_file_name",
    "discard_file", "file_sha256", "file_type_of", "is_upload_path", "open_stored_file",
    "path_below_folder", "resolve_stored_path", "store_file", "store_stream", "stream_sha256",
    "undo_upload_on_error", "windows_file_name",
]
