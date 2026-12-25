"""TECH-110a (D-019): files are received, kept and returned over HTTP."""

from __future__ import annotations

import ast
import errno
import inspect
import logging
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, unquote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select

from centermanager.core.data_areas import DataArea
from centermanager.core.stored_files import (
    FILE_TYPES,
    MAX_UPLOAD_BYTES,
    FileTooLargeError,
    StorageFullError,
    StoredFileNotFoundError,
    UploadConflictError,
    UploadRejectedError,
)
from centermanager.models.document import Document
from centermanager.models.employee_document import EmployeeDocument
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.models.student import Student
from centermanager.models.teacher_document import TeacherDocument
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.wire import decode, decode_exception
from centermanager_server.app import create_app
from centermanager_server.files import routes as file_routes
from centermanager_server.files import service as file_service
from centermanager_server.files import storage as file_storage
from centermanager_server.files.registry import FILE_KINDS
from centermanager_server.settings import Settings
from test_changes import AREA_OF_TABLE, NO_AREA
from test_rpc_reads import MISSING_ID, TODAY, _Env
from test_rpc_writes import ROLES, _Database

PDF = b"%PDF-1.4\n"
PNG = b"\x89PNG\r\n\x1a\n"
JPG = b"\xff\xd8\xff\xe0"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP = b"PK\x03\x04"
HEADS = {
    "pdf": PDF, "png": PNG, "jpg": JPG, "jpeg": JPG,
    "doc": OLE, "xls": OLE, "docx": ZIP, "xlsx": ZIP,
}

STUDENT_VIEWERS = {"admin", "manager", "teacher", "reception"}
MANAGEMENT = {"admin", "manager"}
FINANCE_STAFF = {"admin", "manager", "finance"}


# The approved table of D-019 as role names, kept apart from the registry: the record
# files are added to here, its model, and who may see and add.
KINDS = {
    "income_voucher": SimpleNamespace(
        owner=lambda i: i.income, model=FinanceAttachment, view=FINANCE_STAFF, add=FINANCE_STAFF,
        types={"pdf", "png", "jpg", "jpeg"},
    ),
    "expense_voucher": SimpleNamespace(
        owner=lambda i: i.expense, model=FinanceAttachment, view=FINANCE_STAFF, add=FINANCE_STAFF,
        types={"pdf", "png", "jpg", "jpeg"},
    ),
    "student_document": SimpleNamespace(
        owner=lambda i: i.student, model=Document, view=STUDENT_VIEWERS, add=STUDENT_VIEWERS,
        types=set(HEADS),
    ),
    "student_photo": SimpleNamespace(
        owner=lambda i: i.student, model=Student, view=STUDENT_VIEWERS, add=STUDENT_VIEWERS,
        types={"png", "jpg", "jpeg"},
    ),
    "teacher_document": SimpleNamespace(
        owner=lambda i: i.teacher, model=TeacherDocument, view=STUDENT_VIEWERS, add=MANAGEMENT,
        types=set(HEADS),
    ),
    # The profile of somebody else. The own one has a test of its own.
    "employee_document": SimpleNamespace(
        owner=lambda i: i.employee, model=EmployeeDocument, view=MANAGEMENT, add=MANAGEMENT,
        types=set(HEADS),
    ),
}
# Kinds whose upload id is what makes a repetition recognisable.
BY_UPLOAD_ID = sorted(set(KINDS) - {"income_voucher", "expense_voucher"})
VOUCHERS = ["income_voucher", "expense_voucher"]
LOST = "the connection to secret-host was lost"


class _FileEnv(_Env):
    def __init__(self, client, database: _Database, files_dir: Path) -> None:
        super().__init__(client, database.factory, database.ids)
        self.database = database
        self.files_dir = files_dir
        self.root = files_dir / "Attachment"

    def headers(self, username: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(username)}"}

    def owner(self, kind: str) -> int:
        return KINDS[kind].owner(self.ids)

    def upload(
        self, username: str, kind: str, content: bytes = PNG, name: str = "photo.png",
        *, owner: int | None = None, upload_id: str | None = None, **texts: str,
    ):
        return self.client.post(
            f"/api/v1/files/{kind}/{self.owner(kind) if owner is None else owner}",
            headers=self.headers(username),
            files={"file": (name, content)},
            data={"upload_id": upload_id or str(uuid.uuid4()), **texts},
        )

    def add(self, kind: str, *args, username: str = "admin", **kwargs):
        """The saved row. For a photo it is the student, whose id is the photo's too."""
        response = self.upload(username, kind, *args, **kwargs)
        assert response.status_code == 200, response.text
        return decode(response.json()["result"])

    def download(self, username: str, kind: str, file_id: int):
        return self.client.get(
            f"/api/v1/files/{kind}/{file_id}", headers=self.headers(username)
        )

    def files(self) -> dict[str, bytes]:
        """Everything in the volume, unfinished files included."""
        return {
            path.relative_to(self.files_dir).as_posix(): path.read_bytes()
            for path in self.files_dir.rglob("*") if path.is_file()
        }

    def count(self, model) -> int:
        with self.factory() as db:
            return db.scalar(select(func.count()).select_from(model))

    def put(self, stored: str, content: bytes) -> None:
        """A file that was there before, as when the data were moved to the server."""
        path = self.root / stored
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def save(self, *rows) -> list[int]:
        with self.factory() as db:
            db.add_all(rows)
            db.commit()
            return [row.id for row in rows]


