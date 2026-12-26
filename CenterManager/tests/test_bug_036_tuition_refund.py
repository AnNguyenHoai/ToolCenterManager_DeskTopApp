"""Issue #109 (BUG-036, D-028): a refund pays back money, never a discount."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from random import Random
from threading import Barrier

import pytest

from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_transfer import EnrollmentTransfer
from centermanager.models.income import Income
from centermanager.models.session import Session
from centermanager.models.tuition_adjustment import TuitionAdjustment
from centermanager.repositories.income_repository import IncomeRepository
from centermanager.services.class_service import ClassService
from centermanager.services.finance_diagnostics_service import FinanceDiagnosticsService
from centermanager.services.income_service import IncomeService, IncomeValidationError
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.permission_service import PermissionService
from centermanager.services.student_service import StudentService
from centermanager.services.timeline_service import TimelineService
from centermanager.services.tuition_adjustment_service import (
    RefundExceedsAvailableError,
    TuitionAdjustmentValidationError,
)
from centermanager.services.tuition_detail_service import TuitionDetailService
from tests.test_bug_024_025_026_tuition_rules import (
    RECEPTION,
    _enroll,
    _get,
    _manual,
    _pay,
    _refund,
    _refundable,
    _teach,
    center,  # noqa: F401
)

D = Decimal
REVERSAL = "CREDIT_REVERSAL"


def _credit(center, enrollment_id: int, amount, key: str = "credit", days_ago: int = 0) -> None:  # noqa: F811
    center.adjustments.credit_adjustment(
        enrollment_id, D(amount), center.today - timedelta(days=days_ago), reason="Discount",
        idempotency_key=key,
    )


def _settled(center, enrollment_id: int):  # noqa: F811
    """(money, credit); every place that adds the settled tuition up must agree."""
    with center.factory() as db:
        repo = IncomeRepository(db)
        settled = repo.get_settled_tuition(enrollment_id, as_of_date=center.today)
        assert repo.sum_active_tuition_for_enrollment(enrollment_id) == settled.total
        assert sum(
            item.amount for item in repo.list_active_tuition_settlement_components(enrollment_id)
        ) == settled.total
    detail = TuitionDetailService(center.factory).get_detail(enrollment_id)
    assert detail.paid == sum(row.amount for row in detail.settlement_ledger) == settled.total
    return settled.cash, settled.total - settled.cash


def _prepaid(center, enrollment_id: int) -> Decimal:  # noqa: F811
    detail = TuitionDetailService(center.factory).get_detail(enrollment_id)
    assert detail.balance <= 0
    return -detail.balance


def _reversals(center) -> list[Decimal]:  # noqa: F811
    with center.factory() as db:
        return [row.amount for row in
                db.query(TuitionAdjustment).filter_by(kind=REVERSAL).order_by(TuitionAdjustment.id)]


def _lessons(count: int) -> range:
    return range(count + 5, 5, -1)


# --- The table of the Issue ---------------------------------------------------------------


@pytest.mark.parametrize(("paid", "credit", "learned", "most", "refund", "reversed_", "balance", "left"), [
    (2_000_000, 400_000, 0, 2_000_000, 2_000_000, [400_000], 0, 0),
    (2_000_000, 400_000, 6, 1_500_000, 1_500_000, [300_000], 0, 0),
    (2_000_000, 400_000, 6, 1_500_000, 750_000, [150_000], 900_000, 750_000),
    (0, 2_400_000, 0, 0, None, [], 2_400_000, 0),
    (2_400_000, 0, 6, 1_800_000, 1_800_000, [], 0, 0),
])
def test_only_unlearned_money_is_refunded(
    center, paid, credit, learned, most, refund, reversed_, balance, left  # noqa: F811
):
    enrollment_id = _enroll(center)
    if paid:
        _pay(center, enrollment_id, paid)
    if credit:
        _credit(center, enrollment_id, credit)
    _teach(center, center.ids.old, *_lessons(learned))

    preview = center.adjustments.preview(enrollment_id)
    assert preview["refundable_amount"] == most
    assert (preview["cash_collected"], preview["credit_balance"]) == (paid, credit)
    assert preview["accrued_tuition"] == learned * 100_000
    with pytest.raises(RefundExceedsAvailableError):
        _refund(center, enrollment_id, most + D("0.01"))
    with pytest.raises(RefundExceedsAvailableError):
        center.adjustments.preview(enrollment_id, amount=most + D("0.01"))
    if refund:
        shown = center.adjustments.preview(enrollment_id, amount=refund)["credit_reversed"]
        assert shown == sum(reversed_)
        _refund(center, enrollment_id, refund)
    assert _reversals(center) == reversed_
    assert _prepaid(center, enrollment_id) == balance
    assert _refundable(center, enrollment_id) == left
    _settled(center, enrollment_id)


def test_the_reversal_is_a_ledger_row_of_its_refund_and_moves_no_money(center):  # noqa: F811
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_000_000)
    _credit(center, enrollment_id, 400_000)
    refund = _refund(center, enrollment_id, 2_000_000)
    with center.factory() as db:
        reversal = db.query(TuitionAdjustment).filter_by(kind=REVERSAL).one()
        assert reversal.origin_adjustment_id == refund.id
        assert reversal.wallet is reversal.linked_income_id is None
        assert reversal.adjustment_date == center.today
        assert db.query(TuitionAdjustment).filter_by(kind="CREDIT_ADJUSTMENT").one().amount == 400_000
        assert sorted(row.amount for row in db.query(Income)) == [-2_000_000, 2_000_000]
    detail = TuitionDetailService(center.factory).get_detail(enrollment_id)
    assert [(row.kind, row.amount) for row in detail.settlement_ledger][-1] == (REVERSAL, -400_000)
    summary = OutstandingService(center.factory).get_student_summary(center.ids.student)
    assert (summary.total_expected, summary.total_paid) == (0, 0)


# --- Repeated, odd and mixed ----------------------------------------------------------------


@pytest.mark.parametrize("seed", range(12))
def test_refunds_never_exceed_the_money_received_and_leave_no_debt(center, seed):  # noqa: F811
    """Payments, discounts, lessons and refunds in any order, with odd amounts."""
    random = Random(seed)
    terms = _manual("PERCENT", random.choice([10, 33])) if seed % 2 else {}
    enrollment_id = _enroll(center, **terms)
    received = refunded = D(0)
    taught = 0
    for step in range(14):
        action = random.choice(["pay", "credit", "teach", "refund", "refund"])
        if action == "pay":
            amount = D(random.randint(1, 60_000_000)) / 100
            _pay(center, enrollment_id, amount, days_ago=0)
            received += amount
        elif action == "credit":
            _credit(center, enrollment_id, D(random.randint(1, 30_000_000)) / 100, f"c{step}")
        elif action == "teach" and taught < 24:
            taught += 1
            with center.factory.begin() as db:
                db.add(Session(class_id=center.ids.old, session_number=taught, title="x",
                               scheduled_date=center.today, actual_date=center.today, status="Completed"))
        elif action == "refund" and (most := _refundable(center, enrollment_id)) > 0:
            amount = most if random.random() < 0.4 else max(
                (most * D(random.randint(1, 99)) / 100).quantize(D("0.01")), D("0.01"))
            _refund(center, enrollment_id, amount, f"r{step}")
            refunded += amount
            assert _refundable(center, enrollment_id) <= most - amount
            assert _prepaid(center, enrollment_id) >= 0  # never a debt
        money, credit = _settled(center, enrollment_id)
        assert money == received - refunded >= 0 and credit >= 0


def test_a_discount_of_the_contract_is_not_counted_twice(center):  # noqa: F811
    """20% off the contract (80,000 a lesson), then 120,000 off when paying 1,800,000."""
    enrollment_id = _enroll(center, **_manual("PERCENT", 20))
    _pay(center, enrollment_id, 1_800_000)
    _credit(center, enrollment_id, 70_000, "a")
    _credit(center, enrollment_id, 50_000, "b")
    _teach(center, center.ids.old, *_lessons(6))
    # 1,440,000 of 1,920,000 is unlearned, and 15/16 of it is money.
    assert _refundable(center, enrollment_id) == 1_350_000
    _refund(center, enrollment_id, 1_350_000)
    assert _reversals(center) == [90_000] and _prepaid(center, enrollment_id) == 0


def test_after_a_refund_the_student_can_learn_pay_and_be_refunded_again(center):  # noqa: F811
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_000_000)
    _credit(center, enrollment_id, 400_000)
    _teach(center, center.ids.old, *_lessons(6))
    _refund(center, enrollment_id, 1_500_000, "first")
    with center.factory.begin() as db:
        db.add_all([Session(class_id=center.ids.old, session_number=number, title="x",
                            scheduled_date=center.today, actual_date=center.today, status="Completed")
                    for number in (7, 8)])
    assert _refundable(center, enrollment_id) == 0  # owes 200,000
    _pay(center, enrollment_id, 1_000_000, days_ago=0)
    # Money 1,500,000 and credit 100,000; 800,000 is learned.
    assert _refundable(center, enrollment_id) == 750_000
    _refund(center, enrollment_id, 750_000, "second")
    assert _prepaid(center, enrollment_id) == 0
    assert _settled(center, enrollment_id) == (750_000, 50_000)


def test_waived_lessons_after_a_full_refund_release_only_their_money(center):  # noqa: F811
    """Issue #96: a restore waives the lessons missed, so less tuition is accrued."""
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_000_000)
    _credit(center, enrollment_id, 400_000)
    _teach(center, center.ids.old, *_lessons(6))
    _refund(center, enrollment_id, 1_500_000, "first")
    with center.factory.begin() as db:
        enrollment = db.get(Enrollment, enrollment_id)
        enrollment.status, enrollment.withdrawn_from_session = "WITHDRAWN", 5
    center.enrollments.restore(enrollment_id, reason="Back", actor=RECEPTION)
    detail = TuitionDetailService(center.factory).get_detail(enrollment_id)
    assert detail.net_accrued == 400_000, "lessons 5 and 6 are waived"
    assert _refundable(center, enrollment_id) == D("166666.66")
    _refund(center, enrollment_id, D("166666.66"), "second")
    assert _prepaid(center, enrollment_id) < 1


