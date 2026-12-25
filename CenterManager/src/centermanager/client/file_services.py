"""Services whose files travel over the file endpoint, with the local signatures.

Screens call the same methods in both modes. What is not defined here goes over RPC.
"""
from __future__ import annotations

from pathlib import Path

from centermanager.client.backend import RemoteBackend
from centermanager.core.stored_files import StoredFile
from centermanager.models.document import Document
from centermanager.models.employee import Employee
from centermanager.models.employee_document import EmployeeDocument
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.models.student import Student
from centermanager.models.teacher_document import TeacherDocument
from centermanager.services.finance_attachment_service import FinanceAttachmentService


class WithFiles:
    _SERVICE: str

    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service(self._SERVICE)
        self._files = backend.files

    def __getattr__(self, name: str):
        return getattr(self.__dict__["_remote"], name)


class RemoteStudentService(WithFiles):
    _SERVICE = "StudentService"

    def __init__(self, backend: RemoteBackend) -> None:
        super().__init__(backend)
        # The server never changes the file under a stored path, so each photo is
        # fetched once, however often a page is read again.
        self._photos: dict[str, StoredFile] = {}

    def open_photo_of(self, student: Student) -> StoredFile:
        stored = student.profile_image_path or ""
        photo = self._photos.get(stored)
        if photo is None or not photo.path.is_file():
            photo = self._photos[stored] = self._files.download("student_photo", student.id)
        return photo

    def set_profile_image(
        self, student_id: int, image_path: Path | None, *, file_name: str | None = None
    ) -> Student | None:
        if image_path is None:
            return self._remote.remove_profile_image(student_id)
        return self._files.upload(
            "student_photo", student_id, image_path, file_name or Path(image_path).name
        )


class RemoteStudentDocumentService(WithFiles):
    _SERVICE = "StudentDocumentService"

    def upload_document(
        self, student_id: int, student_code: str, source_path: Path, file_name: str,
        document_type: str | None = None, description: str | None = None,
    ) -> Document:
        """The server finds the code by itself."""
        return self._files.upload(
            "student_document", student_id, source_path, file_name,
            document_type=document_type, description=description,
        )

    def open_document(self, document_id: int) -> StoredFile:
        return self._files.download("student_document", document_id)


class RemoteTeacherDocumentService(WithFiles):
    _SERVICE = "TeacherDocumentService"

    def get_teacher_code(self, teacher_id: int) -> str:
        """Only names the folder of a local file; the server needs none."""
        return ""

    def upload_document(
        self, teacher_id: int, teacher_code: str, source_path: Path, file_name: str,
        document_type: str | None = None, description: str | None = None,
    ) -> TeacherDocument:
        return self._files.upload(
            "teacher_document", teacher_id, source_path, file_name,
            document_type=document_type, description=description,
        )

    def open_document(self, document_id: int) -> StoredFile:
        return self._files.download("teacher_document", document_id)


class RemoteEmployeeDocumentService(WithFiles):
    _SERVICE = "EmployeeDocumentService"

    def upload(
        self, employee: Employee, source_path: Path, document_type: str = "CV",
        notes: str | None = None,
    ) -> EmployeeDocument:
        return self._files.upload(
            "employee_document", employee.id, source_path, Path(source_path).name,
            document_type=document_type, description=notes,
        )

    def open_document(self, employee_id: int, document_id: int) -> StoredFile:
        """The server checks the employee of the document by itself."""
        return self._files.download("employee_document", document_id)


class RemoteFinanceAttachmentService(WithFiles):
    _SERVICE = "FinanceAttachmentService"
    _KINDS = {
        FinanceAttachment.ENTITY_INCOME: "income_voucher",
        FinanceAttachment.ENTITY_EXPENSE: "expense_voucher",
    }

    MAX_FILES_PER_RECORD = FinanceAttachmentService.MAX_FILES_PER_RECORD
    inspect_file = staticmethod(FinanceAttachmentService.inspect_file)

    def add_attachment(
        self, entity_type: str, entity_id: int, source_path: Path,
        original_filename: str | None = None,
    ) -> FinanceAttachment:
        return self._files.upload(
            self._KINDS[entity_type], entity_id, source_path,
            original_filename or Path(source_path).name,
        )

    def open_attachment(self, entity_type: str, attachment_id: int) -> StoredFile:
        return self._files.download(self._KINDS[entity_type], attachment_id)


__all__ = [
    "RemoteEmployeeDocumentService", "RemoteFinanceAttachmentService",
    "RemoteStudentDocumentService", "RemoteStudentService", "RemoteTeacherDocumentService",
    "WithFiles",
]
