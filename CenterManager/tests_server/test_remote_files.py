"""TECH-110b: the desktop's side of the file endpoint, without Qt, on the real server."""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from centermanager.client import (
    AuthClient,
    MemoryTokenStore,
    RemoteBackend,
    RemoteEmployeeDocumentService,
    RemoteFinanceAttachmentService,
    RemoteHTTPError,
    RemoteStudentDocumentService,
    RemoteStudentService,
    RemoteTeacherDocumentService,
    ServerUnavailable,
    WriteOutcomeUnknown,
)
from centermanager.core.private_files import PrivateFiles
from centermanager.client.progress import watch_progress
from centermanager.core.stored_files import (
    MAX_UPLOAD_BYTES,
    FileTooLargeError,
    StorageFullError,
    StoredFileNotFoundError,
    UploadConflictError,
    UploadRejectedError,
)
from centermanager.events.student_events import StudentUpdated
from centermanager.services.permission_service import PermissionDeniedError
from test_files import (  # noqa: F401  (fixtures)
    JPG,
    KINDS,
    PDF,
    PNG,
    env,
    file_env,
)
from test_remote_backend import RecordingTransport
from test_rpc_reads import MISSING_ID, PASSWORD


class _Observer:
    def __init__(self) -> None:
        self.told: list[Exception | None] = []

    def may_send(self) -> bool:
        return True

    def call_succeeded(self) -> None:
        self.told.append(None)

    def call_failed(self, error: Exception) -> None:
        self.told.append(error)


@pytest.fixture
def desk(env, tmp_path):  # noqa: F811
    """A signed-in desktop; ``broken`` answers in place of the server, or after it."""
    limiter = env.client.app.state.login_rate_limiter
    limiter._by_ip.clear()
    limiter._by_username.clear()
    transport = RecordingTransport(env.client)
    observer, events = _Observer(), []
    backend = RemoteBackend(
        AuthClient(transport, MemoryTokenStore()), "1.2.0",
        event_dispatcher=SimpleNamespace(publish=events.append), observer=observer,
    )
    folder = PrivateFiles(tmp_path / "private")
    backend.files._folder = folder
    backend.login("admin", PASSWORD)
    transport.paths.clear()
    send, sent = transport.request, []

    def request(method, path, **kwargs):
        sent.append((path, kwargs))
        if opened.instead is not None:
            return opened.instead()
        response = send(method, path, **kwargs)
        return opened.afterwards(response) if opened.afterwards else response

    transport.request = request
    opened = SimpleNamespace(
        env=env, backend=backend, files=backend.files, observer=observer, events=events,
        sent=sent, folder=folder, instead=None, afterwards=None,
    )
    observer.told.clear()
    yield opened
    folder.close()