def test_a_back_dated_refund_is_held_to_both_days(center):  # noqa: F811
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_000_000, days_ago=30)
    _credit(center, enrollment_id, 400_000, days_ago=10)
    before = center.today - timedelta(days=20)
    # The discount came later. Its share is taken back too, so that day may not go into debt.
    assert center.adjustments.preview(enrollment_id, as_of_date=before)["refundable_amount"] == D("1666666.66")
    _refund(center, enrollment_id, D("1666666.66"), day=before)
    detail = TuitionDetailService(center.factory).get_detail(enrollment_id, as_of_date=before)
    assert detail.balance <= 0
    _refund(center, enrollment_id, _refundable(center, enrollment_id), "rest")
    assert _settled(center, enrollment_id)[0] == 0 and _prepaid(center, enrollment_id) < 1


# --- One command, one reversal ------------------------------------------------------------------


def test_repeating_a_refund_takes_the_credit_back_once(center):  # noqa: F811
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_000_000)
    _credit(center, enrollment_id, 400_000)
    first, second = (_refund(center, enrollment_id, 500_000) for _ in range(2))
    assert first.id == second.id and second.already_recorded is True
    assert _reversals(center) == [100_000]


def test_two_refunds_at_once_take_the_credit_back_for_one(center):  # noqa: F811
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_000_000)
    _credit(center, enrollment_id, 400_000)
    barrier = Barrier(2)

    def attempt(key: str):
        barrier.wait(timeout=10)
        try:
            return _refund(center, enrollment_id, 1_200_000, key)
        except RefundExceedsAvailableError as exc:
            return exc

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, ("a", "b")))
    assert sum(isinstance(item, RefundExceedsAvailableError) for item in results) == 1
    assert _reversals(center) == [240_000]
    assert _refundable(center, enrollment_id) == 800_000