@pytest.fixture(scope="module")
def file_env(tmp_path_factory):
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for file tests.")
    admin_engine = create_engine(configured_url)
    database = _Database(admin_engine, configured_url)
    files_dir = tmp_path_factory.mktemp("volume")
    try:
        app = create_app(Settings(
            _env_file=None, database_url=database.url,
            jwt_secret="test-only-secret-with-at-least-32-characters",
            min_client_version="1.2.0", files_dir=files_dir,
        ))
        with TestClient(app, raise_server_exceptions=False) as client:
            env = _FileEnv(client, database, files_dir)
            for username in (*ROLES, "staff_a", "no_reads"):
                env.token(username)
            database.snapshot()
            yield env
    finally:
        database.drop()
        admin_engine.dispose()


@pytest.fixture
def env(file_env):
    file_env.database.restore()
    for path in file_env.files_dir.rglob("*"):
        if path.is_symlink() or path.is_file():
            path.unlink()
    return file_env


def _error(response) -> Exception:
    return decode_exception(response.json()["error"])


def _is_refused(response, status: int, error: type[Exception]) -> None:
    assert response.status_code == status, response.text
    assert type(_error(response)) is error


def _service(env, name: str):
    return env.client.app.state.rpc_registry._services[name]


# --- The table of kinds -------------------------------------------------------------


def test_every_kind_is_declared_with_its_permissions_areas_and_types(file_env) -> None:
    assert set(FILE_KINDS) == set(KINDS)
    assert set(file_service._handlers(file_env.client.app.state.rpc_registry._services)) == set(KINDS)
    for name, kind in FILE_KINDS.items():
        assert kind.areas and kind.areas <= set(DataArea), name
        assert kind.suffixes == {f".{item}" for item in KINDS[name].types}, name
    assert {f".{item}" for item in HEADS} == set(FILE_TYPES)


def test_a_kind_without_a_declaration_does_not_exist(env, monkeypatch) -> None:
    unknown = env.upload("admin", "report", owner=1)
    _is_refused(unknown, 404, StoredFileNotFoundError)
    _is_refused(env.download("admin", "report", 1), 404, StoredFileNotFoundError)
    # A handler alone does not open a kind.
    monkeypatch.setattr(file_service, "FILE_KINDS", {
        name: kind for name, kind in FILE_KINDS.items() if name != "student_document"
    })
    _is_refused(env.upload("admin", "student_document"), 404, StoredFileNotFoundError)
    assert env.files() == {}


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_an_upload_reaches_the_other_sessions_with_its_areas(env, kind: str) -> None:
    def heard(username: str, since: str | None = None) -> dict:
        return env.client.get(
            "/api/v1/changes", params={"since": since} if since else {},
            headers=env.headers(username),
        ).json()

    def tables() -> dict:
        return {name: digest for name, *digest in env.database.fingerprint()}

    mark, before = heard("teacher")["mark"], tables()
    upload_id = str(uuid.uuid4())
    env.add(kind, upload_id=upload_id)

    changed = {name for name, digest in tables().items() if digest != before[name]}
    assert {AREA_OF_TABLE[name] for name in changed - NO_AREA} == FILE_KINDS[kind].areas
    told = heard("teacher", mark)
    assert (told["all"], told["areas"]) == (False, sorted(FILE_KINDS[kind].areas))
    assert heard("admin", mark)["areas"] == []
    # Nothing new is saved when the same upload is sent again, or when it is refused.
    env.add(kind, upload_id=upload_id)
    assert env.upload("admin", kind, b"", "empty.png").status_code == 422
    assert heard("teacher", told["mark"])["areas"] == []


