# -*- coding: utf-8 -*-
"""Issue #152 (FEAT-023), part 2: the one read behind the student list."""
from __future__ import annotations

import random
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import get_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.database.engine import create_engine_for_path
from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_freeze import EnrollmentFreeze
from centermanager.models.enrollment_transfer import EnrollmentTransfer
from centermanager.models.income import Income
from centermanager.models.parent import Parent
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.models.tuition_adjustment import TuitionAdjustment
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.services.session_scope import sessions_left
from centermanager.services.student_overview_service import StudentOverviewService
from tests.test_bug_027_028_029_enrollment_scope import ADMIN, RECEPTION

D = Decimal
STUDENTS = 500


def _class(name: str, today, **values) -> Class:
    return Class(name=name, course="Python", status="ACTIVE", course_fee=2_400_000,
                 planned_sessions=24, sessions_per_week=2, duration_months=3,
                 start_date=today - timedelta(days=200), **values)


def _contract(student, class_, first=1, last=24, **values) -> Enrollment:
    count = last - first + 1
    return Enrollment(**{
        "student_id": student.id, "class_id": class_.id, "class_name": class_.name,
        "status": "ACTIVE", "enrolled_from_session": first, "enrolled_until_session": last,
        "planned_sessions": count, "unit_fee": D(100_000), "agreed_course_fee": D(100_000 * count),
        **values,
    })


def _payment(enrollment, amount, day) -> Income:
    return Income(
        student_id=enrollment.student_id, class_id=enrollment.class_id, amount=D(amount),
        enrollment_id=enrollment.id, income_type="Tuition", payment_method="CASH",
        payment_date=day, status=Income.STATUS_ACTIVE,
    )


def _center(path):
    factory = sessionmaker(bind=create_engine_for_path(path), expire_on_commit=False)
    outstanding = OutstandingService(factory)
    service = StudentOverviewService(factory, outstanding)

    def page(user=ADMIN, **request) -> dict:
        with CurrentUserContext(user):
            return service.list_student_page(**request)

    def everyone(user=ADMIN, **request) -> dict[str, dict]:
        return {row["full_name"]: row for row in page(user, per_page=1000, **request)["rows"]}

    return SimpleNamespace(
        factory=factory, page=page, everyone=everyone, outstanding=outstanding,
        today=get_clock().today(),
    )


@pytest.fixture
def small(test_db_path):
    """An: one class in debt and one paid ahead; Bình: contract over; Chi: no class."""
    center = _center(test_db_path)
    today = center.today
    with center.factory.begin() as db:
        people = [
            Student(student_code=f"HS{n}", full_name=name, status=status, date_of_birth=born)
            for n, (name, status, born) in enumerate((
                ("An", "ACTIVE", today.replace(year=today.year - 10, day=1)),
                ("Bình", "ACTIVE", today.replace(year=today.year - 7, day=1)),
                ("Chi", "ACTIVE", None), ("Dũng", "ARCHIVED", None),
            ), start=1)
        ]
        robotics, scratch = _class("K1 Robotics", today), _class("K3 Scratch", today)
        gone = _class("K0 Cũ", today, deleted_at=datetime(2026, 1, 1))
        db.add_all([*people, robotics, scratch, gone])
        db.flush()
        an, binh, chi, dung = people
        db.add_all([
            Session(class_id=class_.id, session_number=number, title=str(number),
                    scheduled_date=today - timedelta(days=60 - number),
                    actual_date=today - timedelta(days=60 - number), status="Completed")
            for class_, taught in ((robotics, 12), (scratch, 6)) for number in range(1, taught + 1)
        ])
        db.add(Session(class_id=scratch.id, session_number=7, title="7", scheduled_date=today,
                       status="Cancelled"))
        contracts = [
            _contract(an, robotics), _contract(an, scratch, 1, 10),
            _contract(binh, robotics, 1, 12),
            _contract(an, gone, 1, 12, status="WITHDRAWN", end_date=today - timedelta(days=90)),
            _contract(dung, scratch, 1, 24, status="WITHDRAWN", withdrawn_from_session=3),
        ]
        db.add_all(contracts)
        db.add_all([
            Parent(student_id=an.id, name="Ba An", phone="0900000001"),
            Parent(student_id=an.id, name="Mẹ An", phone="0900000002", is_primary_contact=True),
            Parent(student_id=chi.id, name="Mẹ Chi", phone="0900000003"),
        ])
        db.flush()
        db.add(_payment(contracts[1], 900_000, today))
        center.ids = SimpleNamespace(an=an.id, robotics=robotics.id, scratch=scratch.id)
    return center


