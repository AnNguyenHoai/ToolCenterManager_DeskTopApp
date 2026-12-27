"""FEAT-017 (Issue #105): every income says whether it was issued an invoice."""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import Clock, reset_clock, set_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.core.permission_guard import PermissionGuard
from centermanager.core.wallet import Wallet
from centermanager.database.engine import create_engine_for_path
from centermanager.models.audit_log import AuditLog
from centermanager.models.class_ import Class
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.models.income import Income
from centermanager.models.student import Student
from centermanager.models.tuition_adjustment import TuitionAdjustment
from centermanager.services.audit_service import AuditService
from centermanager.services.class_service import ClassService
from centermanager.services.enrollment_service import EnrollmentService
from centermanager.services.financial_settlement_service import (
    INVOICE_SPLIT_FIELDS,
    FinancialSettlementService,
)
from centermanager.services.income_service import IncomeService, IncomeValidationError
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.student_service import StudentService
from centermanager.services.tuition_adjustment_service import (
    TuitionAdjustmentService,
    TuitionAdjustmentValidationError,
)
from centermanager.services.wallet_service import WalletService

D = Decimal
JAN, FEB, TODAY = date(2026, 1, 10), date(2026, 2, 10), date(2026, 2, 20)
YES, NO = "INVOICED", "NOT_INVOICED"
ADMIN = SimpleNamespace(
    id=None, username="admin", full_name="Admin", is_admin=True, is_active=True,
    role=SimpleNamespace(name="admin"), has_permission=lambda _name: True,
    permissions={"tuition.enrollment.override", "student.update", "enrollment.manage"},
)


class Center:
    """The real services on one database; today is 20/02/2026."""

    def __init__(self, factory, folder) -> None:
        self.factory = factory
        audit = AuditService(factory)
        self.incomes = IncomeService(
            factory, StudentService(factory, attachments_root=folder),
            ClassService(factory), None, None, audit_service=audit)
        self.adjustments = TuitionAdjustmentService(factory, audit_service=audit)
        self.settlements = FinancialSettlementService(factory, audit_service=audit)
        with factory.begin() as db:
            student = Student(student_code="HS-1", full_name="Student")
            course = Class(name="PY", course="Python", start_date=date(2026, 1, 1), capacity=9,
                           status="ACTIVE", course_fee=2_400_000, planned_sessions=24,
                           sessions_per_week=2, duration_months=3)
            db.add_all([student, course, FinancePeriod(
                duration_months=1, status="ACTIVE", effective_from=date(2026, 1, 1))])
            db.flush()
            self.student, self.course = student.id, course.id
        self.enrollment = EnrollmentService(factory).enroll(
            self.student, self.course, actor=ADMIN, enrolled_from_session=1,
            start_date=date(2026, 1, 1)).id

    def other(self, amount, invoice, day=FEB, wallet="CASH") -> int:
        return self.incomes.create_income(
            D(amount), "Other", wallet, day, invoice_status=invoice).id

    def tuition(self, amount, invoice, day=FEB, wallet="CASH", **more) -> int:
        return self.incomes.create_income(
            D(amount), "Tuition", wallet, day, student_id=self.student, class_id=self.course,
            enrollment_id=self.enrollment, invoice_status=invoice, **more).id

    def refund(self, amount, day=FEB, wallet="CASH", key="refund-1", **more):
        return self.adjustments.refund(
            self.enrollment, D(amount), wallet, day, reason="Moved", idempotency_key=key, **more)

    def forget(self, *income_ids) -> None:
        """Leave these as a version from before the label recorded them."""
        with self.factory.begin() as db:
            for income_id in income_ids:
                db.get(Income, income_id).invoice_status = None

    def label(self, income_id: int):
        with self.factory() as db:
            return db.get(Income, income_id).invoice_status

    def count(self, model=Income) -> int:
        with self.factory() as db:
            return db.query(model).count()

    def preview(self, day=FEB) -> dict:
        return self.settlements.get_preview(target_date=day)

    def close(self, day=JAN):
        return self.settlements.confirm(
            target_date=day, actual_closing_cash=1, actual_closing_bank=1, comment="Counted",
            **({"opening_cash": 0, "opening_bank": 0} if day == JAN else {}))

    def split(self, day=FEB) -> dict:
        """The parts that are not 0, checked against the total of their wallet."""
        preview = self.preview(day)
        for wallet in ("cash", "bank"):
            assert sum(preview[name] for name in INVOICE_SPLIT_FIELDS if name.endswith(wallet)) == (
                preview[f"income_{wallet}"])
        return {name.removeprefix("income_"): preview[name]
                for name in INVOICE_SPLIT_FIELDS if preview[name]}


