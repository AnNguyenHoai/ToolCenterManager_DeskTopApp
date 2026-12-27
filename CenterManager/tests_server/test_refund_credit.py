"""Issue #109 (BUG-036, D-028) through the real server, and its PostgreSQL migration."""

from __future__ import annotations

import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, inspect, select, text

import older_transfers
from centermanager.models.enrollment_transfer import EnrollmentTransfer
from centermanager.models.income import Income
from centermanager.models.tuition_adjustment import TuitionAdjustment
from centermanager.repositories.income_repository import IncomeRepository
from centermanager.services.tuition_adjustment_service import RefundExceedsAvailableError
from centermanager.wire import decode_exception
from test_concurrent_codes import WAIT_SECONDS, env, seeded_env  # noqa: F401
from test_concurrent_finance import _run
from test_enrollment_scope import _class, _enroll, _student, _teach
from test_postgres_migrations import ROOT, _assert_schema_matches_metadata, _empty_database
from test_rpc_reads import TODAY

FEE = Decimal("100000")  # 8 lessons, 800,000 in all
PREVIEW, REFUND = "TuitionAdjustmentService.preview", "TuitionAdjustmentService.refund"
TRANSFER = "EnrollmentTransferService.transfer"


def _contract(env, paid, credit, learned: int = 0) -> tuple[int, int, int]:  # noqa: F811
    """(enrollment, student, class) of a contract that was paid partly with a discount."""
    class_id, lessons = _class(env)
    student = _student(env)
    enrollment = _enroll(env, student, class_id)
    contract = {"student_id": student, "class_id": class_id, "enrollment_id": enrollment}
    if paid and credit:
        env.result("finance", "IncomeService.create_tuition_payment_with_credit", **contract,
                   amount=Decimal(paid), payment_method="CASH", payment_date=TODAY,
                   credit_amount=Decimal(credit), credit_reason="Discount",
                   invoice_status="INVOICED")
    elif paid:
        env.result("finance", "IncomeService.create_income", Decimal(paid), "Tuition", "CASH",
                   TODAY, invoice_status="INVOICED", **contract)
    else:
        env.result("finance", "TuitionAdjustmentService.credit_adjustment", enrollment,
                   Decimal(credit), TODAY, reason="Waived", idempotency_key=f"w{enrollment}")
    _teach(env, lessons, *range(1, learned + 1))
    return enrollment, student, class_id


def _refund(env, enrollment: int, amount, key: str = "refund"):  # noqa: F811
    return env.rpc("finance", REFUND, enrollment, Decimal(amount), "CASH", TODAY,
                   reason="Stops", idempotency_key=f"{key}-{enrollment}", invoice_status="INVOICED")


def _reversed(env, enrollment: int) -> list[Decimal]:  # noqa: F811
    with env.factory() as db:
        return list(db.scalars(select(TuitionAdjustment.amount).where(
            TuitionAdjustment.enrollment_id == enrollment,
            TuitionAdjustment.kind == TuitionAdjustment.KIND_CREDIT_REVERSAL,
        ).order_by(TuitionAdjustment.id)))


def _balance(env, enrollment: int) -> Decimal:  # noqa: F811
    detail = env.result("finance", "TuitionDetailService.get_detail", enrollment)
    assert detail.paid == sum(row.amount for row in detail.settlement_ledger)
    with env.factory() as db:
        assert detail.paid == IncomeRepository(db).sum_active_tuition_for_enrollment(enrollment)
    return -detail.balance


@pytest.mark.parametrize(("paid", "credit", "learned", "most", "refund", "reversed_", "balance", "left"), [
    # The table of the Issue for 8 lessons instead of 24.
    (600_000, 200_000, 0, 600_000, 600_000, [200_000], 0, 0),
    (600_000, 200_000, 2, 450_000, 450_000, [150_000], 0, 0),
    (600_000, 200_000, 2, 450_000, 225_000, [75_000], 300_000, 225_000),
    (800_000, 0, 2, 600_000, 600_000, [], 0, 0),
])
def test_only_unlearned_money_is_refunded(
    env, paid, credit, learned, most, refund, reversed_, balance, left  # noqa: F811
) -> None:
    enrollment, *_ = _contract(env, paid, credit, learned)
    preview = env.result("finance", PREVIEW, enrollment)
    assert preview["refundable_amount"] == most
    assert (preview["cash_collected"], preview["credit_balance"], preview["accrued_tuition"]) == (
        paid, credit, learned * FEE)
    chosen = env.result("finance", PREVIEW, enrollment, amount=Decimal(refund))
    assert chosen["credit_reversed"] == sum(reversed_)
    too_much = _refund(env, enrollment, most + Decimal("0.01"), "over")
    assert too_much.status_code == 422
    assert type(decode_exception(too_much.json()["error"])) is RefundExceedsAvailableError
    assert _reversed(env, enrollment) == []

    assert _refund(env, enrollment, refund).status_code == 200
    assert _reversed(env, enrollment) == reversed_
    assert _balance(env, enrollment) == balance
    assert env.result("finance", PREVIEW, enrollment)["refundable_amount"] == left


def test_a_waiver_is_never_paid_out(env) -> None:  # noqa: F811
    enrollment, *_ = _contract(env, 0, 800_000)
    preview = env.result("finance", PREVIEW, enrollment)
    assert (preview["refundable_amount"], preview["credit_balance"]) == (0, 800_000)
    assert _refund(env, enrollment, 1).status_code == 422
    assert _balance(env, enrollment) == 800_000