def test_a_debt_and_a_prepaid_class_are_both_shown(small):
    row = small.everyone()["An"]
    assert (row["debt"], row["prepaid"]) == (D(1_200_000), D(300_000))  # never 900,000
    assert [(link["name"], link["sessions_left"], link["ending"]) for link in row["classes"]] == [
        ("K1 Robotics", 12, False), ("K3 Scratch", 3, True),  # 10 sessions, 6 taught, 1 cancelled
    ]
    assert (row["parent_name"], row["parent_phone"]) == ("Mẹ An", "0900000002")
    # In both filters, because both are true.
    assert "An" in small.everyone(tuition="OWED") and "An" in small.everyone(tuition="PREPAID")


def test_filters(small):
    assert set(small.everyone()) == {"An", "Bình", "Chi", "Dũng"}
    assert set(small.everyone(status="ACTIVE")) == {"An", "Bình", "Chi"}
    assert set(small.everyone(status="ARCHIVED")) == {"Dũng"}
    assert set(small.everyone(class_id=small.ids.robotics)) == {"An", "Bình"}
    assert set(small.everyone(class_id=small.ids.scratch)) == {"An"}  # Dũng left it
    assert set(small.everyone(tuition="ENDED")) == {"Bình"}
    assert set(small.everyone(tuition="ENDING")) == {"An"}
    assert set(small.everyone(tuition="OWED", status="ARCHIVED")) == {"Dũng"}  # still owes
    assert set(small.everyone(enrollment_status="not_enrolled")) == {"Chi", "Dũng"}
    assert set(small.everyone(age_min=8)) == {"An"}
    assert set(small.everyone(age_min=5, age_max=8)) == {"Bình"}
    assert set(small.everyone(search_text="0900000003")) == {"Chi"}
    page = small.page()
    assert page["active_students"] == 3
    assert [name for _id, name in page["class_names"]] == ["K1 Robotics", "K3 Scratch"]
    with pytest.raises(ValueError):
        small.page(tuition="nothing known")


def test_order_and_pages(small):
    def names(**request):
        return [row["full_name"] for row in small.page(**request)["rows"]]

    assert names(sort_by="tuition", ascending=False) == ["Bình", "An", "Dũng", "Chi"]
    assert names(sort_by="sessions_left") == ["Bình", "An", "Chi", "Dũng"]  # without any: last
    assert names(sort_by="sessions_left", ascending=False) == ["An", "Bình", "Chi", "Dũng"]
    assert names(sort_by="student_code", ascending=False) == ["Dũng", "Chi", "Bình", "An"]
    answer = small.page(page=9, per_page=3)
    assert (answer["page"], answer["total"], len(answer["rows"])) == (2, 4, 1)
    assert len(answer["matching_ids"]) == 4


def test_nobody_without_finance_view_learns_an_amount(small):
    rows = small.everyone(RECEPTION)
    assert {(row["debt"], row["prepaid"], row["unpriced"]) for row in rows.values()} == {
        (None, None, False)
    }
    assert rows["An"]["classes"][1]["sessions_left"] == 3
    assert set(small.everyone(RECEPTION, tuition="ENDED")) == {"Bình"}
    for request in ({"tuition": "OWED"}, {"tuition": "PREPAID"}, {"sort_by": "tuition"}):
        with pytest.raises(PermissionDeniedError):
            small.page(RECEPTION, **request)


