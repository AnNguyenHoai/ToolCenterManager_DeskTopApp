"""Issue #95 (D-021): kept discounts, refunds of unlearned tuition, approved discounts."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import get_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.core.permission_guard import PermissionGuard
from centermanager.database.engine import create_engine_for_path
from centermanager.models.audit_log import AuditLog
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_transfer import EnrollmentTransfer
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.income import Income
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.services.audit_service import AuditService
from centermanager.services.class_service import ClassService
from centermanager.services.enrollment_service import (
    EnrollmentService,
    EnrollmentValidationError,
)
from centermanager.services.enrollment_transfer_service import EnrollmentTransferService
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.services.tuition_adjustment_service import (
    RefundExceedsAvailableError,
    TuitionAdjustmentService,
    TuitionAdjustmentValidationError,
)
from centermanager.services.tuition_refund import TuitionRefundService, TuitionRefundValidationError

D = Decimal


def _user(role: str, *permissions: str):
    return SimpleNamespace(
        id=1, username=role, full_name=role, role=SimpleNamespace(name=role),
        permissions=set(permissions),
    )


APPROVER = _user("admin", "student.update", "tuition.enrollment.override")
RECEPTION = _user("reception", "student.update")
# May transfer (D-024), but approves no discount.
MANAGER = _user("manager", "enrollment.manage")


@pytest.fixture
def center(test_db_path, monkeypatch):
    """One student and two classes: 24 lessons for 2.4 million, and 12 for 3 million."""
    # Finance permissions have their own suites; discounts are checked for real.
    monkeypatch.setattr(PermissionGuard, "require", lambda self, name, user=None: None)
    engine = create_engine_for_path(test_db_path)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    today = get_clock().today()
    with factory.begin() as db:
        student = Student(student_code="HS-1", full_name="Student")
        classes = [
            Class(name=name, course="Python", start_date=today - timedelta(days=60), capacity=9,
                  status="ACTIVE", course_fee=fee, planned_sessions=lessons,
                  sessions_per_week=2, duration_months=3)
            for name, fee, lessons in (("OLD", 2_400_000, 24), ("NEW", 3_000_000, 12))
        ]
        db.add_all([student, *classes, FinancePeriod(
            duration_months=1, status="ACTIVE", effective_from=date(2020, 1, 1)
        )])
        db.flush()
        ids = SimpleNamespace(student=student.id, old=classes[0].id, new=classes[1].id)
    yield SimpleNamespace(
        factory=factory, ids=ids, today=today,
        enrollments=EnrollmentService(factory),
        transfers=EnrollmentTransferService(factory),
        adjustments=TuitionAdjustmentService(factory),
    )
    engine.dispose()


def _teach(center, class_id: int, *days_ago: int) -> None:
    """Complete one lesson for each entry, numbered from 1."""
    with center.factory.begin() as db:
        db.add_all([
            Session(class_id=class_id, session_number=number, title=str(number),
                    scheduled_date=center.today - timedelta(days=days),
                    actual_date=center.today - timedelta(days=days), status="Completed")
            for number, days in enumerate(days_ago, start=1)
        ])


def _enroll(center, **terms) -> int:
    return center.enrollments.enroll(
        center.ids.student, center.ids.old, actor=APPROVER, enrolled_from_session=1, **terms
    ).id


def _pay(center, enrollment_id: int, amount, days_ago: int = 30) -> int:
    with center.factory.begin() as db:
        income = Income(
            student_id=center.ids.student, class_id=center.ids.old, enrollment_id=enrollment_id,
            amount=D(amount), income_type="Tuition", payment_method="CASH",
            payment_date=center.today - timedelta(days=days_ago), status=Income.STATUS_ACTIVE,
        )
        db.add(income)
        db.flush()
        return income.id


def _get(center, model, row_id):
    with center.factory() as db:
        return db.get(model, row_id)


def _manual(kind: str, value, reason: str = "Sibling") -> dict:
    return {"discount_type": kind, "discount_value": D(value),
            "discount_source": "MANUAL", "discount_reason": reason}


# --- BUG-024: a class transfer keeps the discount ------------------------------------


def _transfer(center, source_id: int, target_id: int | None = None, **extra) -> Enrollment:
    transfer = center.transfers.transfer(
        source_id, target_id or center.ids.new, reason="Level", actor=MANAGER, **extra
    )
    return _get(center, Enrollment, transfer.target_enrollment_id)


@pytest.mark.parametrize(("terms", "value"), [
    (_manual("PERCENT", 20), D("20")),
    (_manual("FIXED", 480_000), D("600000")),
])
def test_transfer_keeps_the_share_type_source_and_reason(center, terms, value):
    source_id = _enroll(center, **terms)
    preview = center.transfers.preview(source_id, center.ids.new)
    assert preview["agreed_course_fee"] == D("3000000")
    assert preview["discount_amount"] == D("600000")
    assert preview["net_course_fee"] == D("2400000")
    assert preview["source_fee_overridden"] is False

    target = _transfer(center, source_id)
    assert target.agreed_course_fee - target.discount_amount == preview["net_course_fee"]
    assert target.discount_amount == D("600000")
    assert target.discount_type == terms["discount_type"] and target.discount_value == value
    assert target.discount_source == "MANUAL"
    assert target.discount_reason == f"Sibling (giữ từ ghi danh #{source_id})"
    source = _get(center, Enrollment, source_id)
    assert source.discount_amount == D("480000") and source.discount_reason == "Sibling"
    with center.factory() as db:
        log = db.query(AuditLog).filter_by(action="TUITION_ENROLLMENT_TRANSFER").one()
    assert '"kept_discount_amount": "600000.0000"' in log.details


def test_transfer_keeps_an_older_discount_that_has_only_an_amount(center):
    source_id = _enroll(center)
    with center.factory.begin() as db:
        db.get(Enrollment, source_id).discount_amount = D("480000")
    target = _transfer(center, source_id)
    assert target.discount_amount == D("600000")
    assert (target.discount_type, target.discount_value) == (None, None)
    assert target.discount_reason == f"giữ từ ghi danh #{source_id}"


def test_transfer_into_a_running_class_discounts_the_remaining_lessons(center):
    source_id = _enroll(center, **_manual("PERCENT", 20))
    _teach(center, center.ids.new, 9, 8, 7)
    target = _transfer(center, source_id)
    assert (target.enrolled_from_session, target.planned_sessions) == (4, 9)
    assert target.agreed_course_fee == D("2250000")
    assert target.discount_amount == D("450000")


def test_transfer_without_a_discount_adds_none(center):
    source_id = _enroll(center)
    preview = center.transfers.preview(source_id, center.ids.new)
    assert preview["discount_amount"] == 0 and preview["net_course_fee"] == D("3000000")
    target = _transfer(center, source_id)
    assert target.discount_amount == 0
    assert target.discount_type is target.discount_reason is target.discount_source is None


def test_a_full_discount_stays_full_and_never_exceeds_the_new_fee(center):
    target = _transfer(center, _enroll(center, **_manual("PERCENT", 100)))
    assert target.discount_amount == target.agreed_course_fee == D("3000000")


def test_the_share_is_rounded_like_other_money(center):
    target = _transfer(center, _enroll(center, **_manual("FIXED", 1)))
    assert target.discount_amount == D("1.2500")
    target = EnrollmentTransferService._kept_discount(
        Enrollment(id=1, agreed_course_fee=D("3"), discount_amount=D("1")), D("2.0000")
    )
    assert target["discount_amount"] == D("0.6667")


def test_repeating_the_transfer_creates_one_enrollment(center):
    source_id = _enroll(center, **_manual("PERCENT", 20))
    first, second = _transfer(center, source_id), _transfer(center, source_id)
    assert first.id == second.id and second.discount_amount == D("600000")
    with center.factory() as db:
        assert db.query(Enrollment).count() == 2 and db.query(EnrollmentTransfer).count() == 1


def test_a_long_reason_still_fits_and_a_second_transfer_names_its_own_source(center):
    source_id = _enroll(center, **_manual("PERCENT", 20, "x" * 255))
    middle = _transfer(center, source_id)
    assert len(middle.discount_reason) == 255
    assert middle.discount_reason.endswith(f"x (giữ từ ghi danh #{source_id})")
    with center.factory.begin() as db:
        third = Class(name="THIRD", course="Python", start_date=center.today, capacity=9,
                      status="ACTIVE", course_fee=1_000_000, planned_sessions=10,
                      sessions_per_week=2, duration_months=3)
        db.add(third)
        db.flush()
        third_id = third.id
    last = _transfer(center, middle.id, third_id)
    assert last.discount_amount == D("200000")
    assert last.discount_reason.endswith(f"x (giữ từ ghi danh #{middle.id})")
    assert last.discount_reason.count("giữ từ") == 1


def test_an_older_agreed_fee_stays_and_the_new_class_uses_its_list_price(center):
    """D-022: nobody can agree a fee any more, but older contracts keep theirs."""
    source_id = _enroll(center)
    with center.factory.begin() as db:
        source = db.get(Enrollment, source_id)
        source.agreed_course_fee, source.unit_fee = D("1200000"), D("50000")
        source.discount_amount = D("240000")
        AuditService(center.factory).record_in_session(
            db, action="TUITION_ENROLLMENT_FEE_OVERRIDE", module="tuition",
            target_type="enrollment", target_id=source_id, target_name="OLD",
        )
    _pay(center, source_id, 100_000)
    _teach(center, center.ids.old, 9, 8, 7)
    outstanding = OutstandingService(center.factory)
    before = outstanding.get_student_summary(center.ids.student)
    assert (before.total_expected, before.total_paid) == (120_000, 100_000)

    preview = center.transfers.preview(source_id, center.ids.new)
    assert preview["source_fee_overridden"] is True
    target = _transfer(center, source_id)
    assert target.agreed_course_fee == D("3000000") and target.discount_amount == D("600000")
    assert _get(center, Enrollment, source_id).agreed_course_fee == D("1200000")
    after = outstanding.get_student_summary(center.ids.student)
    assert (after.total_expected, after.total_paid) == (120_000, 100_000)
    assert center.transfers.preview(target.id, center.ids.old)["source_fee_overridden"] is False


# --- BUG-025: only tuition that has not been learned is refunded -----------------------


def _refund(center, enrollment_id: int, amount, key: str = "k", day=None, **extra):
    return center.adjustments.refund(
        enrollment_id, amount, "CASH", day or center.today, reason="Stops",
        idempotency_key=key, **{"invoice_status": "NOT_INVOICED", **extra}
    )


def _refundable(center, enrollment_id: int) -> Decimal:
    amount = center.adjustments.preview(enrollment_id)["refundable_amount"]
    assert type(amount) is Decimal
    return amount


def test_the_refund_is_what_was_paid_minus_what_was_learned(center):
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_400_000)
    _teach(center, center.ids.old, 9, 8, 7)
    assert _refundable(center, enrollment_id) == D("2100000")
    for options in ({}, {"prepaid_only": False}, {"prepaid_only": True}):
        with pytest.raises(RefundExceedsAvailableError):
            _refund(center, enrollment_id, D("2100001"), **options)

    refund = _refund(center, enrollment_id, D("2100000"))
    assert _get(center, Income, refund.linked_income_id).amount == D("-2100000")
    assert _refundable(center, enrollment_id) == 0
    balance = OutstandingService(center.factory).get_student_summary(center.ids.student)
    assert balance.total_expected == balance.total_paid == 300_000


def test_a_student_who_owes_gets_no_refund(center):
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 200_000)
    _teach(center, center.ids.old, 9, 8, 7)
    assert _refundable(center, enrollment_id) == 0
    with pytest.raises(RefundExceedsAvailableError):
        _refund(center, enrollment_id, 1)


def test_the_payment_limit_applies_as_well(center):
    enrollment_id = _enroll(center)
    first = _pay(center, enrollment_id, 500_000)
    _pay(center, enrollment_id, 1_900_000)
    _teach(center, center.ids.old, 9, 8, 7)
    with pytest.raises(RefundExceedsAvailableError, match="origin"):
        _refund(center, enrollment_id, 500_001, origin_income_id=first, invoice_status=None)
    _refund(center, enrollment_id, 500_000, origin_income_id=first, invoice_status=None)
    assert _refundable(center, enrollment_id) == D("1600000")


def test_an_earlier_date_does_not_refund_lessons_or_refunds_after_it(center):
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_400_000)
    _teach(center, center.ids.old, 9, 8, 7)
    before = center.today - timedelta(days=20)
    with pytest.raises(RefundExceedsAvailableError):
        _refund(center, enrollment_id, D("2100001"), day=before)
    _refund(center, enrollment_id, D("2000000"))
    with pytest.raises(RefundExceedsAvailableError):
        _refund(center, enrollment_id, D("100001"), key="late", day=before)


def test_an_unknown_contract_is_refused_and_not_taken_as_nothing_learned(center):
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 1_000_000)
    with center.factory.begin() as db:
        db.get(Enrollment, enrollment_id).agreed_course_fee = None
    with pytest.raises(TuitionAdjustmentValidationError, match="not configured"):
        center.adjustments.preview(enrollment_id)
    with pytest.raises(TuitionAdjustmentValidationError, match="not configured"):
        _refund(center, enrollment_id, 1)


def test_the_refund_is_rounded_down_so_that_no_debt_appears(center):
    enrollment_id = _enroll(center, **_manual("FIXED", "1"))
    _pay(center, enrollment_id, 2_399_999)
    _teach(center, center.ids.old, 9)
    # One lesson costs 99,999.9583 after the discount, which leaves 2,299,999.0417.
    assert _refundable(center, enrollment_id) == D("2299999.04")


def test_a_non_cash_credit_settles_tuition_but_is_not_refunded(center):
    """D-028: five sixths of the 300,000 that is not learned yet is money."""
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 500_000)
    center.adjustments.credit_adjustment(
        enrollment_id, 100_000, center.today, reason="Makeup", idempotency_key="credit"
    )
    _teach(center, center.ids.old, 9, 8, 7)
    assert _refundable(center, enrollment_id) == D("250000")


def test_the_older_refund_api_has_the_same_limit(center):
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_400_000)
    _teach(center, center.ids.old, 9, 8, 7)
    service = TuitionRefundService(center.factory)
    assert service.preview(enrollment_id)["refundable_amount"] == D("2100000")
    with pytest.raises(TuitionRefundValidationError):
        service.refund(enrollment_id, 2_100_001, "CASH", center.today, reason="Stops",
                       invoice_status="INVOICED")


def test_two_refunds_at_once_stay_within_the_limit(center):
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_400_000)
    _teach(center, center.ids.old, 9, 8, 7)
    barrier = Barrier(2)

    def attempt(key: str):
        barrier.wait(timeout=10)
        try:
            return _refund(center, enrollment_id, 1_100_000, key)
        except RefundExceedsAvailableError as exc:
            return exc

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, ("a", "b")))
    assert sum(isinstance(item, RefundExceedsAvailableError) for item in results) == 1
    assert _refundable(center, enrollment_id) == D("1000000")


# --- BUG-026: every discount needs the permission and a reason ---------------------------

OLDER = {"discount_amount": D("2000000"), "discount_reason": "Sibling"}


@pytest.fixture(params=["EnrollmentService", "ClassService"])
def enroll(center, request):
    if request.param == "EnrollmentService":
        return lambda **terms: center.enrollments.enroll(center.ids.student, center.ids.old, **terms)
    classes = ClassService(center.factory)
    return lambda **terms: classes.enroll_student(center.ids.old, center.ids.student, **terms)


@pytest.mark.parametrize(
    "terms", [OLDER, _manual("PERCENT", 20), _manual("FIXED", 1)], ids=["older", "percent", "fixed"]
)
def test_a_discount_needs_the_permission_and_a_reason(center, enroll, terms):
    with pytest.raises(PermissionDeniedError):
        enroll(actor=RECEPTION, **terms)
    with CurrentUserContext(RECEPTION), pytest.raises(PermissionDeniedError):
        enroll(**terms)
    with pytest.raises(EnrollmentValidationError, match="reason is required"):
        enroll(actor=APPROVER, **{**terms, "discount_reason": " "})
    with center.factory() as db:
        assert db.query(Enrollment).count() == 0

    saved = enroll(actor=APPROVER, **terms)
    assert saved.discount_amount > 0 and saved.discount_reason == "Sibling"
    with center.factory() as db:
        log = db.query(AuditLog).filter_by(action="TUITION_ENROLLMENT_DISCOUNT").one()
        assert log.target_id == str(saved.id)


@pytest.mark.parametrize("terms", [{}, {"discount_amount": 0}, _manual("PERCENT", 0)])
def test_no_discount_needs_no_permission(enroll, terms):
    assert enroll(actor=RECEPTION, **terms).discount_amount == 0


def test_an_agreed_fee_is_refused_and_nothing_is_saved(center, enroll):
    with pytest.raises(EnrollmentValidationError, match="giá niêm yết"):
        enroll(actor=APPROVER, agreed_course_fee_override=D("1200000"), override_reason="Friend")
    with center.factory() as db:
        assert db.query(Enrollment).count() == 0 and db.query(AuditLog).count() == 0
