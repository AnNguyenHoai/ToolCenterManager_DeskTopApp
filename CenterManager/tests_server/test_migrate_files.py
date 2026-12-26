"""TECH-110d: old attached files are copied to the server and checked.

All files and names here are generated. The tool runs on the server's machine, so
these tests run with the dependencies of the server only.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from centermanager.core import stored_files
from centermanager.models import Attachment, Document, EmployeeDocument, Student, TeacherDocument
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager_migrate import files as tool
from centermanager_migrate.files import files_main
from centermanager_migrate.load import _server_head
from test_files import JPG, PDF, PNG, env, file_env  # noqa: F401  (fixtures)

KINDS = (
    "income_voucher", "expense_voucher", "student_document", "student_photo",
    "teacher_document", "employee_document",
)
NFC = unicodedata.normalize("NFC", "Giấy khai sinh Nguyễn Thị Ánh.pdf")
NFD = unicodedata.normalize("NFD", NFC)
DAY = 24 * 3600


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


class _Migration:
    def __init__(self, env, tmp_path: Path) -> None:
        self.env, self.tmp = env, tmp_path
        self.a, self.b = tmp_path / "may-a", tmp_path / "may-b"
        for source in (self.a, self.b):
            (source / "Attachment").mkdir(parents=True)
        self.printed = ""

    def put(self, source: Path, path: str, content: bytes) -> Path:
        file = source / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
        return file

    def arguments(self, *sources: Path, options: tuple = ()) -> list[str]:
        return [
            *(part for source in sources for part in ("--source", str(source))),
            "--files-dir", str(self.env.files_dir), "--report", str(self.tmp / "report"), *options,
        ]

    def run(self, *sources: Path, options: tuple = ()) -> tuple[int, dict]:
        code = files_main(self.arguments(*sources, options=options))
        return code, json.loads((self.tmp / "report" / "files-report.json").read_text("utf-8"))

    # Rows, each of a kind the server can return.

    def student_document(self, stored: str) -> int:
        return self.env.save(Document(
            student_id=self.env.ids.student, file_name="Tên riêng.pdf", file_path=stored
        ))[0]

    def teacher_document(self, stored: str) -> int:
        return self.env.save(TeacherDocument(
            teacher_id=self.env.ids.teacher, file_name="Tên riêng.pdf", file_path=stored
        ))[0]

    def employee_document(self, stored: str) -> int:
        return self.env.save(EmployeeDocument(
            employee_id=self.env.ids.employee, original_filename="Tên riêng.pdf",
            relative_path=stored, uploaded_at=datetime(2026, 1, 1),
        ))[0]

    def photo(self, stored: str) -> int:
        with self.env.factory() as db:
            db.get(Student, self.env.ids.student).profile_image_path = stored
            db.commit()
        return self.env.ids.student

    def voucher(self, content: bytes, *, kind: str = "INCOME", hidden: bool = False) -> tuple[int, str]:
        """The row and the path below the attachment folder, as the app writes it."""
        sha = _sha(content)
        stored = f"Finance/2026/11/{sha}.pdf"
        owner = self.env.ids.income if kind == "INCOME" else self.env.ids.expense
        return self.env.save(FinanceAttachment(
            entity_type=kind, entity_id=owner, original_filename="Tên riêng.pdf",
            stored_path=stored, mime_type="application/pdf", size_bytes=len(content), sha256=sha,
            uploaded_at=datetime(2026, 11, 1), deleted_at=datetime(2026, 12, 1) if hidden else None,
        ))[0], stored


@pytest.fixture
def migration(env, tmp_path, monkeypatch):  # noqa: F811
    with env.database.engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) PRIMARY KEY)"
        ))
        connection.execute(text("DELETE FROM alembic_version"))
        connection.execute(
            text("INSERT INTO alembic_version VALUES (:head)"), {"head": _server_head()}
        )
        # The seeded rows name files that were never written.
        for table in ("finance_attachments", "documents", "teacher_documents",
                      "employee_documents", "attachments"):
            connection.execute(text(f"DELETE FROM {table}"))
        connection.execute(text("UPDATE students SET profile_image_path = NULL"))
    monkeypatch.setenv("CM_MIGRATE_TARGET_URL", env.database.url)
    return _Migration(env, tmp_path)


def _problems(report: dict) -> list[tuple]:
    return [(item["kind"], item["id"], item["problem"]) for item in report["problems"]]


def _state(folder: Path) -> dict:
    """Every entry with its content and all its time stamps."""
    return {
        str(path.relative_to(folder)): (
            status.st_mode, status.st_size, status.st_mtime_ns, status.st_ctime_ns,
            # Listing a folder is not a change; reading a file must leave no trace.
            status.st_atime_ns if path.is_file() else None,
        )
        for path in (folder, *sorted(folder.rglob("*"))) for status in (path.lstat(),)
    }


# --- Copying ------------------------------------------------------------------------


def test_two_computers_give_the_server_every_file_byte_for_byte(migration) -> None:
    env, a, b = migration.env, migration.a, migration.b
    income, income_path = migration.voucher(PDF + b"income")
    expense, expense_path = migration.voucher(PDF + b"expense", kind="EXPENSE")
    wanted = {
        "income_voucher": (income, PDF + b"income"),
        "expense_voucher": (expense, PDF + b"expense"),
        "student_document": (migration.student_document("HS-MAIN/giay.pdf"), PDF + b"student"),
        "student_photo": (migration.photo("HS-MAIN/profile.png"), PNG + b"photo"),
        "teacher_document": (migration.teacher_document("teachers/GV1/bang.pdf"), PDF + b"teacher"),
        "employee_document": (
            migration.employee_document(r"Attachment\Employees\EMP-1\CV\cv.pdf"), PDF + b"employee"
        ),
    }
    content = {kind: item[1] for kind, item in wanted.items()}
    # Some files are on one computer, some on the other, and some on both.
    migration.put(a, f"Attachment/{income_path}", content["income_voucher"])
    migration.put(b, f"repository/Attachments/{income_path}", content["income_voucher"])
    migration.put(b, f"repository/Attachments/{expense_path}", content["expense_voucher"])
    migration.put(a, "Attachment/HS-MAIN/giay.pdf", content["student_document"])
    migration.put(b, "Attachment/HS-MAIN/profile.png", content["student_photo"])
    migration.put(b, "Attachment/teachers/GV1/bang.pdf", content["teacher_document"])
    migration.put(a, "repository/Attachments/Employees/EMP-1/CV/cv.pdf", content["employee_document"])

    code, report = migration.run(a, b)

    assert (code, report["status"], report["problems"]) == (0, "COMPLETE", [])
    assert report["copied"] == {"files": 6, "bytes": sum(map(len, content.values()))}
    assert set(report["records"]) == set(KINDS)
    for kind, (file_id, expected) in wanted.items():
        assert report["records"][kind]["COPIED"] == report["records"][kind]["records"] == 1
        answer = env.download("admin", kind, file_id)
        assert (answer.status_code, answer.content) == (200, expected), kind

    before = _state(env.files_dir)
    code, report = migration.run(a, b)
    assert (code, report["copied"]["files"]) == (0, 0)
    assert {count["PRESENT"] for count in report["records"].values()} == {1}
    assert _state(env.files_dir) == before


def test_a_source_is_not_changed_in_any_way(migration) -> None:
    migration.student_document("HS-MAIN/one.pdf")
    migration.student_document("HS-MAIN/missing.pdf")
    migration.photo("HS-MAIN/profile.jpg")
    old = time.time() - 400 * DAY  # so old that the system would note a read
    for source, photo in ((migration.a, JPG + b"a"), (migration.b, JPG + b"b")):
        migration.put(source, "Attachment/HS-MAIN/one.pdf", PDF)
        migration.put(source, "Attachment/HS-MAIN/profile.jpg", photo)
        migration.put(source, "Attachment/unknown.txt", b"x")
        for path in source.rglob("*"):
            os.utime(path, (old, old))
    before = [_state(source) for source in (migration.a, migration.b)]
    code, report = migration.run(migration.a, migration.b, options=("--remove-leftovers",))
    assert (code, report["copied"]["files"]) == (2, 1)
    assert [_state(source) for source in (migration.a, migration.b)] == before


@pytest.mark.parametrize("stored, on_disk", [
    (r"Attachment\Employees\EMP-1\CV\a.pdf", "Attachment/Employees/EMP-1/CV/a.pdf"),
    (r"Attachments\Employees\EMP-1/CV\a.pdf", "Attachment/Employees/EMP-1/CV/a.pdf"),
    ("Employees/EMP-1/CV/a.pdf", "attachments/employees/emp-1/cv/A.PDF"),
    ("ATTACHMENT/Employees/EMP-1/a.pdf", "Repository/ATTACHMENTS/EMPLOYEES/EMP-1/A.pdf"),
    (f"HS-MAIN/{NFC}", f"Attachment/HS-MAIN/{NFD}"),
    (f"HS-MAIN/{NFD}", f"Attachment/HS-MAIN/{NFC}"),
    (f"HS-MAIN/{NFD}", f"Attachment/hs-main/{NFC.upper()}"),
])
def test_old_spellings_of_a_path_are_found_and_stored_where_the_server_looks(
    migration, stored: str, on_disk: str
) -> None:
    document = migration.employee_document(stored)
    migration.put(migration.a, on_disk, PDF + b"content")
    code, report = migration.run(migration.a)
    assert (code, report["copied"]["files"]) == (0, 1)
    assert report["sources_without_record"]["source 1"]["files"] == 0
    assert migration.env.download("admin", "employee_document", document).content == PDF + b"content"


def test_names_that_differ_only_in_unicode_or_case_are_not_mixed_up(migration) -> None:
    """Windows keeps the two compositions apart, and a merged folder also the case."""
    wanted = {}
    for name in (NFC, NFD, NFC.upper()):
        wanted[migration.student_document(f"HS-MAIN/{name}")] = PDF + name.encode()
        migration.put(migration.a, f"Attachment/HS-MAIN/{name}", PDF + name.encode())
    assert migration.run(migration.a)[0] == 0
    for document, content in wanted.items():
        assert migration.env.download("admin", "student_document", document).content == content


def test_the_limits_of_new_uploads_do_not_hold_for_old_files(migration) -> None:
    contents = {
        "video.mp4": b"x" * (stored_files.MAX_UPLOAD_BYTES + 1), "empty.txt": b"", "none": b"n",
    }
    ids = {name: migration.student_document(f"HS-MAIN/{name}") for name in contents}
    for name, content in contents.items():
        migration.put(migration.a, f"Attachment/HS-MAIN/{name}", content)
    assert migration.run(migration.a)[0] == 0
    for name, content in contents.items():
        assert migration.env.download("admin", "student_document", ids[name]).content == content


def test_records_that_share_a_file_are_copied_once(migration) -> None:
    first, stored = migration.voucher(PDF)
    second, _ = migration.voucher(PDF, kind="EXPENSE")
    migration.put(migration.a, f"Attachment/{stored}", PDF)
    code, report = migration.run(migration.a)
    assert (code, report["copied"]) == (0, {"files": 1, "bytes": len(PDF)})
    assert report["records"]["income_voucher"]["COPIED"] == 1
    assert report["records"]["expense_voucher"]["COPIED"] == 1


def test_a_row_of_the_old_attachments_table_is_not_forgotten(migration) -> None:
    migration.env.save(
        Attachment(student_id=migration.env.ids.student, relative_path="HS-MAIN/a.pdf"),
        Attachment(student_id=migration.env.ids.student, relative_path=None),
    )
    migration.put(migration.a, "Attachment/HS-MAIN/a.pdf", PDF)
    code, report = migration.run(migration.a)
    assert (code, report["records"]["attachment"]["COPIED"]) == (0, 1)


# --- Problems -----------------------------------------------------------------------


def test_a_missing_file_can_come_later_from_one_more_computer(migration) -> None:
    here = migration.student_document("HS-MAIN/here.pdf")
    away = migration.teacher_document("teachers/GV1/away.pdf")
    migration.put(migration.a, "Attachment/HS-MAIN/here.pdf", PDF)
    code, report = migration.run(migration.a)
    assert (code, report["status"]) == (2, "INCOMPLETE")
    assert _problems(report) == [("teacher_document", away, "MISSING")]
    assert migration.env.download("admin", "student_document", here).content == PDF

    migration.put(migration.b, "Attachment/teachers/GV1/away.pdf", PDF + b"later")
    code, report = migration.run(migration.b)
    assert (code, report["copied"]["files"], report["problems"]) == (0, 1, [])
    assert migration.env.download("admin", "teacher_document", away).content == PDF + b"later"


def test_the_sha_decides_which_voucher_is_right(migration) -> None:
    good, good_path = migration.voucher(PDF + b"good")
    bad, bad_path = migration.voucher(PDF + b"bad")
    migration.put(migration.a, f"Attachment/{good_path}", PDF + b"tampered")
    migration.put(migration.a, f"repository/Attachments/{good_path}", PDF + b"good")
    migration.put(migration.a, f"Attachment/{bad_path}", PDF + b"tampered")
    code, report = migration.run(migration.a)
    assert code == 2
    assert _problems(report) == [("income_voucher", bad, "WRONG_SHA")]
    assert migration.env.download("admin", "income_voucher", good).content == PDF + b"good"
    assert not (migration.env.root / bad_path).exists()


def test_a_damaged_voucher_on_the_server_is_reported_or_repaired(migration) -> None:
    voucher, stored = migration.voucher(PDF + b"good")
    migration.env.put(stored, PDF + b"go")
    code, report = migration.run(migration.a)
    assert (code, _problems(report)) == (2, [("income_voucher", voucher, "WRONG_SHA")])
    migration.put(migration.a, f"Attachment/{stored}", PDF + b"good")
    assert migration.run(migration.a)[0] == 0
    assert migration.env.download("admin", "income_voucher", voucher).content == PDF + b"good"


def test_different_contents_are_reported_and_never_chosen_from(migration) -> None:
    student = migration.photo("HS-MAIN/profile.jpg")
    file_a = migration.put(migration.a, "Attachment/HS-MAIN/profile.jpg", JPG + b"old")
    migration.put(migration.b, "Attachment/HS-MAIN/profile.jpg", JPG + b"newer")
    code, report = migration.run(migration.a, migration.b)
    assert (code, _problems(report)) == (2, [("student_photo", student, "CONFLICT")])
    versions = report["problems"][0]["versions"]
    assert [(v["found_in"], v["content"], v["bytes"]) for v in versions] == [
        ("source 1", 1, 7), ("source 2", 2, 9),
    ]
    assert migration.env.files() == {}

    # Taking the wrong file out of the copy decides it.
    file_a.unlink()
    assert migration.run(migration.a, migration.b)[0] == 0
    assert migration.env.download("admin", "student_photo", student).content == JPG + b"newer"

    # What the server has is not overwritten either.
    file_a.write_bytes(JPG + b"old")
    code, report = migration.run(migration.a)
    assert (code, _problems(report)) == (2, [("student_photo", student, "CONFLICT")])
    assert [v["found_in"] for v in report["problems"][0]["versions"]] == ["server", "source 1"]
    assert migration.env.download("admin", "student_photo", student).content == JPG + b"newer"


def test_nothing_is_read_or_written_outside_the_folders(migration) -> None:
    env, tmp = migration.env, migration.tmp
    secret = migration.put(tmp, "outside/secret.pdf", PDF + b"secret")
    folder = migration.a / "Attachment"
    (folder / "linked").symlink_to(secret.parent)
    (folder / "linked.pdf").symlink_to(secret)
    (folder / "LINKED-2").symlink_to(secret.parent)
    migration.put(migration.a, "escape.pdf", PDF)
    server_link = env.root / "server-link"
    server_link.symlink_to(tmp / "outside")
    migration.put(migration.a, "Attachment/server-link/new.pdf", PDF)
    wanted = {
        "linked/secret.pdf": "LINK_OUTSIDE",
        "linked.pdf": "LINK_OUTSIDE",
        "linked-2/secret.pdf": "LINK_OUTSIDE",
        "../escape.pdf": "INVALID_PATH",
        r"Attachment\..\..\escape.pdf": "INVALID_PATH",
        str(secret): "INVALID_PATH",
        "": "INVALID_PATH",
        "server-link/new.pdf": "INVALID_PATH",
    }
    ids = {migration.student_document(stored): state for stored, state in wanted.items()}
    outside = _state(tmp / "outside")
    try:
        code, report = migration.run(migration.a)
        assert code == 2
        assert {item["id"]: item["problem"] for item in report["problems"]} == ids
        assert report["copied"]["files"] == 0
        assert _state(tmp / "outside") == outside
        assert [path.name for path in env.files_dir.iterdir() if path.is_file()] == []
    finally:
        server_link.unlink()


def test_a_name_the_disk_cannot_hold_is_not_called_missing(migration) -> None:
    document = migration.student_document("HS-MAIN/" + "ệ" * 120 + ".pdf")  # 364 bytes
    code, report = migration.run(migration.a)
    assert (code, _problems(report)) == (2, [("student_document", document, "NAME_TOO_LONG")])


def test_a_file_that_cannot_be_read_does_not_stop_the_others(migration, monkeypatch) -> None:
    broken = migration.student_document("HS-MAIN/broken.pdf")
    migration.student_document("HS-MAIN/fine.pdf")
    changing = migration.student_document("HS-MAIN/changing.pdf")
    for name in ("broken", "fine", "changing"):
        migration.put(migration.a, f"Attachment/HS-MAIN/{name}.pdf", PDF + name.encode())
    original, opened = tool._open_untouched, []

    def open_file(path):
        opened.append(path.name)
        if path.name == "broken.pdf":
            raise OSError(errno.EIO, "bad sector")
        if opened.count("changing.pdf") == 2:
            path.write_bytes(PDF + b"another")
        return original(path)

    monkeypatch.setattr(tool, "_open_untouched", open_file)
    code, report = migration.run(migration.a)
    assert code == 2
    assert _problems(report) == [
        ("student_document", broken, "UNREADABLE"), ("student_document", changing, "NOT_COPIED"),
    ]
    assert migration.env.files() == {"Attachment/HS-MAIN/fine.pdf": PDF + b"fine"}


def test_a_voucher_removed_in_the_app_is_kept_but_does_not_hold_up(migration) -> None:
    _, stored = migration.voucher(PDF + b"kept", hidden=True)
    lost, _ = migration.voucher(PDF + b"lost", hidden=True)
    migration.put(migration.a, f"Attachment/{stored}", PDF + b"kept")
    code, report = migration.run(migration.a)
    assert (code, report["status"], report["problems"]) == (0, "COMPLETE", [])
    assert report["removed_voucher_problems"] == [
        {"kind": "income_voucher", "id": lost, "problem": "MISSING"}
    ]
    assert (migration.env.root / stored).read_bytes() == PDF + b"kept"


def test_reports_and_messages_name_no_person_file_or_path(migration, capsys) -> None:
    migration.photo("HS-MAIN/profile.jpg")
    migration.student_document(f"HS-MAIN/{NFC}")
    migration.student_document("../escape-secret.pdf")
    migration.put(migration.a, "Attachment/HS-MAIN/profile.jpg", JPG + b"1")
    migration.put(migration.b, "Attachment/HS-MAIN/profile.jpg", JPG + b"2")
    migration.put(migration.a, "Attachment/HS-MAIN/unknown-secret.pdf", PDF)
    assert migration.run(migration.a, migration.b)[0] == 2
    written = "".join(p.read_text("utf-8") for p in (migration.tmp / "report").iterdir())
    printed = "".join(capsys.readouterr())
    for secret in ("HS-MAIN", "Ánh", "secret", "profile", "Tên riêng", "may-a", "may-b"):
        assert secret not in written, secret
        assert secret not in printed, secret
    assert str(migration.env.files_dir) not in written + printed
    assert "postgresql" not in written + printed


# --- Stopping and disk space --------------------------------------------------------


@pytest.mark.parametrize("interrupted", [KeyboardInterrupt, OSError(errno.ENOSPC, "full")])
def test_an_interrupted_run_leaves_no_partial_file_and_can_be_repeated(
    migration, monkeypatch, interrupted
) -> None:
    contents = {f"HS-MAIN/{number}.pdf": PDF + bytes(3_000_000 + number) for number in range(3)}
    for stored, content in contents.items():
        migration.student_document(stored)
        migration.put(migration.a, f"Attachment/{stored}", content)
    original, calls = tool._CheckedStream.read, []

    def read(self, size):
        calls.append(size)
        if len(calls) == 7:  # in the middle of the second file
            raise interrupted
        return original(self, size)

    monkeypatch.setattr(tool._CheckedStream, "read", read)
    assert files_main(migration.arguments(migration.a)) == 1
    assert migration.env.files() == {
        "Attachment/HS-MAIN/0.pdf": contents["HS-MAIN/0.pdf"]
    }
    monkeypatch.undo()
    monkeypatch.setenv("CM_MIGRATE_TARGET_URL", migration.env.database.url)
    code, report = migration.run(migration.a)
    assert (code, report["copied"]["files"]) == (0, 2)


def test_a_killed_run_leaves_only_unfinished_names(migration) -> None:
    contents = {f"HS-MAIN/{number}.pdf": PDF + bytes([number]) for number in range(3)}
    for stored, content in contents.items():
        migration.student_document(stored)
        migration.put(migration.a, f"Attachment/{stored}", content)
    script = (
        "import os, signal, sys\n"
        "from centermanager_migrate.files import files_main\n"
        "real, calls = os.replace, []\n"
        "def replace(*names):\n"
        "    calls.append(names)\n"
        "    if len(calls) == 2: os.kill(os.getpid(), signal.SIGKILL)\n"
        "    real(*names)\n"
        "os.replace = replace\n"
        "files_main(sys.argv[1:])\n"
    )
    source = Path(tool.__file__).parents[1]
    done = subprocess.run(
        [sys.executable, "-c", script, *migration.arguments(migration.a)],
        env={**os.environ, "PYTHONPATH": str(source)}, capture_output=True, timeout=50,
    )
    assert done.returncode == -signal.SIGKILL, done.stderr
    left = {Path(name).name: content for name, content in migration.env.files().items()}
    assert left.pop("0.pdf") == contents["HS-MAIN/0.pdf"]
    assert [name.startswith(".storing_") for name in left] == [True]

    code, report = migration.run(migration.a)
    assert (code, report["copied"]["files"]) == (0, 2)
    assert report["target_without_record"]["unfinished"]["files"] == 1


@pytest.mark.parametrize("spare, code, copied", [(-1, 1, 0), (0, 0, 2)])
def test_the_space_is_counted_before_the_first_file(
    migration, monkeypatch, spare: int, code: int, copied: int
) -> None:
    for name in ("a", "b"):
        migration.student_document(f"HS-MAIN/{name}.pdf")
        migration.put(migration.a, f"Attachment/HS-MAIN/{name}.pdf", bytes(1000))
    free = stored_files.MIN_FREE_BYTES + 2000 + spare
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=free))
    result, report = migration.run(migration.a)
    assert (result, report["copied"]["files"]) == (code, copied)
    assert report["space"]["enough"] is (code == 0)
    assert len(migration.env.files()) == copied


# --- Checking only ------------------------------------------------------------------


def test_check_writes_nothing(migration) -> None:
    migration.student_document("HS-MAIN/a.pdf")
    migration.put(migration.a, "Attachment/HS-MAIN/a.pdf", PDF)
    old = time.time() - 2 * DAY
    leftover = migration.put(migration.env.root, "Uploads/Students/x.pdf", PDF)
    os.utime(leftover, (old, old))
    before = _state(migration.env.files_dir)
    options = ("--check", "--remove-leftovers")
    code, report = migration.run(migration.a, options=options)
    assert (code, report["status"]) == (2, "READY_TO_COPY")
    assert report["records"]["student_document"]["TO_COPY"] == 1
    assert report["leftovers"] == {"removable": 1, "removed": 0, "refused": False}
    assert _state(migration.env.files_dir) == before
    # Without a source it says whether the server has everything.
    assert migration.run(options=("--check",))[1]["status"] == "INCOMPLETE"
    assert migration.run(migration.a)[0] == 0
    assert migration.run(options=("--check",))[0] == 0


# --- Files without a record ---------------------------------------------------------


@pytest.fixture
def leftovers(migration):
    """An upload with a row, and everything that can lie beside it."""
    row = migration.env.add("student_document", PDF, "a.pdf")
    _, hidden = migration.voucher(PDF + b"hidden", hidden=True)
    files = {
        "used": f"{row.file_path}", "hidden voucher": hidden,
        "upload": "Uploads/Students/old.pdf", "unfinished": "Uploads/Teachers/.storing_old",
        "young upload": "Uploads/Students/young.pdf", "young unfinished": "Uploads/Photos/.storing_y",
        "voucher": "Finance/2026/11/unknown.pdf", "voucher unfinished": "Finance/2026/11/.storing_v",
        "old layout": "HS-MAIN/unknown.pdf", "not uploads": "uploads-2/Uploads/x.pdf",
        "nested": "Attachment/Uploads/x.pdf",
    }
    old = time.time() - DAY - 60
    for name, path in files.items():
        file = migration.env.root / path
        if name != "used":
            migration.env.put(path, PDF + b"hidden")
        os.utime(file, (old, old) if "young" not in name else (old + 120, old + 120))
    return files


def test_leftovers_are_counted_apart_and_stay_without_the_option(migration, leftovers) -> None:
    before = migration.env.files()
    code, report = migration.run(migration.a)
    assert code == 0
    assert {name: item["files"] for name, item in report["target_without_record"].items()} == {
        "unfinished": 3, "uploads": 2, "others": 4,
    }
    assert report["leftovers"] == {"removable": 2, "removed": 0, "refused": False}
    assert migration.env.files() == before


def test_the_option_removes_old_leftovers_below_uploads_only(migration, leftovers, capsys) -> None:
    before = migration.env.files()
    code, report = migration.run(options=("--remove-leftovers",))
    assert (code, report["leftovers"]["removed"]) == (0, 2)
    removed = {leftovers["upload"], leftovers["unfinished"]}
    assert set(before) - set(migration.env.files()) == {f"Attachment/{path}" for path in removed}
    printed = capsys.readouterr().out
    assert printed.index("can be removed: 2") < printed.index("2 leftover(s) removed")


def test_the_number_is_said_before_the_first_file_is_removed(
    migration, leftovers, monkeypatch, capsys
) -> None:
    said = []
    monkeypatch.setattr(tool, "_remove", lambda paths: said.append(capsys.readouterr().out) or 0)
    migration.run(options=("--remove-leftovers",))
    assert "can be removed: 2" in said[0]


@pytest.mark.parametrize("database", ["empty", "another"])
def test_leftovers_stay_when_the_database_is_not_the_one_of_the_folder(
    migration, leftovers, database: str
) -> None:
    with migration.env.factory() as db:
        if database == "empty":
            db.query(Document).delete()
        else:
            db.query(Document).update({"file_path": "Uploads/Students/elsewhere.pdf"})
        db.commit()
    before = migration.env.files()
    code, report = migration.run(options=("--remove-leftovers",))
    assert (code, report["leftovers"]["removed"], report["leftovers"]["refused"]) == (2, 0, True)
    assert migration.env.files() == before


def test_a_leftover_that_is_written_again_meanwhile_stays(tmp_path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    for path in (old, new):
        path.write_bytes(PDF)
    os.utime(old, (1, 1))
    assert tool._remove([old, new, tmp_path / "gone"]) == 1
    assert not old.exists() and new.exists()


# --- Arguments ----------------------------------------------------------------------


def test_folders_that_cannot_be_right_are_refused_before_anything_is_written(
    migration, monkeypatch, capsys
) -> None:
    a, files_dir, report = migration.a, migration.env.files_dir, migration.tmp / "report"
    empty = migration.tmp / "empty"
    empty.mkdir()
    linked = migration.tmp / "linked"
    linked.mkdir()
    (linked / "Attachment").symlink_to(migration.b / "Attachment")
    runtime = migration.tmp / "app-runtime"
    (runtime / "Attachment").mkdir(parents=True)
    monkeypatch.setattr(tool, "get_paths", lambda: SimpleNamespace(runtime_root=runtime))

    def attempt(source: Path, target: Path = files_dir, report: Path = report) -> str:
        code = files_main([
            "--source", str(source), str(migration.b), "--files-dir", str(target),
            "--report", str(report),
        ])
        assert code == 1
        return capsys.readouterr().err

    before = _state(migration.tmp)
    assert "source 1 has no Attachment folder" in attempt(empty, report=report)
    shutil.rmtree(report)
    assert "source 1 is a link to outside" in attempt(linked)
    shutil.rmtree(report)
    assert "source 1 does not exist" in attempt(migration.tmp / "nowhere")
    assert "source 1 is the same as, or inside, source 2" in attempt(migration.b)
    assert "is the same as, or inside" in attempt(a / "Attachment", target=a)
    assert "report directory is inside source 1" in attempt(a, report=a / "report")
    assert "report directory is inside the target" in attempt(a, report=files_dir / "report")
    assert "target is not a folder" in attempt(a, target=migration.tmp / "nowhere")
    assert "runtime of this application" in attempt(runtime)
    # Files are readable by their owner only, so another owner would lock the server out.
    owner = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: owner + 1)
    assert "belongs to another user" in attempt(a)
    assert _state(migration.tmp).keys() == before.keys()
    assert migration.env.files() == {}


@pytest.mark.parametrize("arguments", [
    ["--unknown"],
    ["--files-dir", "x", "--report", "y"],  # nothing to copy from
])
def test_bad_arguments_exit_1(arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        files_main(arguments)
    assert stopped.value.code == 1


def test_the_database_must_be_at_the_version_of_the_server(migration, capsys) -> None:
    with migration.env.database.engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num = 'older'"))
    assert files_main(migration.arguments(migration.a)) == 1
    assert "Alembic head" in capsys.readouterr().err


def test_a_database_that_does_not_answer_is_reported_without_its_address(
    migration, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("CM_MIGRATE_TARGET_URL", "postgresql+psycopg://me:secret@127.0.0.1:1/none")
    assert files_main(migration.arguments(migration.a)) == 1
    printed = "".join(capsys.readouterr())
    assert "could not be read" in printed
    assert "secret" not in printed and "127.0.0.1" not in printed


def test_a_report_that_cannot_be_written_is_no_success(migration, monkeypatch) -> None:
    def fail(*args):
        raise OSError
    monkeypatch.setattr(tool, "write_files_report", fail)
    assert files_main(migration.arguments(migration.a)) == 3