@pytest.fixture
def center(test_db_path, tmp_path, monkeypatch):
    # Who may do what is checked over real RPC in tests_server.
    monkeypatch.setattr(PermissionGuard, "require", lambda self, name, user=None: None)
    engine = create_engine_for_path(test_db_path)
    set_clock(Clock(now_fn=lambda: datetime(2026, 2, 20, 9, 30), today_fn=lambda: TODAY))
    with CurrentUserContext(ADMIN):
        yield Center(sessionmaker(bind=engine, expire_on_commit=False), tmp_path)
    reset_clock()
    engine.dispose()


# --- Recording ----------------------------------------------------------------------------


@pytest.mark.parametrize("wallet", ("CASH", "BANK"))
@pytest.mark.parametrize("value", (None, "", "UNCLASSIFIED", "yes"))
def test_no_income_is_recorded_without_the_answer(center, wallet, value) -> None:
    calls = (
        lambda: center.other(5, value, wallet=wallet),
        lambda: center.tuition(5, value, wallet=wallet),
        lambda: center.incomes.create_tuition_payment_with_credit(
            amount=D(5), payment_method=wallet, payment_date=FEB,
            student_id=center.student, class_id=center.course, enrollment_id=center.enrollment,
            credit_amount=D(10), credit_reason="Sibling", invoice_status=value),
    )
    for call in calls:
        with pytest.raises(IncomeValidationError, match="Hóa đơn"):
            call()
    assert center.count() == center.count(TuitionAdjustment) == 0


def test_the_refusal_tells_the_user_of_an_older_version_to_update(center) -> None:
    with pytest.raises(IncomeValidationError, match="cập nhật ứng dụng"):
        center.incomes.create_income(D(5), "Other", "CASH", FEB)


def test_both_ways_to_record_keep_the_answer(center) -> None:
    assert center.label(center.other(5, NO, wallet="BANK")) == NO
    income, _credit = center.incomes.create_tuition_payment_with_credit(
        amount=D(5), payment_method="CASH", payment_date=FEB,
        student_id=center.student, class_id=center.course, enrollment_id=center.enrollment,
        credit_amount=D(10), credit_reason="Sibling", invoice_status=YES)
    assert center.label(income.id) == YES


def test_a_repeated_command_with_another_answer_is_a_conflict(center) -> None:
    first = center.tuition(5, YES, idempotency_key="k")
    assert center.tuition(5, YES, idempotency_key="k") == first
    with pytest.raises(IncomeValidationError):
        center.tuition(5, NO, idempotency_key="k")
    assert center.count() == 1 and center.label(first) == YES


# --- Correcting ---------------------------------------------------------------------------


def test_a_correction_is_audited_with_both_answers(center) -> None:
    income_id = center.other(5, YES)
    center.incomes.update_income(income_id, invoice_status=NO)
    assert center.label(income_id) == NO
    with center.factory() as db:
        log = db.query(AuditLog).order_by(AuditLog.id.desc()).first()
        details = json.loads(log.details)
    assert [details[key]["invoice_status"] for key in ("old_values", "new_values")] == [YES, NO]


def test_an_answer_can_be_corrected_but_not_taken_away(center) -> None:
    income_id = center.other(5, YES)
    center.incomes.update_income(income_id, note="Slip 4")
    for value in ("", "UNCLASSIFIED"):
        with pytest.raises(IncomeValidationError):
            center.incomes.update_income(income_id, invoice_status=value)
    assert center.label(income_id) == YES


