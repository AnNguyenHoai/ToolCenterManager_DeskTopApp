"""TECH-110c: students from an Excel file are added on the server all together or not at all."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date, datetime

import pytest
from sqlalchemy import func, select

from centermanager.models.student import Student
from centermanager.models.timeline_event import TimelineEvent
from centermanager.repositories.student_repository import StudentRepository
from centermanager.services.exceptions import StudentValidationError
from centermanager.services.student_import_service import MAX_IMPORT_ROWS, StudentImportRow
from centermanager.wire import decode, decode_exception, encode
from test_concurrent_codes import _at_the_same_time, env, seeded_env  # noqa: F401

IMPORT = "StudentImportService.import_rows"
PREVIEW = "StudentImportService.preview_rows"


def _row(number: int, code: str | None = None, /, **values) -> StudentImportRow:
    return replace(StudentImportRow(
        number, code, f"Học sinh {number}", None, date(2015, 1, 1), "Female", "ACTIVE", None, None
    ), **values)


def _count(env, model) -> int:  # noqa: F811
    with env.factory() as db:
        return db.scalar(select(func.count()).select_from(model))


def _highest(env) -> int:  # noqa: F811
    with env.factory() as db:
        return StudentRepository(db).get_highest_hs_number() or 0


def _refused(response) -> str:
    assert response.status_code == 422, response.text
    error = decode_exception(response.json()["error"])
    assert type(error) is StudentValidationError
    return str(error)


def test_an_import_adds_everybody_with_code_history_and_values(env) -> None:  # noqa: F811
    highest = _highest(env)
    rows = [_row(2), _row(3, f"HS{highest + 50}", notes="=1+1", status="ARCHIVED"), _row(4)]
    result = env.result("manager", IMPORT, rows)
    assert (result.created, result.skipped) == (3, [])
    with env.factory() as db:
        added = {student.full_name: student for student in db.scalars(
            select(Student).where(Student.full_name.like("Học sinh %"))
        )}
        events = db.scalars(select(TimelineEvent).where(
            TimelineEvent.student_id.in_([item.id for item in added.values()])
        )).all()
    # Numbers go on after the highest code, those of the file included.
    assert [added[f"Học sinh {n}"].student_code for n in (2, 3, 4)] == [
        f"HS{highest + 51:03d}", f"HS{highest + 50}", f"HS{highest + 52:03d}"
    ]
    assert (added["Học sinh 3"].notes, added["Học sinh 3"].status) == ("=1+1", "ARCHIVED")
    assert len(events) == 3 and {event.created_by for event in events} == {"manager"}


@pytest.mark.parametrize("fail", ["check", "database"])
def test_a_failure_at_the_last_of_500_students_adds_none(env, monkeypatch, fail: str) -> None:  # noqa: F811
    rows, before = [_row(number) for number in range(2, 502)], env.database.fingerprint()
    if fail == "check":
        rows[-1] = replace(rows[-1], full_name=" ")
        assert "Dòng 501: Full Name không được để trống" in _refused(env.rpc("manager", IMPORT, rows))
    else:
        add = StudentRepository.add

        def broken(self, student):
            if student.full_name == "Học sinh 501":
                self._session.flush()  # the others are in the database by now
                assert self._session.scalar(select(func.count()).select_from(Student)) > 499
                student.student_code = "HS-MAIN"  # breaks the unique code at the flush
            return add(self, student)

        monkeypatch.setattr(StudentRepository, "add", broken)
        with env.client.app.state.engine.connect():
            env.client._transport.raise_server_exceptions = False
            response = env.rpc("manager", IMPORT, rows)
        assert response.status_code >= 400
    assert env.database.fingerprint() == before


def test_known_codes_are_skipped_and_named_also_of_deleted_students(env) -> None:  # noqa: F811
    env.result("manager", IMPORT, [_row(2, "HS8001"), _row(3, "HS8002")])
    with env.factory() as db:
        deleted = db.scalars(select(Student).where(Student.student_code == "HS8002")).one()
        deleted.deleted_at = datetime(2026, 1, 1)
        db.commit()
    before = _count(env, Student)
    rows = [_row(2, "HS8001"), _row(3, "HS8002"), _row(4, "HS8003")]
    assert env.result("manager", PREVIEW, rows).already_there == 2
    result = env.result("manager", IMPORT, rows)
    assert result.created == 1 and _count(env, Student) == before + 1
    assert result.skipped == [
        "Dòng 2: Code “HS8001” đã có trong danh sách học sinh",
        "Dòng 3: Code “HS8002” đã có trong danh sách học sinh",
    ]


def test_the_preview_names_the_rows_of_people_who_are_there(env) -> None:  # noqa: F811
    env.result("manager", IMPORT, [
        _row(2, "HS8001", full_name="Nguyễn Văn An"),
        _row(3, "HS8002", full_name="Không Ngày Sinh", date_of_birth=None),
    ])
    before = env.database.fingerprint()
    preview = env.result("manager", PREVIEW, [
        _row(2, full_name="nguyễn  văn AN"),  # composed differently, too
        _row(3, full_name="Nguyễn Văn An", date_of_birth=date(2015, 1, 2)),
        _row(4, full_name="Nguyễn Văn Ân"),
        _row(5, full_name="Không Ngày Sinh", date_of_birth=None),
        _row(6, "HS8001", full_name="Nguyễn Văn An"),  # skipped anyway
    ])
    assert (preview.already_there, preview.same_person) == (1, [2, 5])
    assert env.database.fingerprint() == before


def test_two_people_importing_at_once_get_no_code_twice(env) -> None:  # noqa: F811
    before = _count(env, Student)
    responses = _at_the_same_time(lambda worker, round_: env.rpc(
        "admin" if worker % 2 else "manager", IMPORT,
        # Half without a code, and one code that everybody has in the file.
        [_row(2), _row(3), _row(4, f"HS{9000 + round_}")],
    ))
    assert Counter(response.status_code for response in responses) == {200: len(responses)}
    results = [decode(response.json()["result"]) for response in responses]
    created = sum(result.created for result in results)
    assert created + sum(len(result.skipped) for result in results) == 3 * len(responses)
    assert _count(env, Student) == before + created
    with env.factory() as db:
        codes = db.scalars(select(Student.student_code)).all()
    assert len(set(codes)) == len(codes)


def test_an_import_and_an_ordinary_new_student_share_the_numbers(env) -> None:  # noqa: F811
    responses = _at_the_same_time(lambda worker, round_: (
        env.rpc("manager", IMPORT, [_row(2), _row(3)]) if worker % 2
        else env.rpc("admin", "StudentService.create_student", f"New {worker}-{round_}")
    ))
    assert Counter(response.status_code for response in responses) == {200: len(responses)}


def test_the_limits_of_one_import(env) -> None:  # noqa: F811
    rows = [_row(number) for number in range(2, MAX_IMPORT_ROWS + 3)]
    before = env.database.fingerprint()
    assert "1000" in _refused(env.rpc("manager", IMPORT, rows))
    assert "1000" in _refused(env.rpc("manager", PREVIEW, rows))
    assert env.database.fingerprint() == before
    assert env.result("manager", IMPORT, rows[:-1]).created == MAX_IMPORT_ROWS


@pytest.mark.parametrize(("change", "message"), [
    ({"full_name": None}, "Full Name không được để trống"),
    ({"full_name": "x" * 201}, "dài quá 200"),
    ({"preferred_name": "x" * 101}, "dài quá 100"),
    ({"gender": "x" * 21}, "dài quá 20"),
    ({"current_level": "x" * 51}, "dài quá 50"),
    ({"student_code": "HS" + "1" * 19}, "dài quá 20"),
    ({"student_code": "AB1"}, "Code “AB1” không hợp lệ"),
    ({"student_code": "HS-MAIN"}, "Code “HS-MAIN” không hợp lệ"),
    ({"student_code": "HS9"}, "bị trùng trong file"),
    ({"status": "DELETED"}, "Status “DELETED” không hợp lệ"),
    ({"notes": "a\0b"}, "ký tự không hợp lệ"),
])
def test_a_row_that_breaks_a_rule_is_refused_with_its_number(env, change, message) -> None:  # noqa: F811
    before = env.database.fingerprint()
    text = _refused(env.rpc("manager", IMPORT, [_row(2, "HS9"), _row(3, **change)]))
    assert "Dòng 3" in text and message in text
    assert env.database.fingerprint() == before


@pytest.mark.parametrize("rows", [
    None, "rows", {"a": 1}, [1], [{"full_name": "x"}], (_row(2),),
    [_row(2, date_of_birth="2015-01-01")], [_row(2, date_of_birth=datetime(2015, 1, 1))],
    [_row(2, full_name=5)], [_row(2, number="2")], [_row(2, number=True)], [_row(2, status=None)],
])
def test_anything_but_rows_is_refused(env, caplog, rows) -> None:  # noqa: F811
    for name in (IMPORT, PREVIEW):
        assert env.rpc("manager", name, rows).status_code == 422
    assert "Traceback" not in caplog.text


def test_a_thousand_ordinary_rows_fit_into_one_request() -> None:
    import json

    rows = [_row(
        number, f"HS{number:05d}", full_name="Nguyễn Thị Phương Uyên", preferred_name="Uyên",
        current_level="Python cơ bản", notes="Học thử hai buổi, " * 5,
    ) for number in range(2, MAX_IMPORT_ROWS + 2)]
    # What httpx sends for ``json=``.
    body = json.dumps(encode([rows]), ensure_ascii=False, separators=(",", ":")).encode()
    assert len(body) < 1024 * 1024
