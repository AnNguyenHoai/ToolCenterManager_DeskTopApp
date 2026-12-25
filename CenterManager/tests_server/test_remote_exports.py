"""TECH-110c: the desktop's side of the exports, without Qt, on the real server."""

from __future__ import annotations

import csv
import hashlib
import io
import subprocess
import sys
import threading
import zipfile
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from centermanager.client import (
    RemoteBackend,
    RemoteExpenseService,
    RemoteHTTPError,
    RemoteIncomeService,
    RemoteStudentImportService,
    ServerUnavailable,
    WriteOutcomeUnknown,
)
from centermanager.client.export_services import MAX_REQUEST_BYTES
from centermanager.client.files import EXPORT_TIMEOUT
from centermanager.client.transport import HTTPTransport
from centermanager.models.class_ import Class
from centermanager.models.expense import Expense
from centermanager.models.income import Income
from centermanager.models.student import Student
from centermanager.services.finance_csv_vouchers import VoucherChangedError, VoucherMissingError
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.services.student_import_service import StudentImportRow
from centermanager_server import app as server_app
from test_exports import _add_vouchers, _clear_vouchers
from test_files import env, file_env  # noqa: F401
from test_remote_files import _raise, desk  # noqa: F401
from test_rpc_reads import PASSWORD

FORMULA = "=HYPERLINK(1)"


@pytest.fixture
def export(desk, tmp_path):  # noqa: F811
    """Vouchers of incomes, and the call that fetches their ZIP."""
    _clear_vouchers(desk.env)
    desk.expected = _add_vouchers(desk.env, "income_vouchers", 3, size=200_000)
    desk.target = tmp_path / "out.zip"
    desk.fetch = lambda **filters: RemoteIncomeService(desk.backend).export_incomes_zip(
        desk.target, **filters)
    return desk


def _content(path) -> dict[str, str]:
    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
        return {
            name: hashlib.sha256(archive.read(name)).hexdigest()
            for name in archive.namelist() if name != "transactions.csv"
        }


def test_the_zip_arrives_whole_and_is_not_kept_in_memory(export) -> None:
    responses = []
    export.afterwards = lambda response: responses.append(response) or response
    export.fetch(date_from=date(2020, 1, 1), search_text=None)
    assert _content(export.target) == export.expected
    with pytest.raises(httpx.StreamConsumed):
        responses[0].read()
    assert export.observer.told == [None]
    path, options = export.sent[-1]
    # Filters can hold a name, so they are not in an address that a proxy logs.
    assert path == "/api/v1/exports/income_vouchers"
    assert options["timeout"] is EXPORT_TIMEOUT and EXPORT_TIMEOUT.read > 100


def test_an_expired_sign_in_is_renewed_once(export) -> None:
    export.backend.auth._access_token = "expired"
    export.fetch()
    assert _content(export.target) == export.expected
    assert [path for path, _ in export.sent].count("/api/v1/exports/income_vouchers") == 2


def test_refusals_arrive_as_errors_and_write_nothing(export) -> None:
    files = sorted((export.env.root / "Finance" / "income_vouchers").iterdir())
    files[0].write_bytes(b"%PDF-changed")
    with pytest.raises(VoucherChangedError):
        export.fetch()
    files[0].unlink()
    with pytest.raises(VoucherMissingError):
        export.fetch()
    export.instead = lambda: httpx.Response(500, text="<html>")
    with pytest.raises(RemoteHTTPError):
        export.fetch()
    export.instead = _raise(httpx.ReadTimeout("no answer"))
    with pytest.raises(ServerUnavailable):  # never WriteOutcomeUnknown: nothing was written
        export.fetch()
    assert not export.target.exists()
    assert [type(error) for error in export.observer.told][-2:] == [
        RemoteHTTPError, ServerUnavailable]


def test_a_transfer_that_breaks_off_is_an_error() -> None:
    def broken():
        yield b"PK"
        raise httpx.ReadError("the line broke")

    class Stream(httpx.SyncByteStream):
        def __iter__(self):
            return broken()

    client = httpx.Client(
        base_url="http://localhost",
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, stream=Stream())),
    )
    transport = HTTPTransport("http://localhost", "1.2.0", client=client)
    with pytest.raises(httpx.ReadError):
        transport.request("GET", "/x", save_to=_Target())


class _Target:
    """A path whose file swallows everything."""

    def open(self, _mode):
        return io.BytesIO()


def test_the_limit_of_one_import_is_that_of_the_server() -> None:
    assert MAX_REQUEST_BYTES == server_app._MAX_RPC_BODY_BYTES