# --- Permissions --------------------------------------------------------------------


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_each_role_adds_to_and_reads_exactly_what_was_approved(env, kind: str, role: str) -> None:
    row = env.add(kind)
    case, files = KINDS[kind], env.files()
    rows = env.database.fingerprint()

    read = env.download(role, kind, row.id)
    added = env.upload(role, kind, PNG + b"another", "other.png")

    if role in case.view:
        assert (read.status_code, read.content) == (200, PNG)
    else:
        _is_refused(read, 404, StoredFileNotFoundError)
    if role in case.add:
        assert added.status_code == 200, added.text
        assert PNG + b"another" in env.files().values()
    else:
        # Who may see the record hears why; for the others it does not exist.
        _is_refused(added, *(
            (403, PermissionDeniedError) if role in case.view else (404, StoredFileNotFoundError)
        ))
        assert env.files() == files
        assert env.database.fingerprint() == rows


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_a_record_that_may_not_be_seen_looks_like_one_that_does_not_exist(env, kind: str) -> None:
    file_id = env.add(kind).id

    def answers(username: str, owner: int, file: int) -> list:
        responses = (env.upload(username, kind, owner=owner), env.download(username, kind, file))
        return [
            (item.status_code, item.json()["error"], sorted(item.headers)) for item in responses
        ]

    outsider = "no_reads"
    hidden = answers(outsider, env.owner(kind), file_id)
    assert hidden == answers(outsider, MISSING_ID, MISSING_ID)
    assert hidden == answers("admin", MISSING_ID, MISSING_ID)
    assert {status for status, *_ in hidden} == {404}


def test_an_employee_adds_to_and_reads_the_own_profile_only(env) -> None:
    kind = "employee_document"
    own = decode(env.upload("staff_a", kind, owner=env.ids.own_employee).json()["result"])
    assert env.download("staff_a", kind, own.id).content == PNG
    other = env.add(kind)
    _is_refused(env.upload("staff_a", kind), 404, StoredFileNotFoundError)
    _is_refused(env.download("staff_a", kind, other.id), 404, StoredFileNotFoundError)


def test_files_need_a_sign_in(env) -> None:
    path = f"/api/v1/files/student_document/{env.ids.student}"
    assert env.client.get(path).status_code == 401
    refused = env.client.post(path, files={"file": ("a.png", PNG)})
    assert refused.status_code == 401
    assert env.files() == {}


@pytest.mark.parametrize("kind", ["student_photo", "student_document"])
def test_the_answer_to_an_upload_obeys_the_limits_of_the_caller(env, kind: str) -> None:
    """The events and the row travel through the same filter as in an RPC."""
    body = env.upload("teacher", kind).json()
    assert body.keys() == {"result", "events", "request_id"}
    assert [type(decode(event)).__name__ for event in body["events"]] == (
        ["StudentUpdated"] if kind == "student_photo" else []
    )


@pytest.mark.parametrize("kind", VOUCHERS)
def test_a_voucher_can_be_added_in_a_closed_period(env, kind: str) -> None:
    env.save(FinancialSettlement(
        finance_period_start=env.ids.lesson_day.replace(day=1), finance_period_end=TODAY,
        status="CONFIRMED", confirmed_at=datetime(2026, 1, 1),
    ))
    assert env.result("finance", "FinancePeriodService.is_period_closed", env.ids.lesson_day)
    env.add(kind, username="finance")


# --- Names and content --------------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_accepted_type_comes_back_byte_for_byte(env, kind: str) -> None:
    every_byte = bytes(range(256)) * 700
    for number, suffix in enumerate(sorted(KINDS[kind].types)):
        if number and kind in VOUCHERS:
            env.database.restore()  # five vouchers at most
        content = HEADS[suffix] + every_byte + suffix.encode()
        row = env.add(kind, content, f"Tài liệu.{suffix.upper()}")
        response = env.download("admin", kind, row.id)
        assert response.content == content
        assert response.headers["content-length"] == str(len(content))
        assert response.headers["content-type"] == FILE_TYPES[f".{suffix}"].mime
        assert response.headers["content-disposition"].startswith("attachment;")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "no-store"


def test_a_file_of_exactly_five_megabytes_is_accepted(env) -> None:
    content = PDF.ljust(MAX_UPLOAD_BYTES, b"x")
    row = env.add("student_document", content, "scan.pdf")
    assert env.download("admin", "student_document", row.id).content == content


NAMES = {
    "Bảng điểm của Nguyễn Văn Ánh.png": "Bảng điểm của Nguyễn Văn Ánh.png",
    "../../../etc/cron.d/x.png": "x.png",
    "..\\..\\Windows\\x.png": "x.png",
    "/etc/x.png": "x.png",
    "C:\\Users\\An\\x.png": "x.png",
    "a" * 400 + ".png": "a" * 251 + ".png",
    "CON.png": "CON.png",
    # httpx sends a quotation mark in a name as %22.
    'x;y="z".png': "x;y=%22z%22.png",
}


