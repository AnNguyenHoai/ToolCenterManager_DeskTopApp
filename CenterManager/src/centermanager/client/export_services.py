"""Files this computer makes from what the server returns, and Excel files it reads.

The server decides which data it returns; the content is made here with the code of the
local app (TECH-110c). Every method that takes a path is called in a background thread.
"""
from __future__ import annotations

from pathlib import Path

import httpx

from centermanager.client.backend import RemoteBackend
from centermanager.client.file_services import RemoteStudentService, WithFiles
from centermanager.core.stored_files import StoredFileNotFoundError
from centermanager.services.expense_service import ExpenseService
from centermanager.services.monthly_attendance_exception_service import (
    MonthlyAttendanceExceptionService,
)
from centermanager.services.student_export_service import (
    write_students_csv,
    write_students_excel,
)
from centermanager.services.student_import_service import (
    StudentImportPreview,
    StudentImportResult,
    StudentImportRow,
    check_import_rows,
    read_student_excel,
)
from centermanager.wire import encode

# What the server accepts as one call.
MAX_REQUEST_BYTES = 1024 * 1024


class RemoteStudentExportService:
    """``selection`` is that of ``StudentExportService.list_rows``."""

    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service("StudentExportService")

    def write_excel(self, target: Path, **selection) -> None:
        write_students_excel(self._remote.list_rows(**selection), target)

    def write_csv(self, target: Path, **selection) -> None:
        write_students_csv(self._remote.list_rows(**selection), target)


class RemoteStudentImportService:
    """Reads the file here and sends its rows, never the file or its path."""

    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service("StudentImportService", explains_lost_answers=True)

    def read_file(self, path: Path) -> tuple[list[StudentImportRow], list[str]]:
        """The rows, and everything the server would refuse."""
        rows, errors = read_student_excel(path)
        errors += [error for error in check_import_rows(rows) if error not in errors]
        if not errors and _request_size(rows) > MAX_REQUEST_BYTES:
            errors.append(
                "File có quá nhiều nội dung cho một lần nhập. Hãy chia thành nhiều file nhỏ hơn."
            )
        return rows, errors

    def preview(self, rows: list[StudentImportRow]) -> StudentImportPreview:
        return self._remote.preview_rows(rows)

    def import_rows(self, rows: list[StudentImportRow]) -> StudentImportResult:
        return self._remote.import_rows(rows)


def _request_size(rows: list[StudentImportRow]) -> int:
    """The size of the call, made by the library that sends it."""
    body = {
        "service": "StudentImportService", "method": "import_rows",
        "args": encode((rows,)), "kwargs": encode({}),
    }
    return len(httpx.Request("POST", "https://server/api/v1/rpc", json=body).content)


class RemoteStudentReportService:
    def __init__(self, backend: RemoteBackend, students: RemoteStudentService) -> None:
        self._remote = backend.service("StudentReportService")
        self._students = students

    def write_report(self, student_id: int, target: Path) -> None:
        # Here, because ReportLab would slow down every start of the app.
        from centermanager.export.pdf.student_report_generator import write_student_report

        data = self._remote.get_student_report_data(student_id)
        photo = None
        if data.student.profile_image_path:
            try:
                photo = self._students.open_photo_of(data.student).path
            except StoredFileNotFoundError:
                pass  # a photo that is lost does not prevent the report
        write_student_report(target, data, photo)


class RemoteSessionReportService:
    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service("SessionReportService")

    def write_report(self, session_id: int, target: Path) -> None:
        from centermanager.export.pdf.session_report_generator import SessionReportGenerator

        SessionReportGenerator().generate(
            target, self._remote.get_session_report_data(session_id)
        )


class RemoteMonthlyAttendanceExceptionService:
    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service("MonthlyAttendanceExceptionService")

    def list_rows(self, **filters) -> list[dict]:
        return self._remote.list_rows(**filters)

    def list_sessions(self, **filters) -> list[dict]:
        return self._remote.list_sessions(**filters)

    def list_student_sessions(self, **filters) -> list[dict]:
        return self._remote.list_student_sessions(**filters)

    def write_csv(self, target: Path, **filters) -> None:
        content = MonthlyAttendanceExceptionService.to_csv(
            self.list_rows(**filters),
            self.list_sessions(**{key: filters.get(key) for key in ("year", "month", "class_id")}),
        )
        target.write_bytes(content.encode("utf-8-sig"))


class RemoteIncomeService(WithFiles):
    _SERVICE = "IncomeService"

    def export_incomes_zip(self, destination: str | Path, **filters) -> None:
        self._files.download_export("income_vouchers", filters, Path(destination))


class RemoteExpenseService(WithFiles):
    _SERVICE = "ExpenseService"

    def export_expenses_zip(self, destination: str | Path, **filters) -> None:
        self._files.download_export("expense_vouchers", filters, Path(destination))

    def export_expenses_csv(self, destination: str, **filters) -> int:
        """The path stays here: the server only sends the content."""
        csv_text, count = self._remote.export_expenses_csv_text(**filters)
        ExpenseService.write_csv_file(destination, csv_text)
        return count


class RemoteWalletTransferService:
    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service("WalletTransferService")

    def __getattr__(self, name: str):
        return getattr(self._remote, name)

    def export_transfers_csv(self, destination: str, **filters) -> int:
        """The path stays here: the server only sends the content."""
        csv_text, count = self._remote.export_transfers_csv_text(**filters)
        ExpenseService.write_csv_file(destination, csv_text)
        return count


__all__ = [
    "MAX_REQUEST_BYTES", "RemoteExpenseService", "RemoteIncomeService",
    "RemoteMonthlyAttendanceExceptionService", "RemoteSessionReportService",
    "RemoteStudentExportService", "RemoteStudentImportService", "RemoteStudentReportService",
    "RemoteWalletTransferService",
]