@pytest.mark.parametrize("undo", ["void_income", "delete_income"])
def test_undoing_a_refund_gives_the_credit_back(center, undo, tmp_path):  # noqa: F811
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_000_000)
    _credit(center, enrollment_id, 400_000)
    refund = _refund(center, enrollment_id, 1_000_000)
    incomes = IncomeService(
        center.factory, StudentService(center.factory, attachments_root=tmp_path), ClassService(center.factory),
        TimelineService(center.factory), PermissionService(center.factory),
    )
    with pytest.raises(IncomeValidationError, match="thu hồi giảm giá"):
        incomes.update_income(refund.linked_income_id, amount=500_000)
    getattr(incomes, undo)(refund.linked_income_id, *(["Mistake"] if undo == "void_income" else []))
    assert _settled(center, enrollment_id) == (2_000_000, 400_000)
    assert _refundable(center, enrollment_id) == 2_000_000
    _refund(center, enrollment_id, 2_000_000, "again")
    assert _settled(center, enrollment_id) == (0, 0)


# --- Class transfers ----------------------------------------------------------------------------


def _third_class(center) -> int:  # noqa: F811
    with center.factory.begin() as db:
        row = Class(name="THIRD", course="Python", start_date=center.today, capacity=9,
                    status="ACTIVE", course_fee=2_400_000, planned_sessions=24,
                    sessions_per_week=2, duration_months=3)
        db.add(row)
        db.flush()
        return row.id


