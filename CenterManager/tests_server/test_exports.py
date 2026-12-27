"""TECH-110c: the voucher ZIP that the server builds, and what a report may hold."""

from __future__ import annotations

import errno
import hashlib
import io
import json
import logging
import random
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from centermanager.core.stored_files import StorageFullError, StoredFileNotFoundError
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.services.finance_csv_vouchers import (
    VoucherChangedError,
    VoucherExportError,
    VoucherMissingError,
)
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.wire import encode
from centermanager_server.files import exports as file_exports
from centermanager_server.files import storage as file_storage
from test_files import FINANCE_STAFF, _error, _is_refused, env, file_env  # noqa: F401
from test_rpc_writes import ROLES

EXPORTS = {
    "income_vouchers": SimpleNamespace(
        type="INCOME", owner=lambda i: i.income, csv="IncomeService.export_incomes_csv"
    ),
    "expense_vouchers": SimpleNamespace(
        type="EXPENSE", owner=lambda i: i.expense, csv="ExpenseService.export_expenses_csv_text"
    ),
}
KINDS = sorted(EXPORTS)


def _export(env, username: str, kind: str, filters: str | None = None, **by_name):
    return env.client.get(f"/api/v1/exports/{kind}", headers={
        **env.headers(username),
        "X-Export-Filters": json.dumps(encode(by_name)) if filters is None else filters,
    })


def _add_vouchers(env, kind: str, count: int, size: int = 2000) -> dict[str, str]:
    """Stored vouchers of one record: entry name in the ZIP -> SHA-256."""
    expected, case = {}, EXPORTS[kind]
    contents = [random.Random(number).randbytes(size) for number in range(count)]
    rows = []
    for number, content in enumerate(contents):
        stored = f"Finance/{kind}/{number}.pdf"
        env.put(stored, content)
        rows.append(FinanceAttachment(
            entity_type=case.type, entity_id=case.owner(env.ids), stored_path=stored,
            original_filename=f"Biên lai {number}.pdf", mime_type="application/pdf",
            uploaded_at=datetime(2026, 12, 1), size_bytes=size, sha256=hashlib.sha256(content).hexdigest(),
        ))
    for number, id_ in enumerate(env.save(*rows)):
        name = f"vouchers/{case.type}_{case.owner(env.ids)}/{id_}_Biên_lai_{number}.pdf"
        expected[name] = rows[number].sha256
    return expected


def _clear_vouchers(env) -> None:
    """The seeded vouchers have no files."""
    with env.factory() as db:
        db.query(FinanceAttachment).delete()
        db.commit()


@pytest.fixture
def zip_env(env):  # noqa: F811
    _clear_vouchers(env)
    return env


@pytest.mark.parametrize("kind", KINDS)
def test_a_zip_of_200_vouchers_holds_every_file_unchanged(zip_env, kind: str) -> None:
    expected = _add_vouchers(zip_env, kind, 200)
    files = zip_env.files()

    answer = _export(zip_env, "finance", kind)

    assert answer.status_code == 200, answer.text
    assert int(answer.headers["content-length"]) == len(answer.content)
    assert answer.headers["content-type"] == "application/zip"
    assert answer.headers["cache-control"] == "no-store"
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        assert archive.testzip() is None
        names = archive.namelist()
        assert len(names) == 201
        assert {
            name: hashlib.sha256(archive.read(name)).hexdigest()
            for name in names if name != "transactions.csv"
        } == expected
        csv_file = archive.read("transactions.csv").decode("utf-8-sig")
    content = zip_env.result("finance", EXPORTS[kind].csv)
    assert csv_file == (content if isinstance(content, str) else content[0])
    assert zip_env.files() == files  # nothing is left of the temporary file


@pytest.mark.parametrize("kind", KINDS)
def test_the_zip_holds_the_vouchers_of_the_filtered_rows_only(zip_env, kind: str) -> None:
    _add_vouchers(zip_env, kind, 1)
    answer = _export(zip_env, "finance", kind, search_text="không có giao dịch nào như vậy")
    assert answer.status_code == 200, answer.text
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        assert archive.namelist() == ["transactions.csv"]