@pytest.fixture
def large(test_db_path):
    """500 students with contracts, payments, credits, transfers, pauses and absences."""
    center, dice = _center(test_db_path), random.Random(152)
    today = center.today
    with center.factory.begin() as db:
        classes = [_class(f"K{n:02d}", today) for n in range(20)]
        students = [Student(student_code=f"HS{n:04d}", full_name=f"Em {n:04d}", status="ACTIVE")
                    for n in range(STUDENTS)]
        db.add_all([*classes, *students])
        db.flush()
        lessons = {}
        for class_ in classes:
            taught = dice.randint(4, 24)
            lessons[class_.id] = [
                Session(class_id=class_.id, session_number=number, title=str(number),
                        scheduled_date=today - timedelta(days=taught - number),
                        status="Cancelled" if dice.random() < .1
                        else "Completed" if number <= taught else "Scheduled")
                for number in range(1, 25)
            ]
            db.add_all(lessons[class_.id])
        contracts, marked = [], set()
        for student in students:
            for class_ in dice.sample(classes, dice.choice((0, 1, 1, 1, 2, 3))):
                first = dice.randint(1, 10)
                values = dice.choice((
                    {}, {}, {}, {"discount_amount": D(150_000)},
                    {"status": "WITHDRAWN", "withdrawn_from_session": first + 2},
                    {"status": "COMPLETED"}, {"unit_fee": None},
                ))
                contracts.append(_contract(student, class_, first, dice.randint(first, 24), **values))
        db.add_all(contracts)
        db.flush()
        for number, contract in enumerate(contracts):
            day = today - timedelta(days=dice.randint(-3, 60))  # some are dated after today
            if dice.random() < .7:
                db.add(_payment(contract, dice.randint(1, 20) * 100_000, day))
            if dice.random() < .2:
                db.add(TuitionAdjustment(
                    enrollment_id=contract.id, kind=TuitionAdjustment.KIND_CREDIT,
                    amount=D(200_000), adjustment_date=day, reason="test",
                    idempotency_key=f"credit-{number}",
                ))
            if dice.random() < .2:
                db.add(EnrollmentFreeze(enrollment_id=contract.id, start_session=3, end_session=5,
                                        reason="test"))
            if number % 40 == 1:
                db.add(EnrollmentTransfer(
                    source_enrollment_id=contracts[number - 1].id,
                    target_enrollment_id=contract.id, transferred_credit=D(300_000),
                    source_balance_before=D(-300_000),
                    transferred_at=datetime.combine(day, datetime.min.time()), reason="test",
                    idempotency_key=f"transfer-{number}",
                ))
            for lesson in lessons[contract.class_id]:
                mark = (lesson.id, contract.student_id)
                if lesson.status == "Completed" and mark not in marked and dice.random() < .5:
                    marked.add(mark)
                    db.add(Attendance(
                        session_id=lesson.id, student_id=contract.student_id,
                        status=dice.choice(("Present", "Absent", "Late", "Excused")),
                    ))
    return center


def _expected(center) -> dict[int, tuple]:
    """Debt and prepaid by student, as the page Công nợ and the profile read them."""
    rows, _total, _stats = center.outstanding.get_outstanding_page(
        view=OutstandingService.VIEW_COURSE_BALANCES, limit=None)
    result: dict[int, list] = {}
    for row in rows:
        if row.tuition_configured:
            sums = result.setdefault(row.student_id, [D(0), D(0)])
            sums[0] += row.debt_amount
            sums[1] += row.prepaid_amount
    return {key: tuple(value) for key, value in result.items()}


def test_500_students_have_the_amounts_of_the_debt_page(large):
    expected = _expected(large)
    answer = large.page(per_page=STUDENTS)
    shown = {row["student_id"]: (row["debt"], row["prepaid"]) for row in answer["rows"]}
    assert len(shown) == STUDENTS
    assert shown == {key: expected.get(key, (0, 0)) for key in shown}
    assert sum(1 for debt, prepaid in shown.values() if debt and prepaid) > 5  # worth comparing
    with large.factory() as db:
        for row in db.query(Enrollment).filter_by(status="ACTIVE"):
            if not row.has_tuition_contract:
                continue
            lessons = db.query(Session).filter_by(class_id=row.class_id).all()
            links = next(item for item in answer["rows"] if item["student_id"] == row.student_id)
            assert next(link["sessions_left"] for link in links["classes"]
                        if link["id"] == row.class_id) == len(sessions_left(row, lessons))

    for tuition, place in (("OWED", 0), ("PREPAID", 1)):
        found = {key for key, amounts in expected.items() if amounts[place] > 0}
        seen, page = [], 1
        while len(seen) < len(found):
            part = large.page(tuition=tuition, sort_by="tuition", ascending=False,
                              page=page, per_page=50)
            assert part["total"] == len(found) and part["rows"]
            seen += part["rows"]
            page += 1
        assert {row["student_id"] for row in seen} == found and len(seen) == len(found)
        order = [(row["debt"], -row["prepaid"]) for row in seen]
        assert order == sorted(order, reverse=True)


@pytest.mark.parametrize("request_", [
    {}, {"tuition": "OWED"}, {"sort_by": "tuition"}, {"tuition": "ENDED", "class_id": 1},
], ids=str)
def test_the_number_of_statements_does_not_grow_with_students(large, request_):
    counted: list[str] = []
    engine = large.factory.kw["bind"]

    def count(_connection, _cursor, statement, *_rest):
        counted.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        numbers = []
        for per_page in (20, STUDENTS):
            counted.clear()
            large.page(per_page=per_page, **request_)
            numbers.append(len(counted))
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert numbers[0] == numbers[1] <= 20