def _move(center, source_id: int, class_id: int, credit=None) -> EnrollmentTransfer:  # noqa: F811
    amount = {"transfer_all_credit": True} if credit is None else {"transferred_credit": credit}
    return center.transfers.transfer(source_id, class_id, reason="Level", actor=RECEPTION, **amount)


def test_a_transfer_moves_money_and_credit_in_proportion(center):  # noqa: F811
    source = _enroll(center)
    _pay(center, source, 2_000_000)
    _credit(center, source, 400_000)
    _teach(center, center.ids.old, *_lessons(6))
    transfer = _move(center, source, center.ids.new, 900_000)
    assert transfer.transferred_cash == 750_000
    target = transfer.target_enrollment_id
    assert _settled(center, target) == (750_000, 150_000)
    assert _settled(center, source) == (1_250_000, 250_000)
    assert (_refundable(center, target), _refundable(center, source)) == (750_000, 750_000)
    _refund(center, target, 750_000, "target")
    _refund(center, source, 750_000, "source")
    assert _prepaid(center, target) == _prepaid(center, source) == 0


def test_several_transfers_keep_the_proportion(center):  # noqa: F811
    source = _enroll(center)
    _pay(center, source, 2_000_000)
    _credit(center, source, 400_000)
    middle = _move(center, source, center.ids.new).target_enrollment_id
    assert _settled(center, source) == (0, 0)
    _pay(center, middle, 600_000, days_ago=0)
    last = _move(center, middle, _third_class(center), 1_500_000)
    assert last.transferred_cash == 1_300_000  # 2,600,000 of 3,000,000 is money
    left = _refundable(center, last.target_enrollment_id), _refundable(center, middle)
    assert left == (1_300_000, 1_300_000) and _refundable(center, source) == 0


def test_a_transfer_without_a_discount_moves_only_money(center):  # noqa: F811
    source = _enroll(center)
    _pay(center, source, D("1000000.33"))
    transfer = _move(center, source, center.ids.new)
    assert transfer.transferred_cash == transfer.transferred_credit == D("1000000.33")
    assert _refundable(center, transfer.target_enrollment_id) == D("1000000.33")


def test_an_unknown_share_is_refused_and_stays_unknown(center):  # noqa: F811
    source = _enroll(center)
    _pay(center, source, 2_000_000)
    transfer = _move(center, source, center.ids.new, 500_000)
    with center.factory.begin() as db:
        db.get(EnrollmentTransfer, transfer.id).transferred_cash = None
    for enrollment_id in (source, transfer.target_enrollment_id):
        with pytest.raises(TuitionAdjustmentValidationError, match="không xác định được"):
            center.adjustments.preview(enrollment_id)
        with pytest.raises(TuitionAdjustmentValidationError, match="không xác định được"):
            _refund(center, enrollment_id, 1)
    again = _move(center, transfer.target_enrollment_id, _third_class(center))
    assert again.transferred_credit == 500_000 and again.transferred_cash is None
    with center.factory() as db:
        assert IncomeRepository(db).sum_active_tuition_for_enrollment(again.target_enrollment_id) == 500_000


# --- Earlier refunds are listed, not corrected -----------------------------------------------------


def test_diagnostics_list_refunds_above_the_money_received(center):  # noqa: F811
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_000_000)
    _credit(center, enrollment_id, 400_000)
    service = FinanceDiagnosticsService(center.factory)

    def found():
        page = service.get_findings(as_of_date=center.today, rule_id="D13")
        assert page.state == "OK" and page.total_count == len(page.findings)
        return page.findings

    _refund(center, enrollment_id, 2_000_000)
    assert found() == ()
    _pay(center, enrollment_id, -400_000)  # What the app paid out before this rule.
    (finding,) = found()
    assert finding.enrollment_id == finding.entity_id == enrollment_id
    assert finding.observed_amount == 400_000 and finding.severity == "HIGH"
    assert "400,000.00" in finding.evidence
    assert service.export_findings_csv(as_of_date=center.today, rule_id="D13").total_count == 1
    assert _refundable(center, enrollment_id) == 0
    with center.factory.begin() as db:
        db.get(Enrollment, enrollment_id).status = "WITHDRAWN"
    assert len(found()) == 1
    assert _get(center, Enrollment, enrollment_id) is not None