def _rows(count: int, notes: str | None = None) -> list[StudentImportRow]:
    return [
        StudentImportRow(number, None, f"Học sinh {number}", None, None, None, "ACTIVE", None, notes)
        for number in range(2, count + 2)
    ]


@pytest.mark.parametrize("size", [0, 1])
def test_a_file_is_only_sent_if_the_server_takes_it(desk, monkeypatch, size: int) -> None:  # noqa: F811
    from centermanager.client import export_services

    service = RemoteStudentImportService(desk.backend)
    rows = _rows(1000, "ghi chú ")
    filler = MAX_REQUEST_BYTES - export_services._request_size(rows) + size
    rows[0] = StudentImportRow(2, None, "Học sinh 2", None, None, None, "ACTIVE", None, "ghi chú " + "x" * filler)
    monkeypatch.setattr(export_services, "read_student_excel", lambda _path: (rows, []))
    found, errors = service.read_file("x.xlsx")
    assert found == rows
    if size:
        assert len(errors) == 1 and "nhiều nội dung" in errors[0]
        with pytest.raises(RemoteHTTPError) as refused:
            service.import_rows(rows)
        assert refused.value.status_code == 413
    else:
        assert errors == [] and service.import_rows(rows).created == 1000


def test_a_lost_answer_of_an_import_is_left_to_its_screen(desk) -> None:  # noqa: F811
    service = RemoteStudentImportService(desk.backend)
    desk.afterwards = _raise(httpx.ReadError("cut"))
    with pytest.raises(WriteOutcomeUnknown):
        service.import_rows(_rows(1))
    assert desk.observer.told == []
    assert len(desk.sent) == 1
    # Every other error is told as always, and so is a lost answer of other services.
    desk.afterwards, desk.instead = None, _raise(httpx.ConnectError("refused"))
    with pytest.raises(ServerUnavailable):
        service.import_rows(_rows(1))
    desk.instead = _raise(httpx.ReadError("cut"))
    with pytest.raises(WriteOutcomeUnknown):
        desk.backend.service("StudentImportService").import_rows(_rows(1))
    assert [type(error) for error in desk.observer.told] == [
        ServerUnavailable, WriteOutcomeUnknown]


def test_reads_exports_and_a_renewed_sign_in_at_the_same_time(export) -> None:
    backend: RemoteBackend = export.backend
    students, errors = backend.service("StudentService"), []

    def work(number: int) -> None:
        try:
            for turn in range(4):
                if number % 2:
                    target = export.target.with_name(f"{number}-{turn}.zip")
                    RemoteIncomeService(backend).export_incomes_zip(target)
                    assert _content(target) == export.expected
                else:
                    assert students.get_student(export.env.ids.student).id == export.env.ids.student
        except Exception as exc:
            errors.append(exc)

    backend.auth._access_token = "expired"
    threads = [threading.Thread(target=work, args=(number,)) for number in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert errors == []


def test_a_role_without_finance_gets_no_zip_through_the_client(desk, tmp_path) -> None:  # noqa: F811
    desk.backend.login("teacher", PASSWORD)
    for service, method in (
        (RemoteIncomeService, "export_incomes_zip"), (RemoteExpenseService, "export_expenses_zip"),
    ):
        with pytest.raises(PermissionDeniedError):
            getattr(service(desk.backend), method)(tmp_path / "x.zip")
    assert list(tmp_path.glob("*.zip")) == []


def test_no_text_of_the_finance_lists_starts_a_formula(env) -> None:  # noqa: F811
    ids = env.ids
    with env.factory.begin() as db:
        db.get(Student, ids.student).full_name = FORMULA
        db.get(Class, ids.class_).name = FORMULA
        for expense in db.scalars(select(Expense)):
            expense.description = expense.note = expense.paid_by = FORMULA
        for income in db.scalars(select(Income)):
            income.note = income.received_by = FORMULA
    texts = [
        env.result("finance", "IncomeService.export_incomes_csv"),
        env.result("finance", "ExpenseService.export_expenses_csv_text")[0],
        env.result("finance", "OutstandingService.export_outstanding_csv"),
    ]
    for text in texts:
        cells = [cell for row in csv.reader(io.StringIO(text)) for cell in row]
        assert "'" + FORMULA in cells
        assert not [cell for cell in cells if cell.startswith(("=", "+", "@"))]


def test_the_client_needs_no_spreadsheet_pdf_or_window_library() -> None:
    code = (
        "import sys, centermanager.client\n"
        "sys.exit(' '.join(m for m in ('openpyxl', 'reportlab', 'PIL', 'PySide6') "
        "if m in sys.modules) or 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