def test_a_transfer_moves_money_in_proportion_and_hides_it_like_the_credit(env) -> None:  # noqa: F811
    enrollment, *_ = _contract(env, 600_000, 200_000)
    target_class, _ = _class(env)
    moved = env.result("manager", TRANSFER, enrollment, target_class,
                       transferred_credit=Decimal("400000"), reason="Level")
    assert moved.transferred_cash == 300_000
    target = moved.target_enrollment_id
    for item in (enrollment, target):
        assert env.result("finance", PREVIEW, item)["refundable_amount"] == 300_000
        assert _refund(env, item, 300_000).status_code == 200
        assert (_reversed(env, item), _balance(env, item)) == ([100_000], 0)
    with env.factory.begin() as db:
        db.get(EnrollmentTransfer, moved.id).transferred_cash = None
    refused = _refund(env, target, 1, "unknown")
    assert refused.status_code == 422
    assert "không xác định được" in str(decode_exception(refused.json()["error"]))


def test_the_same_refund_sent_together_is_one_refund_and_one_reversal(env) -> None:  # noqa: F811
    enrollment, *_ = _contract(env, 600_000, 200_000)
    start, answers = threading.Barrier(6, timeout=WAIT_SECONDS), []

    def send() -> None:
        start.wait()
        answers.append(_refund(env, enrollment, 300_000))

    _run(*[send] * 6)
    assert {answer.status_code for answer in answers} == {200}, answers
    assert _reversed(env, enrollment) == [100_000]
    with env.factory() as db:
        assert db.scalars(select(Income.amount).where(
            Income.enrollment_id == enrollment, Income.amount < 0)).all() == [-300_000]


def test_refunds_payments_and_a_transfer_together_never_pay_out_a_discount(env) -> None:  # noqa: F811
    enrollment, student, class_id = _contract(env, 600_000, 200_000, learned=2)
    target_class, _ = _class(env)
    start, answers = threading.Barrier(6, timeout=WAIT_SECONDS), []

    def together(call) -> None:
        start.wait()
        answers.append(call())

    _run(
        *(lambda key=key: together(lambda: _refund(env, enrollment, 200_000, key)) for key in "abcd"),
        lambda: together(lambda: env.rpc(
            "admin", TRANSFER, enrollment, target_class, transfer_all_credit=True, reason="Level")),
        lambda: together(lambda: env.rpc(
            "finance", "IncomeService.create_tuition_payment_with_credit", student_id=student,
            class_id=class_id, enrollment_id=enrollment, amount=Decimal("90000"),
            payment_method="CASH", payment_date=TODAY, credit_amount=Decimal("30000"),
            credit_reason="Discount", invoice_status="INVOICED")),
    )
    assert {answer.status_code for answer in answers} <= {200, 422}, answers
    with env.factory() as db:
        moved = db.scalars(select(EnrollmentTransfer).where(
            EnrollmentTransfer.source_enrollment_id == enrollment)).one()
        assert 0 <= moved.transferred_cash <= moved.transferred_credit
        refunded = -db.scalar(select(func.coalesce(func.sum(Income.amount), 0)).where(
            Income.enrollment_id == enrollment, Income.amount < 0))
    # 200,000 of the 800,000 is learned, and a quarter of every amount was a discount.
    assert refunded + moved.transferred_cash <= 450_000 + 90_000
    # Rounded down, at most 0.0001 for each refund.
    assert abs(sum(_reversed(env, enrollment)) - refunded / 3) < Decimal("0.001")
    assert _balance(env, enrollment) >= 0


def test_an_earlier_day_is_held_to_todays_lessons(env) -> None:  # noqa: F811
    enrollment, *_ = _contract(env, 600_000, 200_000, learned=2)
    with env.factory.begin() as db:
        for model, column in ((Income, "payment_date"), (TuitionAdjustment, "adjustment_date")):
            for row in db.scalars(select(model).where(model.enrollment_id == enrollment)):
                setattr(row, column, TODAY - timedelta(days=9))
    earlier = env.result("finance", PREVIEW, enrollment, as_of_date=TODAY - timedelta(days=5))
    assert earlier["refundable_amount"] == 450_000


# --- The migration --------------------------------------------------------------------------


def test_the_migration_keeps_the_ledger_and_records_the_money(monkeypatch) -> None:
    config = Config(str(ROOT / "alembic_server.ini"))
    old, new = "tech107b_center_settings", "bug036_credit_reversal"
    with _empty_database(monkeypatch) as engine:
        command.upgrade(config, old)
        with engine.begin() as connection:
            expected = older_transfers.store(connection)
        with engine.connect() as connection:
            before = older_transfers.snapshot(connection)

        command.upgrade(config, "head")
        _assert_schema_matches_metadata(engine)
        with engine.connect() as connection:
            assert older_transfers.snapshot(connection) == before
            money = older_transfers.money_moved(connection)
        assert {name: money[row] for row, (name, _) in expected.items()} == dict(expected.values())

        command.downgrade(config, old)
        checks = inspect(engine).get_check_constraints("tuition_adjustments")
        assert len(checks) == 3 and "REVERSAL" not in str(checks)
        command.upgrade(config, new)
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO tuition_adjustments (id, enrollment_id, kind, amount, adjustment_date,"
                " reason, idempotency_key, origin_adjustment_id)"
                " VALUES (900, 1, 'CREDIT_REVERSAL', 1, DATE '2026-12-20', 'x', 'reversal', 1)"
            ))
        with pytest.raises(RuntimeError, match="taken credit back"):
            command.downgrade(config, old)