@pytest.mark.parametrize("kind", sorted(set(KINDS) - {"student_photo"}))
def test_the_name_of_a_file_never_chooses_where_it_is_stored(env, kind: str) -> None:
    outside = set(env.files_dir.parent.iterdir())
    for number, (sent, kept) in enumerate(NAMES.items()):
        if kind in VOUCHERS:
            env.database.restore()
        content = PNG + bytes([number])
        row = env.add(kind, content, sent)
        assert (getattr(row, "file_name", None) or row.original_filename) == kept
        answer = env.download("admin", kind, row.id)
        assert answer.content == content
        disposition = answer.headers["content-disposition"]
        assert unquote(disposition.partition("''")[2]) == kept
        assert "\"" not in disposition and disposition.count(";") == 1
    stored = env.files()
    # One file for each name: nothing was overwritten, and no name is on the disk.
    assert len(stored) == len(NAMES)
    assert all(
        path.startswith(("Attachment/Uploads/", "Attachment/Finance/")) and path.isascii()
        and len(path) < 120 for path in stored
    )
    assert set(env.files_dir.parent.iterdir()) == outside


def test_two_files_of_the_same_name_are_two_files(env) -> None:
    rows = [env.add("student_document", PNG + bytes([n]), "form.png") for n in range(2)]
    assert [env.download("admin", "student_document", row.id).content for row in rows] == [
        PNG + b"\0", PNG + b"\1"
    ]


def test_the_type_and_the_description_are_kept_where_the_record_has_them(env) -> None:
    texts = {"document_type": "Hợp đồng", "description": "Bản ký tháng 12"}
    student = env.add("student_document", **texts)
    teacher = env.add("teacher_document", **texts)
    employee = env.add("employee_document", **texts)
    assert (student.document_type, student.description) == tuple(texts.values())
    assert (teacher.document_type, teacher.description) == tuple(texts.values())
    assert (employee.document_type, employee.notes) == tuple(texts.values())
    for kind in (*VOUCHERS, "student_photo"):
        _is_refused(env.upload("admin", kind, **texts), 422, UploadRejectedError)


# --- What is refused ----------------------------------------------------------------


def _refusals() -> dict:
    too_large = PDF.ljust(MAX_UPLOAD_BYTES + 1, b"x")
    return {
        "a program named pdf": (b"MZ\x90\0", "setup.pdf", 422, UploadRejectedError),
        "a program": (b"MZ\x90\0", "setup.exe", 422, UploadRejectedError),
        "a page": (b"<html>", "page.html", 422, UploadRejectedError),
        "a type of its own kind in another name": (PNG, "photo.pdf", 422, UploadRejectedError),
        "no suffix": (PDF, "scan", 422, UploadRejectedError),
        "no content": (b"", "scan.pdf", 422, UploadRejectedError),
        "one byte too many": (too_large, "scan.pdf", 413, FileTooLargeError),
        "far too much": (PDF + b"x" * 8_000_000, "scan.pdf", 413, FileTooLargeError),
    }


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_a_file_that_breaks_a_limit_leaves_nothing_behind(env, kind: str) -> None:
    before = env.database.fingerprint()
    for content, name, status, error in _refusals().values():
        _is_refused(env.upload("admin", kind, content, name), status, error)
    assert env.files() == {}
    assert env.database.fingerprint() == before


def test_documents_are_no_vouchers_and_no_photos(env) -> None:
    for kind in (*VOUCHERS, "student_photo"):
        _is_refused(env.upload("admin", kind, ZIP, "list.xlsx"), 422, UploadRejectedError)
    _is_refused(env.upload("admin", "student_photo", PDF, "scan.pdf"), 422, UploadRejectedError)


def _raw(content: bytes, *, upload_id: str | None = None, name: str = "scan.pdf") -> tuple[bytes, str]:
    boundary = "b" + uuid.uuid4().hex
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="upload_id"\r\n\r\n'
        f'{upload_id or uuid.uuid4()}\r\n--{boundary}\r\nContent-Disposition: form-data; '
        f'name="file"; filename="{name}"\r\n\r\n'
    ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def _send(env, body, content_type: str, **headers: str):
    return env.client.post(
        f"/api/v1/files/student_document/{env.ids.student}", content=body,
        headers={**env.headers("admin"), "Content-Type": content_type, **headers},
    )


def test_a_body_without_a_declared_length_is_counted_while_it_arrives(env) -> None:
    def in_blocks(body: bytes, sent: list[int]):
        for start in range(0, len(body), 65536):
            sent.append(len(body[start:start + 65536]))
            yield body[start:start + 65536]

    sent: list[int] = []
    small, content_type = _raw(PDF * 1000)
    accepted = _send(env, in_blocks(small, sent), content_type)
    assert "content-length" not in accepted.request.headers
    assert accepted.status_code == 200, accepted.text
    files = env.files()

    for size in (MAX_UPLOAD_BYTES + 1, 4 * MAX_UPLOAD_BYTES):
        body, content_type = _raw(PDF.ljust(size, b"x"))
        refused = _send(env, in_blocks(body, sent), content_type)
        assert "content-length" not in refused.request.headers
        _is_refused(refused, 413, FileTooLargeError)
    assert env.files() == files