def _file(tmp_path: Path, name: str, content: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path


def _raise(error: Exception):
    def fail(*_args):
        raise error
    return fail


# --- The services of the screens ------------------------------------------------------


def test_every_service_sends_and_fetches_the_same_bytes(desk, tmp_path) -> None:
    ids, backend = desk.env.ids, desk.backend
    pdf = _file(tmp_path, "Đơn xin học.pdf", PDF + b"\0\r\n content")
    photo = _file(tmp_path, "me.png", PNG + b"photo")

    students = RemoteStudentDocumentService(backend)
    document = students.upload_document(ids.student, "HS", pdf, pdf.name, "Đơn", "Bản gốc")
    assert (document.file_name, document.document_type, document.description) == (
        pdf.name, "Đơn", "Bản gốc")
    teachers = RemoteTeacherDocumentService(backend)
    contract = teachers.upload_document(
        ids.teacher, teachers.get_teacher_code(ids.teacher), pdf, pdf.name)
    employees = RemoteEmployeeDocumentService(backend)
    cv = employees.upload(SimpleNamespace(id=ids.employee), pdf, "CV")
    assert cv.document_type == "CV" and cv.employee_id == ids.employee
    vouchers = RemoteFinanceAttachmentService(backend)
    of_income = vouchers.add_attachment("INCOME", ids.income, pdf, original_filename="Thu.pdf")
    of_expense = vouchers.add_attachment("EXPENSE", ids.expense, pdf)

    fetched = {
        pdf.name: [
            students.open_document(document.id), teachers.open_document(contract.id),
            employees.open_document(ids.employee, cv.id),
            vouchers.open_attachment("EXPENSE", of_expense.id),
        ],
        "Thu.pdf": [vouchers.open_attachment("INCOME", of_income.id)],
    }
    for name, files in fetched.items():
        for file in files:
            assert file.name == name and file.path.name == name
            assert file.path.read_bytes() == pdf.read_bytes()

    student = RemoteStudentService(backend).set_profile_image(ids.student, photo)
    assert student.id == ids.student and student.profile_image_path
    assert [type(event) for event in desk.events if isinstance(event, StudentUpdated)] == [
        StudentUpdated]
    # Everything else still goes over RPC.
    assert {row.id for row in students.get_documents_for_student(ids.student)} >= {document.id}


def test_a_photo_is_fetched_once_until_it_changes(desk, tmp_path) -> None:
    service, ids = RemoteStudentService(desk.backend), desk.env.ids
    student = service.set_profile_image(ids.student, _file(tmp_path, "a.png", PNG + b"a"))
    desk.sent.clear()
    first = service.open_photo_of(student)
    assert service.open_photo_of(service.get_student(ids.student)) == first
    assert [path for path, _ in desk.sent if "files" in path] == [
        f"/api/v1/files/student_photo/{ids.student}"]
    changed = service.set_profile_image(ids.student, _file(tmp_path, "b.png", PNG + b"b"))
    assert service.open_photo_of(changed).path.read_bytes() == PNG + b"b"
    service.set_profile_image(ids.student, None)
    assert service.get_student(ids.student).profile_image_path is None


def test_a_large_photo_that_became_a_jpeg_is_named_like_one(desk, tmp_path) -> None:
    row = desk.files.upload(
        "income_voucher", desk.env.ids.income, _file(tmp_path, "small.jpg", JPG), "Phiếu thu.png")
    assert row.original_filename == "Phiếu thu.jpg" and row.mime_type == "image/jpeg"


# --- What is wrong is known before anything is sent -----------------------------------


@pytest.mark.parametrize(("name", "content", "error"), [
    ("big.pdf", PDF.ljust(MAX_UPLOAD_BYTES + 1, b"x"), FileTooLargeError),
    ("setup.exe", b"MZ", UploadRejectedError),
    ("setup.pdf", b"MZ\x90\0", UploadRejectedError),
    ("empty.pdf", b"", UploadRejectedError),
])
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_an_unacceptable_file_is_never_sent(desk, tmp_path, kind, name, content, error) -> None:
    if kind == "student_photo":
        name = name.replace(".pdf", ".png")
    with pytest.raises(error):
        desk.files.upload(kind, desk.env.owner(kind), _file(tmp_path, name, content), name)
    with pytest.raises(UploadRejectedError):
        desk.files.upload(kind, desk.env.owner(kind), tmp_path / "gone.png", "gone.png")
    assert desk.sent == []


# --- A lost answer ----------------------------------------------------------------------


@pytest.mark.parametrize("lose", [
    _raise(httpx.ReadTimeout("no answer")), _raise(httpx.ReadError("cut")),
    lambda _response: httpx.Response(502), lambda _response: httpx.Response(504),
    lambda _response: httpx.Response(200, text="<html>"),
    lambda _response: httpx.Response(200, json={"request_id": "1"}),
    lambda _response: httpx.Response(500, json={"error": {"type": "WRITE_RESULT_LOST"}}),
])
@pytest.mark.parametrize("kind", ["student_document", "expense_voucher"])
def test_the_same_upload_after_a_lost_answer_adds_nothing(desk, tmp_path, lose, kind) -> None:
    model, owner = KINDS[kind].model, desk.env.owner(kind)
    before = desk.env.count(model)
    source = _file(tmp_path, "scan.pdf", PDF + b"1")

    def upload(**texts):
        return desk.files.upload(kind, owner, source, "scan.pdf", **texts)

    desk.afterwards = lose
    with pytest.raises(WriteOutcomeUnknown):
        upload()
    assert desk.env.count(model) == before + 1
    # The screen explains it, since it can offer to repeat the upload safely.
    assert desk.observer.told == []

    desk.afterwards, desk.instead = None, _raise(httpx.ConnectError("refused"))
    with pytest.raises(ServerUnavailable):
        upload()
    desk.instead = lambda: httpx.Response(500, json={"error": {"type": "INTERNAL_ERROR"}})
    with pytest.raises(RemoteHTTPError):
        upload()
    desk.instead = None
    assert upload().id
    assert desk.env.count(model) == before + 1
    ids = [options["data"]["upload_id"] for _path, options in desk.sent]
    assert len(ids) == 4 and len(set(ids)) == 1
    assert [type(error) for error in desk.observer.told] == [
        ServerUnavailable, RemoteHTTPError, type(None)]

    # Now that the outcome is known, the same file is a new upload.
    upload()
    assert desk.sent[-1][1]["data"]["upload_id"] != ids[0]


def test_other_content_or_another_record_gets_an_id_of_its_own(desk, tmp_path) -> None:
    desk.instead = _raise(httpx.ReadTimeout("no answer"))
    one, two = _file(tmp_path, "1.pdf", PDF + b"1"), _file(tmp_path, "2.pdf", PDF + b"2")
    ids = desk.env.ids
    for owner, source, name, texts in (
        (ids.student, one, "a.pdf", {}), (ids.student, two, "a.pdf", {}),
        (ids.student, one, "b.pdf", {}), (ids.withdrawn, one, "a.pdf", {}),
        (ids.student, one, "a.pdf", {"document_type": "x"}),
        (ids.student, one, "a.pdf", {"description": "x"}),
    ):
        with pytest.raises(WriteOutcomeUnknown):
            desk.files.upload("student_document", owner, source, name, **texts)
    assert len({options["data"]["upload_id"] for _path, options in desk.sent}) == 6


# --- Refusals ---------------------------------------------------------------------------


@pytest.mark.parametrize(("status", "error"), [
    (404, StoredFileNotFoundError), (409, UploadConflictError), (413, FileTooLargeError),
    (422, UploadRejectedError), (507, StorageFullError),
])
@pytest.mark.parametrize("answer", [
    lambda status: httpx.Response(status, text="<html>of a proxy"),
    lambda status: httpx.Response(status, json={"error": {"type": "INVALID_ARGUMENTS"}}),
    lambda status: httpx.Response(status, json={"detail": [{"msg": "invalid"}]}),
])
def test_a_status_without_a_text_of_ours_gets_one(desk, tmp_path, status, error, answer) -> None:
    desk.instead = lambda: answer(status)
    source = _file(tmp_path, "a.pdf", PDF)
    with pytest.raises(error) as refused:
        desk.files.upload("student_document", 1, source, "a.pdf")
    assert " " in str(refused.value) and "INVALID" not in str(refused.value)
    with pytest.raises(error):
        desk.files.download("student_document", 1)


def test_the_words_of_the_server_reach_the_screen(desk, tmp_path) -> None:
    source = _file(tmp_path, "a.pdf", PDF)
    with pytest.raises(StoredFileNotFoundError, match="Không tìm thấy"):
        desk.files.upload("student_document", MISSING_ID, source, "a.pdf")
    with pytest.raises(StoredFileNotFoundError, match="Không tìm thấy"):
        desk.files.download("teacher_document", MISSING_ID)
    with pytest.raises(UploadRejectedError, match="Loại tài liệu dài nhất"):
        desk.files.upload("student_document", desk.env.ids.student, source, "a.pdf",
                          document_type="x" * 51)
    desk.backend.login("teacher", PASSWORD)
    with pytest.raises(PermissionDeniedError, match="không có quyền"):
        desk.files.upload("teacher_document", desk.env.ids.teacher, source, "a.pdf")


def test_a_broken_download_is_an_outage_and_leaves_no_file(desk) -> None:
    desk.instead = _raise(httpx.RemoteProtocolError("incomplete body"))
    with pytest.raises(ServerUnavailable):
        desk.files.download("student_document", 1)
    assert [type(error) for error in desk.observer.told] == [ServerUnavailable]
    assert [path for path in desk.folder._folder.rglob("*")] == []


def test_who_watches_a_transfer_hears_how_far_it_is(desk, tmp_path) -> None:
    content, steps = PDF + b"x" * 300_000, []
    with watch_progress(lambda moved, total: steps.append((moved, total))):
        row = desk.files.upload(
            "student_document", desk.env.ids.student, _file(tmp_path, "a.pdf", content), "a.pdf")
        up, steps[:] = list(steps), []
        file = desk.files.download("student_document", row.id)
    assert len(up) > 2, "not only at the end"
    for heard in (up, steps):
        assert [moved for moved, _total in heard] == sorted(moved for moved, _total in heard)
        assert heard[-1] == (len(content), len(content))
    assert file.path.read_bytes() == content
    assert [path for path in desk.folder._folder.rglob("*") if path.is_file()] == [file.path]
    steps.clear()
    desk.files.download("student_document", row.id)
    assert steps == [], "nobody watches any more"


def test_an_expired_token_is_renewed_and_the_file_is_sent_whole(desk, tmp_path) -> None:
    desk.backend.auth._access_token = "expired"
    row = desk.files.upload(
        "student_document", desk.env.ids.student, _file(tmp_path, "a.pdf", PDF + b"x"), "a.pdf")
    assert [path for path, _ in desk.sent] == [
        f"/api/v1/files/student_document/{desk.env.ids.student}", "/api/v1/auth/refresh",
        f"/api/v1/files/student_document/{desk.env.ids.student}",
    ]
    assert desk.files.download("student_document", row.id).path.read_bytes() == PDF + b"x"


def test_transfers_wait_longer_than_other_calls(desk, tmp_path) -> None:
    """5 MB at 1 Mbit/s take 45 seconds, a normal call is given up after 15."""
    row = desk.files.upload(
        "student_document", desk.env.ids.student, _file(tmp_path, "a.pdf", PDF), "a.pdf")
    desk.files.download("student_document", row.id)
    upload, download = (options["timeout"] for _path, options in desk.sent)
    assert upload.read >= 60 and upload.write >= 45 and download.read >= 45
    assert upload.connect == download.connect == 5


def test_transfers_of_several_threads_do_not_mix(desk, tmp_path) -> None:
    results: dict[int, bytes] = {}

    def work(number: int) -> None:
        content = PDF + bytes([number]) * 1000
        source = _file(tmp_path, f"{number}.pdf", content)
        row = desk.files.upload(
            "student_document", desk.env.ids.student, source, "same name.pdf")
        results[number] = desk.files.download("student_document", row.id).path.read_bytes()

    threads = [threading.Thread(target=work, args=(number,)) for number in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert results == {number: PDF + bytes([number]) * 1000 for number in range(6)}


def test_the_client_needs_neither_qt_nor_the_server() -> None:
    code = (
        "import sys; import centermanager.client.files, centermanager.client.file_services; "
        "sys.exit([m for m in sys.modules if m.split('.')[0] in "
        "('PySide6', 'centermanager_server')] != [])"
    )
    source = Path(__file__).resolve().parents[1] / "src"
    assert subprocess.run([sys.executable, "-c", code], cwd=source).returncode == 0