def test_an_old_payment_with_a_discount_can_be_classified(center) -> None:
    income, _credit = center.incomes.create_tuition_payment_with_credit(
        amount=D(5), payment_method="CASH", payment_date=FEB,
        student_id=center.student, class_id=center.course, enrollment_id=center.enrollment,
        credit_amount=D(10), credit_reason="Sibling", invoice_status=YES)
    center.forget(income.id)
    # The money facts stay guarded, also when the label comes with them.
    with pytest.raises(IncomeValidationError):
        center.incomes.update_income(income.id, amount=D(6), invoice_status=NO)
    assert center.label(income.id) is None
    center.incomes.update_income(income.id, invoice_status=NO)
    assert center.label(income.id) == NO


def test_the_answer_of_a_closed_period_stays(center) -> None:
    income_id = center.other(5, YES, day=JAN)
    center.close()
    with pytest.raises(IncomeValidationError):
        center.incomes.update_income(income_id, invoice_status=NO)
    assert center.label(income_id) == YES
    center.settlements.reopen(target_date=JAN, reason="Wrong label")
    center.incomes.update_income(income_id, invoice_status=NO)
    assert center.label(income_id) == NO


# --- Refunds ------------------------------------------------------------------------------


@pytest.mark.parametrize("origin", (YES, NO, None))
def test_a_refund_of_a_payment_is_taken_from_the_part_of_that_payment(center, origin) -> None:
    paid = center.tuition(1000, origin or YES)
    if origin is None:
        center.forget(paid)
    refund = center.refund(300, origin_income_id=paid)
    assert center.label(refund.linked_income_id) == origin
    part = {YES: "invoiced_cash", NO: "not_invoiced_cash", None: "unclassified_cash"}[origin]
    assert center.split() == {part: 700}


def test_a_refund_cannot_contradict_its_payment(center) -> None:
    paid = center.tuition(1000, YES)
    with pytest.raises(TuitionAdjustmentValidationError, match="Có hóa đơn"):
        center.refund(300, origin_income_id=paid, invoice_status=NO)
    assert center.count() == 1


def test_a_refund_without_a_payment_needs_the_answer(center) -> None:
    center.tuition(1000, YES)
    with pytest.raises(TuitionAdjustmentValidationError, match="Hóa đơn"):
        center.refund(300)
    assert (center.count(), center.count(TuitionAdjustment)) == (1, 0)
    refund = center.refund(300, invoice_status=NO)
    assert center.label(refund.linked_income_id) == NO
    assert center.split() == {"invoiced_cash": 1000, "not_invoiced_cash": -300}


def test_a_repeated_refund_with_another_answer_is_a_conflict(center) -> None:
    center.tuition(1000, YES)
    first = center.refund(300, invoice_status=NO)
    assert center.refund(300, invoice_status=NO).id == first.id
    with pytest.raises(TuitionAdjustmentValidationError):
        center.refund(300, invoice_status=YES)
    assert center.count(TuitionAdjustment) == 1


# --- The split ----------------------------------------------------------------------------


def _fill(center) -> None:
    paid = center.tuition(1000, YES)
    center.tuition(200, NO, wallet="BANK")
    center.other("50.25", NO)
    old = [center.other(30, YES), center.other(7, YES, wallet="BANK")]
    center.incomes.void_income(center.other(999, NO), "Entered twice")
    center.refund(100, origin_income_id=paid)
    center.refund(20, wallet="BANK", key="refund-2", invoice_status=NO)
    center.other(5, YES, day=JAN)  # another period
    center.forget(*old)


def test_the_parts_add_up_with_refunds_voids_old_data_and_both_wallets(center) -> None:
    _fill(center)
    assert center.split() == {
        "invoiced_cash": 900, "not_invoiced_cash": D("50.25"), "unclassified_cash": 30,
        "not_invoiced_bank": 180, "unclassified_bank": 7,
    }
    assert center.preview()["unclassified_count"] == 2