def test_a_false_content_length_does_not_open_the_limit(env, monkeypatch) -> None:
    # Servers in front may pass any header on; the count must decide alone.
    monkeypatch.setattr(file_routes, "_MAX_BODY_BYTES", 1000)
    body, content_type = _raw(PDF.ljust(5000, b"x"))
    _is_refused(_send(env, iter([body]), content_type, **{"Content-Length": "10"}), 413, FileTooLargeError)
    assert env.files() == {}


@pytest.mark.parametrize("change", [
    "no file", "no upload id", "bad upload id", "another field", "two files", "file as text",
    "not multipart", "broken", "long text", "long type", "nul",
])
def test_a_malformed_request_is_refused(env, change: str) -> None:
    url = f"/api/v1/files/student_document/{env.ids.student}"
    good = {"upload_id": str(uuid.uuid4())}
    file = {"file": ("a.png", PNG)}
    request = {
        "no file": {"files": {"other": ("a.png", PNG)}, "data": good},
        "no upload id": {"files": file},
        "bad upload id": {"files": file, "data": {"upload_id": "../x"}},
        "another field": {"files": file, "data": {**good, "file_path": "x"}},
        "two files": {"files": [("file", ("a.png", PNG)), ("file", ("b.png", PNG))], "data": good},
        "file as text": {"files": {"x": (None, "y")}, "data": {**good, "file": "text"}},
        "not multipart": {"json": good},
        "broken": {"content": b"--b\r\nnonsense", "headers": {
            "Content-Type": "multipart/form-data; boundary=b"}},
        "long text": {"files": file, "data": {**good, "description": "x" * 100_000}},
        "long type": {"files": file, "data": {**good, "document_type": "x" * 51}},
        "nul": {"files": file, "data": {**good, "description": "a\0b"}},
    }[change]
    headers = {**env.headers("admin"), **request.pop("headers", {})}
    _is_refused(env.client.post(url, headers=headers, **request), 422, UploadRejectedError)
    assert env.files() == {}


@pytest.mark.parametrize("record", ["0", "-1", "abc", str(2**31), "1.5"])
def test_a_record_number_that_cannot_exist_is_refused(env, record: str) -> None:
    url = f"/api/v1/files/student_document/{record}"
    assert env.client.get(url, headers=env.headers("admin")).status_code == 422
    assert env.client.post(
        url, headers=env.headers("admin"), files={"file": ("a.png", PNG)}
    ).status_code == 422


# --- Space on the disk --------------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_uploads_stop_and_downloads_go_on_when_the_disk_is_almost_full(
    env, monkeypatch, kind: str
) -> None:
    row, files = env.add(kind), env.files()
    free = SimpleNamespace(free=file_storage.MIN_FREE_BYTES - 1)
    monkeypatch.setattr(file_storage.shutil, "disk_usage", lambda _path: free)
    refused = env.upload("admin", kind, PNG + b"2")
    _is_refused(refused, 507, StorageFullError)
    assert "dung lượng" in str(_error(refused))
    assert env.files() == files
    assert env.download("admin", kind, row.id).content == PNG
    free.free += 1
    assert env.upload("admin", kind, PNG + b"2").status_code == 200


def test_a_disk_that_fills_up_during_the_upload_is_reported_the_same_way(env, monkeypatch) -> None:
    def full(*_args) -> None:
        raise OSError(errno.ENOSPC, "No space left on device", "/srv/files/secret")

    monkeypatch.setattr("centermanager.core.stored_files.os.replace", full)
    for kind in KINDS:
        _is_refused(env.upload("admin", kind), 507, StorageFullError)
    assert env.files() == {}


# --- Repetitions and conflicts ------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_the_same_upload_sent_again_gives_the_first_record(env, kind: str) -> None:
    upload_id = str(uuid.uuid4())
    first = env.add(kind, upload_id=upload_id)
    rows, files = env.database.fingerprint(), env.files()
    again = env.add(kind, upload_id=upload_id.upper())
    assert again.id == first.id
    assert env.database.fingerprint() == rows
    assert env.files() == files


@pytest.mark.parametrize("kind", BY_UPLOAD_ID)
def test_an_upload_id_stays_with_its_content_and_its_record(env, kind: str) -> None:
    upload_id = str(uuid.uuid4())
    env.add(kind, upload_id=upload_id)
    files = env.files()
    another_owner = {
        "student_document": env.ids.withdrawn, "student_photo": env.ids.withdrawn,
        "teacher_document": env.save(_teacher())[0], "employee_document": env.ids.free_employee,
    }[kind]
    rows = env.database.fingerprint()
    for change in (
        {"content": PNG + b"other"},
        {"content": JPG, "name": "photo.jpg"},
        {"owner": another_owner},
    ):
        _is_refused(env.upload("admin", kind, upload_id=upload_id, **change), 409, UploadConflictError)
    assert env.database.fingerprint() == rows
    assert env.files() == files


