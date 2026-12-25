"""Connects each kind of file to the service that owns its record."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from centermanager.core.stored_files import (
    FILE_TYPES,
    StoredFile,
    StoredFileNotFoundError,
    UploadRejectedError,
)
from centermanager.models.employee_document import EmployeeDocument
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.services.permission_service import PermissionDeniedError, PermissionService
from centermanager_server.files.registry import FILE_KINDS, FileKind
from centermanager_server.rpc.registry import Requires


@dataclass(frozen=True)
class ReceivedFile:
    """An upload whose content has arrived; ``path`` is a temporary file."""

    path: Path
    name: str
    upload_id: str
    document_type: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class _Handler:
    """How one kind finds the record, adds a file to it and opens a file."""

    # Raises an error of status 404 if there is no such record, and one of 403 if the
    # caller may see it but not add to it where only the service can tell.
    find_owner: Callable[[int], object]
    add: Callable[[int, ReceivedFile], object]
    open: Callable[[int], StoredFile]


class FileService:
    """The checks the file endpoint makes, and the services it calls."""

    def __init__(
        self, services: Mapping[str, object], permission_service: PermissionService
    ) -> None:
        self._permissions = permission_service
        self._handlers = _handlers(services)

    def kind(self, name: str) -> FileKind:
        """The policy of a kind the caller may see; otherwise "not found"."""
        kind = FILE_KINDS.get(name)
        if kind is None or name not in self._handlers:
            raise StoredFileNotFoundError()
        if isinstance(kind.view, Requires) and not all(
            self._permissions.has_permission(capability.value)
            for capability in kind.view.capabilities
        ):
            raise StoredFileNotFoundError()
        return kind

    def require_upload(self, name: str, owner_id: int) -> FileKind:
        """Refuse an upload before its content is read."""
        kind = self.kind(name)
        if kind.add and not any(
            self._permissions.has_permission(capability.value) for capability in kind.add
        ):
            raise PermissionDeniedError("Bạn không có quyền thêm file vào hồ sơ này.")
        self._handlers[name].find_owner(owner_id)
        return kind

    def add(self, name: str, owner_id: int, file: ReceivedFile) -> object:
        """Save the file and its record; the record of the first try if repeated."""
        kind = self.require_upload(name, owner_id)
        _check_content(file, kind)
        return self._handlers[name].add(owner_id, file)

    def open(self, name: str, file_id: int) -> StoredFile:
        self.kind(name)
        return self._handlers[name].open(file_id)


def _check_content(file: ReceivedFile, kind: FileKind) -> None:
    """The limits of D-019, which hold for new uploads through the server only."""
    suffix = Path(file.name).suffix.lower()
    if suffix not in kind.suffixes:
        accepted = ", ".join(sorted({FILE_TYPES[item].extension.upper() for item in kind.suffixes}))
        raise UploadRejectedError(f"Chỉ nhận file {accepted}.")
    with file.path.open("rb") as stream:
        head = stream.read(16)
    if not head:
        raise UploadRejectedError("File rỗng.")
    if not head.startswith(FILE_TYPES[suffix].signatures):
        raise UploadRejectedError("Nội dung file không đúng với đuôi file.")


def _handlers(services: Mapping[str, object]) -> dict[str, _Handler]:
    students, teachers = services["StudentService"], services["TeacherService"]
    student_documents = services["StudentDocumentService"]
    teacher_documents = services["TeacherDocumentService"]
    employee_documents = services["EmployeeDocumentService"]

    def add_student_document(student_id: int, file: ReceivedFile) -> object:
        code = students.get_student(student_id).student_code
        return student_documents.upload_document(
            student_id, code, file.path, file.name, file.document_type, file.description,
            upload_id=file.upload_id,
        )

    def add_teacher_document(teacher_id: int, file: ReceivedFile) -> object:
        code = teachers.get_teacher(teacher_id).teacher_code
        return teacher_documents.upload_document(
            teacher_id, code, file.path, file.name, file.document_type, file.description,
            upload_id=file.upload_id,
        )

    def add_employee_document(employee_id: int, file: ReceivedFile) -> object:
        return employee_documents.upload(
            employee_id, file.path, file.document_type or EmployeeDocument.TYPE_OTHER,
            file.description, file_name=file.name, upload_id=file.upload_id,
        )

    return {
        "income_voucher": _vouchers(
            services, FinanceAttachment.ENTITY_INCOME, services["IncomeService"].get_income
        ),
        "expense_voucher": _vouchers(
            services, FinanceAttachment.ENTITY_EXPENSE, services["ExpenseService"].get_expense
        ),
        "student_document": _Handler(
            students.get_student, add_student_document, student_documents.open_document
        ),
        "student_photo": _Handler(
            students.get_student,
            lambda student_id, file: students.set_profile_image(
                student_id, file.path, file_name=file.name, upload_id=file.upload_id
            ),
            students.open_profile_image,
        ),
        "teacher_document": _Handler(
            teachers.get_teacher, add_teacher_document, teacher_documents.open_document
        ),
        "employee_document": _Handler(
            employee_documents.require_upload, add_employee_document,
            employee_documents.open_document,
        ),
    }


def _vouchers(
    services: Mapping[str, object], entity_type: str, find_owner: Callable[[int], object]
) -> _Handler:
    attachments = services["FinanceAttachmentService"]
    return _Handler(
        find_owner,
        # The SHA-256 of the content takes the place of the upload id (D-009).
        lambda record_id, file: attachments.add_attachment(
            entity_type, record_id, file.path, original_filename=file.name
        ),
        lambda file_id: attachments.open_attachment(entity_type, file_id),
    )


__all__ = ["FileService", "ReceivedFile"]