def test_labels_change_no_total_balance_or_debt(center) -> None:
    _fill(center)

    def figures():
        preview = center.preview()
        with center.factory() as db:
            debts = OutstandingService(center.factory).get_outstanding_page(view="COURSE_BALANCES")
            assert db.query(Income).count() == 9
        return (
            {name: value for name, value in preview.items()
             if name not in INVOICE_SPLIT_FIELDS and name != "unclassified_count"},
            center.incomes.sum_incomes(),
            [(row.enrollment_id, row.paid, row.outstanding) for row in debts[0]],
        )

    before = figures()
    for value in (YES, NO, None):
        with center.factory.begin() as db:
            db.query(Income).update({"invoice_status": value})
        assert figures() == before


def test_rounding_the_parts_leaves_no_cent_over() -> None:
    rows = [("CASH", YES, D("0.0040")), ("CASH", NO, D("0.0040")), ("CASH", None, D("0.0040")),
            ("BANK", YES, D("10.0050")), ("BANK", NO, D("-3.3350"))]
    split = WalletService.split_income_by_invoice(rows)
    totals = WalletService.aggregate_wallet_rows(
        [("CASH", D("0.0120")), ("BANK", D("6.6700"))], source="test")
    for wallet in (Wallet.CASH, Wallet.BANK):
        assert sum(split[wallet].values()) == totals[wallet]
        assert all(part == part.quantize(D("0.01")) for part in split[wallet].values())


# --- The settlement -----------------------------------------------------------------------


def test_the_split_is_stored_with_the_closed_period(center) -> None:
    center.other(100, YES, day=JAN)
    center.forget(center.other(8, YES, day=JAN, wallet="BANK"))
    live = center.split(JAN)
    row = center.close()
    assert (row.income_invoiced_cash, row.income_unclassified_bank) == (100, 8)
    assert center.split(JAN) == live
    assert center.preview(JAN)["unclassified_count"] == 0  # nothing left to warn about
    with center.factory() as db:
        details = json.loads(db.query(AuditLog).filter(
            AuditLog.entity_type == "FinancialSettlement"
        ).order_by(AuditLog.id.desc()).first().details)
    assert D(str(details["income_invoiced_cash"])) == 100


def test_a_period_closed_before_has_no_split_until_it_is_closed_again(center) -> None:
    center.other(100, YES, day=JAN)
    old = center.other(8, YES, day=JAN)
    center.close()
    center.forget(old)
    with center.factory.begin() as db:
        row = db.query(FinancialSettlement).one()
        for name in INVOICE_SPLIT_FIELDS:
            setattr(row, name, None)
    preview = center.preview(JAN)
    assert [preview[name] for name in INVOICE_SPLIT_FIELDS] == [None] * 6
    assert preview["income_cash"] == 108

    center.settlements.reopen(target_date=JAN, reason="Classify")
    center.close()
    assert center.split(JAN) == {"invoiced_cash": 100, "unclassified_cash": 8}


# --- The list -----------------------------------------------------------------------------


def test_the_list_total_and_file_follow_the_filter(center) -> None:
    ids = {YES: center.other(1, YES), NO: center.other(2, NO), "UNCLASSIFIED": center.other(4, NO)}
    center.forget(ids["UNCLASSIFIED"])
    labels = {YES: "Có hóa đơn", NO: "Không hóa đơn", "UNCLASSIFIED": "Chưa phân loại"}
    for value, amount in ((YES, 1), (NO, 2), ("UNCLASSIFIED", 4)):
        rows, total = center.incomes.list_incomes(invoice_status=value)
        assert ([row.id for row in rows], total) == ([ids[value]], 1)
        assert center.incomes.sum_incomes(invoice_status=value) == amount
        content = center.incomes.read_voucher_export(invoice_status=value).csv_text
        (line,) = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
        assert line["Hóa đơn"] == labels[value]
    assert center.incomes.list_incomes()[1] == 3
    with pytest.raises(IncomeValidationError):
        center.incomes.list_incomes(invoice_status="yes")