def _teacher():
    from centermanager.models.teacher import Teacher

    return Teacher(teacher_code="TCH900", full_name="Teacher Other", status="ACTIVE")


def test_records_never_share_a_file_except_vouchers(env) -> None:
    students = (env.ids.student, env.ids.withdrawn)
    documents = [env.add("student_document", owner=owner) for owner in students]
    assert len({row.file_path for row in documents}) == 2
    vouchers = [env.add(kind) for kind in VOUCHERS]
    assert len({row.stored_path for row in vouchers}) == 1
    assert len(env.files()) == 3


def _together(count: int, call) -> list:
    barrier = threading.Barrier(count, timeout=20)

    def run(number: int):
        barrier.wait()
        return call(number)

    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(run, range(count)))


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_ten_requests_with_one_upload_id_give_one_record(env, kind: str) -> None:
    upload_id = str(uuid.uuid4())
    before = env.count(KINDS[kind].model)
    answers = _together(10, lambda _n: env.upload("admin", kind, upload_id=upload_id))
    assert [answer.status_code for answer in answers] == [200] * 10
    assert len({decode(answer.json()["result"]).id for answer in answers}) == 1
    assert env.count(KINDS[kind].model) == before + (kind != "student_photo")
    assert list(env.files().values()) == [PNG]


def test_one_upload_id_for_two_people_at_once_goes_to_one_of_them(env) -> None:
    owners = (env.ids.student, env.ids.withdrawn)
    upload_id = str(uuid.uuid4())
    answers = _together(10, lambda n: env.upload(
        "admin", "student_document", upload_id=upload_id, owner=owners[n % 2]
    ))
    assert sorted(answer.status_code for answer in answers) == [200] * 5 + [409] * 5
    assert len(env.files()) == 1


@pytest.mark.parametrize("kind", VOUCHERS)
def test_ten_people_adding_to_one_record_leave_five_vouchers(env, kind: str) -> None:
    before = env.count(FinanceAttachment)
    entity = kind.split("_")[0].upper()
    there = env.result("admin", "FinanceAttachmentService.count_for", entity, [env.owner(kind)])
    room = 5 - there.get(env.owner(kind), 0)
    answers = _together(10, lambda n: env.upload("finance", kind, PNG + bytes([n])))
    assert sorted(answer.status_code for answer in answers) == [200] * room + [422] * (10 - room)
    assert env.count(FinanceAttachment) == before + room
    assert len(env.files()) == room
    counts = env.result("finance", "FinanceAttachmentService.count_for", entity, [env.owner(kind)])
    assert counts == {env.owner(kind): 5}


def test_two_photos_at_once_leave_one_file(env) -> None:
    answers = _together(6, lambda n: env.upload("admin", "student_photo", PNG + bytes([n])))
    assert {answer.status_code for answer in answers} == {200}
    kept = env.download("admin", "student_photo", env.ids.student).content
    assert list(env.files().values()) == [kept]


# --- Failures halfway ---------------------------------------------------------------


@pytest.fixture
def broken_commit(env, monkeypatch):
    """The next commit of a service fails, as when the database goes away."""
    from sqlalchemy.orm import Session

    commit = Session.commit

    def install(*, after: bool = False) -> None:
        def fail(session) -> None:
            monkeypatch.setattr(Session, "commit", commit)
            if after:
                commit(session)
            raise RuntimeError(LOST)

        monkeypatch.setattr(Session, "commit", fail)

    return install


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_a_failed_commit_leaves_neither_a_row_nor_a_file(env, broken_commit, kind: str) -> None:
    rows, upload_id = env.database.fingerprint(), str(uuid.uuid4())
    broken_commit()
    failed = env.upload("admin", kind, upload_id=upload_id)
    assert failed.status_code == 500
    assert failed.json()["error"] == {"type": "INTERNAL_ERROR"}
    assert env.files() == {}
    assert env.database.fingerprint() == rows
    # The user presses the button again.
    row = env.add(kind, upload_id=upload_id)
    assert env.download("admin", kind, row.id).content == PNG


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_a_commit_whose_answer_was_lost_keeps_its_file(env, broken_commit, kind: str) -> None:
    upload_id = str(uuid.uuid4())
    broken_commit(after=True)
    assert env.upload("admin", kind, upload_id=upload_id).status_code == 500
    files = env.files()
    assert list(files.values()) == [PNG]
    row = env.add(kind, upload_id=upload_id)
    assert env.download("admin", kind, row.id).content == PNG
    assert env.files() == files