@pytest.mark.parametrize(("damage", "error"), [
    (lambda path: path.unlink(), VoucherMissingError),
    (lambda path: path.write_bytes(b"%PDF-changed"), VoucherChangedError),
])
@pytest.mark.parametrize("kind", KINDS)
def test_one_missing_or_changed_voucher_cancels_the_whole_zip(
    zip_env, kind: str, damage, error
) -> None:
    _add_vouchers(zip_env, kind, 5)
    damage(zip_env.root / "Finance" / kind / "4.pdf")
    files = zip_env.files()
    answer = _export(zip_env, "finance", kind)
    _is_refused(answer, 409, error)
    # The user learns which voucher to look at, and no path of the server.
    assert "Biên lai 4.pdf" in str(_error(answer))
    assert str(zip_env.files_dir) not in answer.text
    assert zip_env.files() == files


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("kind", KINDS)
def test_only_roles_that_see_finance_get_the_zip(zip_env, kind: str, role: str) -> None:
    answer = _export(zip_env, role, kind)
    if role in FINANCE_STAFF:
        assert answer.status_code == 200, answer.text
    else:
        _is_refused(answer, 403, PermissionDeniedError)


def test_an_export_needs_a_sign_in_and_a_known_kind(zip_env) -> None:
    assert zip_env.client.get("/api/v1/exports/income_vouchers").status_code == 401
    _is_refused(_export(zip_env, "admin", "student_photos"), 404, StoredFileNotFoundError)


@pytest.mark.parametrize("filters", [
    "", "not json", "[]", "[" * 4000, '{"unknown": 1}', '{"student_id": {"$dt": "x"}}',
    '{"destination": "/tmp/x"}',
])
@pytest.mark.parametrize("kind", KINDS)
def test_malformed_filters_are_refused(zip_env, caplog, kind: str, filters: str) -> None:
    answer = _export(zip_env, "finance", kind, filters)
    assert answer.status_code == 422, answer.text
    assert "Traceback" not in caplog.text


def test_the_filters_are_not_logged(zip_env, caplog) -> None:
    with caplog.at_level(logging.INFO):
        assert _export(
            zip_env, "finance", "income_vouchers", search_text="Nguyen-Secret-Name"
        ).status_code == 200
    assert "kind=income_vouchers" in caplog.text
    assert "Secret" not in caplog.text


def test_a_zip_that_leaves_too_little_space_is_not_started(zip_env, monkeypatch) -> None:
    _add_vouchers(zip_env, "income_vouchers", 3)
    free = SimpleNamespace(free=file_storage.MIN_FREE_BYTES + 5000)  # it takes 6000
    monkeypatch.setattr(file_storage.shutil, "disk_usage", lambda _path: free)
    monkeypatch.setattr(
        file_storage, "write_vouchers", lambda *_args, **_kw: pytest.fail("the ZIP was started")
    )
    answer = _export(zip_env, "finance", "income_vouchers")
    _is_refused(answer, 507, StorageFullError)
    assert "ZIP" in str(_error(answer))


def test_a_disk_that_fills_up_meanwhile_stops_the_zip(zip_env, monkeypatch) -> None:
    _add_vouchers(zip_env, "income_vouchers", 3)
    files, left = zip_env.files(), [10**12, 10**12, 0]
    monkeypatch.setattr(
        file_storage.shutil, "disk_usage", lambda _path: SimpleNamespace(free=left.pop(0))
    )
    _is_refused(_export(zip_env, "finance", "income_vouchers"), 507, StorageFullError)
    assert left == [] and zip_env.files() == files

    def full(*_args, **_kwargs) -> None:
        raise OSError(errno.ENOSPC, "No space left on device", "/srv/files/secret")

    monkeypatch.undo()
    monkeypatch.setattr(file_storage, "write_vouchers", full)
    _is_refused(_export(zip_env, "finance", "income_vouchers"), 507, StorageFullError)


def test_a_zip_that_takes_too_long_is_given_up_with_a_reason(zip_env, monkeypatch) -> None:
    """Cloudflare ends a request without a first byte, and the user would not learn why."""
    _add_vouchers(zip_env, "income_vouchers", 5)
    files, now = zip_env.files(), [1000.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], time=time.time)
    monkeypatch.setattr(file_storage, "time", clock)
    monkeypatch.setattr(file_exports, "time", clock)
    seconds, write = 0, file_storage.write_vouchers

    def slow(file, export, root, *, before_each) -> None:
        def after_a_while() -> None:
            now[0] += seconds
            before_each()
        write(file, export, root, before_each=after_a_while)

    monkeypatch.setattr(file_storage, "write_vouchers", slow)
    seconds = 20  # the last of the five begins after 100 seconds
    answer = _export(zip_env, "finance", "income_vouchers")
    _is_refused(answer, 409, VoucherExportError)
    assert "ngắn hơn" in str(_error(answer)) and zip_env.files() == files
    seconds = 17
    assert _export(zip_env, "finance", "income_vouchers").status_code == 200