def test_a_failed_voucher_does_not_take_the_file_of_another(env, broken_commit) -> None:
    income = env.add("income_voucher")
    broken_commit()
    assert env.upload("admin", "expense_voucher").status_code == 500
    assert env.download("admin", "income_voucher", income.id).content == PNG


def test_a_failed_photo_keeps_the_old_one(env, broken_commit) -> None:
    env.add("student_photo")
    broken_commit()
    assert env.upload("admin", "student_photo", PNG + b"new").status_code == 500
    assert env.download("admin", "student_photo", env.ids.student).content == PNG
    assert list(env.files().values()) == [PNG]


def test_a_saved_upload_whose_answer_cannot_be_encoded_says_so(env, monkeypatch) -> None:
    def refuse(*_args, **_kwargs):
        raise ValueError("cannot be encoded")

    monkeypatch.setattr(file_routes, "wire_encode", refuse)
    response = env.upload("admin", "student_document")
    assert response.status_code == 500
    assert response.json()["error"] == {"type": "WRITE_RESULT_LOST"}
    assert list(env.files().values()) == [PNG]


# --- Deleting -----------------------------------------------------------------------


DELETIONS = {
    "student_document": "StudentDocumentService.delete_document",
    "teacher_document": "TeacherDocumentService.delete_document",
    "student_photo": "StudentService.remove_profile_image",
}


@pytest.mark.parametrize("kind", sorted(DELETIONS))
def test_a_file_is_deleted_after_the_commit_and_not_before(env, broken_commit, kind: str) -> None:
    file_id = env.add(kind).id
    broken_commit()
    assert env.rpc("admin", DELETIONS[kind], file_id).status_code == 500
    assert env.download("admin", kind, file_id).content == PNG

    env.result("admin", DELETIONS[kind], file_id)
    assert env.files() == {}
    _is_refused(env.download("admin", kind, file_id), 404, StoredFileNotFoundError)


def test_a_new_photo_replaces_the_file_of_the_old_one(env) -> None:
    env.add("student_photo")
    env.add("student_photo", JPG, "new.jpg")
    assert list(env.files().values()) == [JPG]
    answer = env.download("admin", "student_photo", env.ids.student)
    assert answer.content == JPG
    assert quote("HS-MAIN.jpg") in answer.headers["content-disposition"]


def test_a_removed_voucher_is_hidden_and_its_file_stays(env) -> None:
    row = env.add("income_voucher")
    env.result("finance", "FinanceAttachmentService.remove_attachment", row.id)
    listed = env.result(
        "finance", "FinanceAttachmentService.list_attachments", "INCOME", env.ids.income
    )
    assert row.id not in {item.id for item in listed}
    assert list(env.files().values()) == [PNG]
    _is_refused(env.download("finance", "income_voucher", row.id), 404, StoredFileNotFoundError)


def test_a_voucher_is_not_found_under_the_other_kind(env) -> None:
    row = env.add("income_voucher")
    _is_refused(env.download("admin", "expense_voucher", row.id), 404, StoredFileNotFoundError)


# --- Files from before --------------------------------------------------------------


OLD_PATHS = [
    r"Attachment\Employees\EMP-00001\CV\old.pdf",
    r"Attachments\Employees\EMP-00001\CV\old.pdf",
    "Attachment/Employees/EMP-00001/CV/old.pdf",
    r"Employees\EMP-00001/CV\old.pdf",
]


@pytest.mark.parametrize("stored", OLD_PATHS)
def test_a_path_written_on_windows_opens_on_the_server(env, stored: str) -> None:
    env.put("Employees/EMP-00001/CV/old.pdf", PDF)
    document, = env.save(EmployeeDocument(
        employee_id=env.ids.employee, original_filename="Hồ sơ.pdf", relative_path=stored,
        uploaded_at=datetime(2026, 1, 1),
    ))
    assert env.download("admin", "employee_document", document).content == PDF


def test_a_file_that_breaks_the_new_limits_stays_readable(env) -> None:
    large = b"<html>" + b"x" * (MAX_UPLOAD_BYTES + 10)
    env.put("HS-MAIN/old.html", large)
    document, = env.save(Document(
        student_id=env.ids.student, file_name="old.html", file_path="HS-MAIN/old.html"
    ))
    answer = env.download("teacher", "student_document", document)
    assert answer.content == large
    # Never as a page the browser would run.
    assert answer.headers["content-type"] == "application/octet-stream"