def test_the_wait_for_other_zips_counts_as_well(zip_env, monkeypatch) -> None:
    _add_vouchers(zip_env, "income_vouchers", 1)
    monkeypatch.setattr(file_exports, "_SECONDS_TO_FIRST_BYTE", 3)
    begun, write, order = threading.Semaphore(0), file_storage.write_vouchers, []

    def slow(*args, **kwargs) -> None:
        order.append(1)
        begun.release()
        if len(order) <= file_exports._AT_ONCE:
            time.sleep(4)
        write(*args, **kwargs)

    monkeypatch.setattr(file_storage, "write_vouchers", slow)
    with ThreadPoolExecutor(3) as pool:
        first = [pool.submit(_export, zip_env, "finance", "income_vouchers") for _ in range(2)]
        for _ in first:
            assert begun.acquire(timeout=20)
        waiting = pool.submit(_export, zip_env, "finance", "income_vouchers")
        _is_refused(waiting.result(30), 409, VoucherExportError)


def test_other_requests_are_answered_while_zips_are_built(zip_env, monkeypatch) -> None:
    waiting = 45  # more than the threads that answer all other requests (40)
    begun, finish = threading.Semaphore(0), threading.Event()
    write = file_storage.write_vouchers
    running, most = [], []

    def slow(*args, **kwargs) -> None:
        running.append(1)
        most.append(len(running))
        begun.release()
        assert finish.wait(60)
        running.pop()
        write(*args, **kwargs)

    monkeypatch.setattr(file_storage, "write_vouchers", slow)
    with ThreadPoolExecutor(waiting + 1) as pool:
        exports = [
            pool.submit(_export, zip_env, "finance", "income_vouchers") for _ in range(waiting)
        ]
        try:
            for _ in range(file_exports._AT_ONCE):
                assert begun.acquire(timeout=20)
            # Until the others have arrived and wait as well.
            assert not begun.acquire(timeout=2)
            other = pool.submit(zip_env.result, "teacher", "StudentService.list_students")
            assert other.result(timeout=10)
            assert not any(export.done() for export in exports)
        finally:
            finish.set()
        assert {export.result(60).status_code for export in exports} == {200}
    assert max(most) == file_exports._AT_ONCE


# --- Reports ------------------------------------------------------------------------


@pytest.mark.parametrize("role", ROLES)
def test_a_report_holds_tuition_only_for_those_who_see_finance(zip_env, role: str) -> None:
    answer = zip_env.rpc(role, "StudentReportService.get_student_report_data", zip_env.ids.student)
    if role not in {"admin", "manager", "teacher"}:  # report.view and student.view
        _is_refused(answer, 403, PermissionDeniedError)
        return
    data = zip_env.result(role, "StudentReportService.get_student_report_data", zip_env.ids.student)
    assert data.total_sessions and data.latest_attendances
    if role == "teacher":
        assert data.tuition is None
        assert "$dec" not in answer.text and "Decimal" not in answer.text
    else:
        assert data.tuition.lines and data.tuition.total_owed + data.tuition.total_prepaid > Decimal(0)


@pytest.mark.parametrize("role", ROLES)
def test_a_lesson_report_needs_lessons_attendance_and_reports(zip_env, role: str) -> None:
    answer = zip_env.rpc(role, "SessionReportService.get_session_report_data", zip_env.ids.session)
    if role in {"admin", "manager", "teacher"}:
        assert answer.status_code == 200, answer.text
    else:
        _is_refused(answer, 403, PermissionDeniedError)


def test_the_export_returns_every_student_in_one_statement(zip_env) -> None:
    from sqlalchemy import event

    seen = []
    engine = zip_env.client.app.state.engine
    listener = lambda _c, _cur, statement, *_a: seen.append(statement)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        rows = zip_env.result("manager", "StudentExportService.list_rows", status="ACTIVE")
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert sum("full_name" in item and "FROM students" in item for item in seen) == 1
    found = zip_env.result("manager", "StudentService.search_students_page", status="ACTIVE", per_page=100)
    assert [row.student_code for row in rows] == [row.student_code for row in found[0]]
    assert len(rows) == found[1] > 20