@pytest.mark.parametrize("stored", [
    "../outside.pdf", r"..\outside.pdf", "a/../../outside.pdf", "Attachment/../../outside.pdf",
    "link/outside.pdf", "link.pdf", "", ".", "Attachment", "{absolute}",
])
def test_a_stored_path_never_leads_outside(env, tmp_path, stored: str) -> None:
    secret = tmp_path / "outside.pdf"
    secret.write_bytes(PDF)
    (env.files_dir / "outside.pdf").write_bytes(PDF)
    (env.root / "link").symlink_to(tmp_path)
    (env.root / "link.pdf").symlink_to(secret)
    stored = stored.format(absolute=secret)
    document, teacher_document = env.save(
        Document(student_id=env.ids.student, file_name="a.pdf", file_path=stored),
        TeacherDocument(teacher_id=env.ids.teacher, file_name="a.pdf", file_path=stored),
    )
    _is_refused(env.download("admin", "student_document", document), 404, StoredFileNotFoundError)
    # Deleting the row is possible, and leaves the file outside alone.
    env.result("admin", "StudentDocumentService.delete_document", document)
    env.result("admin", "TeacherDocumentService.delete_document", teacher_document)
    assert secret.exists() and (env.files_dir / "outside.pdf").exists()


def test_a_row_whose_file_is_missing_is_not_found(env) -> None:
    for kind, file_id in (
        ("student_document", env.ids.document), ("teacher_document", env.ids.teacher_document),
        ("income_voucher", env.ids.voucher), ("student_photo", env.ids.student),
    ):
        _is_refused(env.download("admin", kind, file_id), 404, StoredFileNotFoundError)


# --- The log ------------------------------------------------------------------------


def test_the_log_names_neither_files_nor_paths_nor_content(env, broken_commit, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    name, content = "Benh-an-Nguyen-Van-A.png", PNG + b"content-of-the-file"
    for kind in KINDS:
        file_id = env.add(kind, content, name).id
        env.download("admin", kind, file_id)
        env.upload("admin", kind, b"MZ-content-of-the-file", name)
        env.upload("no_reads", kind, content, name)
        broken_commit()
        env.upload("admin", kind, content + b"2", name)
        if kind in DELETIONS:
            env.result("admin", DELETIONS[kind], file_id)
    ours = [
        record for record in caplog.records
        if not record.name.startswith(("sqlalchemy", "httpx", "httpcore", "python_multipart"))
    ]
    lines = [record for record in ours if record.getMessage().startswith("File ")]
    assert {"outcome=success", "outcome=error_422", "outcome=error_404", "outcome=error_500"} <= {
        word for record in lines for word in record.getMessage().split()
    }
    text = "\n".join(caplog.handler.format(record) for record in ours)
    for secret in ("Benh-an", "content-of-the-file", "secret-host", str(env.files_dir), "Uploads/"):
        assert secret not in text, secret


# --- Work outside the event loop ----------------------------------------------------


def test_a_slow_disk_does_not_hold_up_other_requests(env, monkeypatch) -> None:
    """Saving happens in a worker thread; the event loop goes on answering."""
    storing, answered = threading.Event(), threading.Event()
    store = file_service.FileService.add

    def slow(self, *args):
        storing.set()
        assert answered.wait(20), "no other request was answered in the meantime"
        return store(self, *args)

    monkeypatch.setattr(file_service.FileService, "add", slow)
    with ThreadPoolExecutor(1) as pool:
        upload = pool.submit(env.upload, "admin", "student_document")
        assert storing.wait(20)
        assert env.client.get("/api/v1/health").status_code == 200
        answered.set()
        assert upload.result(20).status_code == 200


def test_the_endpoint_calls_nothing_that_blocks_in_its_coroutines() -> None:
    """``open``, ``read`` and service calls stay in functions given to the threadpool."""
    tree = ast.parse(inspect.getsource(file_routes))
    blocking = {"received", "require_space", "require_upload", "add", "open", "_read_form"}
    found = []

    def visit(node: ast.AST, in_coroutine: bool) -> None:
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef, ast.Lambda)):
            in_coroutine = isinstance(node, ast.AsyncFunctionDef)
        if in_coroutine and isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            if name in blocking:
                found.append(name)
        for child in ast.iter_child_nodes(node):
            visit(child, in_coroutine)

    visit(tree, False)
    assert found == []


# --- The volume ---------------------------------------------------------------------


def test_the_server_does_not_start_without_its_folder(tmp_path) -> None:
    with pytest.raises(RuntimeError, match="CM_SERVER_FILES_DIR"):
        file_storage.FileStorage(tmp_path / "missing")
    storage = file_storage.FileStorage(tmp_path)
    assert storage.attachments_root == tmp_path / "Attachment"


def test_what_a_killed_server_left_is_deleted_at_the_next_start(tmp_path) -> None:
    file_storage.FileStorage(tmp_path)
    old, new = tmp_path / "arriving" / "old", tmp_path / "arriving" / "new"
    kept = tmp_path / "Attachment" / "old"
    for path in (old, new, kept):
        path.write_bytes(b"x")
    for path in (old, kept):
        os.utime(path, (0, 0))
    file_storage.FileStorage(tmp_path)
    assert not old.exists() and new.exists() and kept.exists()
