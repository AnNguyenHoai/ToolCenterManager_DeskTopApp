"""Issue #64 (AD-07): the books are closed on every saved entry, and on no later one."""

from __future__ import annotations

import threading
import time
from collections import Counter
from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select, text

from centermanager.models.expense import Expense
from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.models.income import Income
from centermanager.models.tuition_adjustment import TuitionAdjustment
from centermanager.models.wallet_transfer import WalletTransfer
from centermanager.repositories.finance_period_repository import FinancePeriodRepository
from centermanager.repositories.financial_settlement_repository import (
    FinancialSettlementRepository,
)
from centermanager.services.expense_service import ExpenseValidationError
from centermanager.services.income_service import IncomeValidationError
from centermanager.services.opening_balance import chain_problems
from centermanager.services.tuition_adjustment_service import TuitionAdjustmentValidationError
from centermanager.services.wallet_transfer_service import WalletTransferValidationError
from centermanager.wire import decode, decode_exception
from test_concurrent_codes import WAIT_SECONDS, env, seeded_env  # noqa: F401
from test_rpc_reads import TODAY
from test_rpc_writes import WRITE_CASES

WRITERS = 4
# One month for each round; January 2020 is closed in the seeded data.
MONTHS = [date(2020 + n // 12, n % 12 + 1, 1) for n in range(1, 25)]
CONFIRM = "FinancialSettlementService.confirm"
REOPEN = "FinancialSettlementService.reopen"
REFUND = "TuitionAdjustmentService.refund"
COUNTED = {"actual_closing_cash": Decimal("0"), "actual_closing_bank": Decimal("0"),
           "comment": "Counted"}


def _run(*work) -> None:
    """Run each callable in its own thread and report what any of them raised."""
    failures = []

    def guarded(call) -> None:
        try:
            call()
        except BaseException as exc:
            failures.append(exc)

    threads = [threading.Thread(target=guarded, args=(call,)) for call in work]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if failures:
        raise failures[0]


def _error(response) -> str:
    return str(decode_exception(response.json()["error"]))


def _booked(db, month: date) -> dict[str, Decimal]:
    """The rows of the month, added up here rather than by the settlement."""
    end = date(month.year + month.month // 12, month.month % 12 + 1, 1)
    totals = {}
    for kind, model, status in (("income", Income, "ACTIVE"), ("expense", Expense, "Completed")):
        for wallet in ("CASH", "BANK"):
            totals[f"{kind}_{wallet.lower()}"] = db.scalar(
                select(func.coalesce(func.sum(model.amount), 0)).where(
                    model.payment_date >= month, model.payment_date < end,
                    model.payment_method == wallet, model.status == status,
                    model.deleted_at.is_(None),
                )
            )
    for wallet in ("CASH", "BANK"):
        for direction, column in (("in", WalletTransfer.to_wallet),
                                  ("out", WalletTransfer.from_wallet)):
            totals[f"transfer_{direction}_{wallet.lower()}"] = db.scalar(
                select(func.coalesce(func.sum(WalletTransfer.amount), 0)).where(
                    WalletTransfer.transfer_date >= month, WalletTransfer.transfer_date < end,
                    column == wallet, WalletTransfer.status == "ACTIVE",
                )
            )
    return totals


def _closed_totals(db, month: date) -> dict[str, Decimal]:
    row = db.scalars(select(FinancialSettlement).where(
        FinancialSettlement.finance_period_start == month
    )).one()
    assert row.status == "CONFIRMED"
    return {name: getattr(row, name)
            for name in ("income_cash", "income_bank", "expense_cash", "expense_bank",
                         "transfer_in_cash", "transfer_out_cash",
                         "transfer_in_bank", "transfer_out_bank")}


def _nothing_closed(env) -> None:  # noqa: F811
    """Without the seeded closed period, so the months of the test come first."""
    with env.factory.begin() as db:
        db.execute(delete(FinancialSettlement))


def _assert_chain(env) -> None:  # noqa: F811
    with env.factory() as db:
        confirmed = db.scalars(select(FinancialSettlement).where(
            FinancialSettlement.status == "CONFIRMED"
        ).order_by(FinancialSettlement.finance_period_start)).all()
        assert chain_problems(confirmed) == []


def test_an_entry_is_in_the_closed_totals_or_refused(env) -> None:  # noqa: F811
    _nothing_closed(env)
    for month in MONTHS:
        day = month.replace(day=15)
        started = threading.Barrier(WRITERS + 1, timeout=WAIT_SECONDS)
        accepted: list[Decimal] = []

        def write(worker: int) -> None:
            wallet = ("CASH", "BANK")[worker // 2]
            for attempt in range(500):
                amount = Decimal(1000 + worker) + Decimal(attempt) / 100
                if worker % 2:
                    response = env.rpc("finance", "IncomeService.create_income",
                                       amount, "Other", wallet, day, invoice_status="NOT_INVOICED")
                else:
                    response = env.rpc("finance", "ExpenseService.create_expense",
                                       "Office Rent", "Rent", amount, wallet, day)
                if attempt == 0:
                    assert response.status_code == 200, response.text
                    started.wait()
                if response.status_code != 200:
                    assert response.status_code == 422, response.text
                    assert "closed" in _error(response)
                    return
                accepted.append(amount)
            raise AssertionError("the period was never closed")

        def close() -> None:
            started.wait()
            response = env.rpc("admin", CONFIRM, target_date=day, **COUNTED)
            assert response.status_code == 200, response.text

        _run(*(lambda worker=worker: write(worker) for worker in range(WRITERS)), close)

        with env.factory() as db:
            closed = _closed_totals(db, month)
            assert closed == _booked(db, month), month
            assert sum(closed.values()) == sum(accepted), month


def test_a_transfer_or_its_cancelling_is_in_the_closed_totals_or_refused(env) -> None:  # noqa: F811
    _nothing_closed(env)
    for month in MONTHS:
        day = month.replace(day=15)
        started = threading.Barrier(WRITERS + 1, timeout=WAIT_SECONDS)

        def write(worker: int) -> None:
            source, target = (("CASH", "BANK"), ("BANK", "CASH"))[worker % 2]
            last = None
            for attempt in range(500):
                if worker < 2 or attempt % 2 == 0:
                    response = env.rpc("finance", "WalletTransferService.create_transfer",
                                       day, source, target, Decimal(1000 + worker + attempt))
                else:
                    response = env.rpc("finance", "WalletTransferService.void_transfer",
                                       last, "Entered twice")
                if attempt == 0:
                    assert response.status_code == 200, response.text
                    started.wait()
                if response.status_code != 200:
                    assert response.status_code == 422, response.text
                    assert "closed" in _error(response)
                    return
                last = decode(response.json()["result"]).id
            raise AssertionError("the period was never closed")

        def close() -> None:
            started.wait()
            response = env.rpc("admin", CONFIRM, target_date=day, **COUNTED)
            assert response.status_code == 200, response.text

        _run(*(lambda worker=worker: write(worker) for worker in range(WRITERS)), close)

        with env.factory() as db:
            closed = _closed_totals(db, month)
            assert closed == _booked(db, month), month
        assert closed["transfer_in_bank"] == closed["transfer_out_cash"] > 0
        assert closed["transfer_in_cash"] == closed["transfer_out_bank"]


def test_mixed_writes_around_closing_never_deadlock(env) -> None:  # noqa: F811
    """Refunds and payments of one contract, moves between months, closing and reopening."""
    _nothing_closed(env)
    ids = env.ids
    first, second = date(2021, 3, 10), date(2021, 4, 10)
    contract = {"student_id": ids.student, "class_id": ids.class_, "enrollment_id": ids.enrollment}
    moved = [
        env.result("admin", "IncomeService.create_income", Decimal("5000"), "Other", "CASH", day,
                   invoice_status="NOT_INVOICED").id
        for day in (first, second)
    ]
    paid = env.result("admin", "ExpenseService.create_expense", "Office Rent", "Rent",
                      Decimal("700"), "BANK", first).id
    env.result("admin", "IncomeService.create_income", Decimal("500000"), "Tuition", "CASH",
               date(2021, 2, 10), invoice_status="INVOICED", **contract)
    statuses: Counter = Counter()
    refused: Counter = Counter()
    start = threading.Barrier(8, timeout=WAIT_SECONDS)

    def repeat(step):
        def work() -> None:
            start.wait()
            for number in range(12):
                # Another edit may be saved after this one has read its rows. Then the
                # user loads the new version and saves again.
                while (response := step(number)).status_code == 409:
                    pass
                statuses[response.status_code] += 1
                if response.status_code != 200:
                    assert response.status_code == 422, response.text
                    refused[_error(response)] += 1
        return work

    def days(number: int) -> tuple[date, date]:
        return (first, second) if number % 2 else (second, first)

    def settle(day: date):
        def step(number: int):
            if number % 2:
                return env.rpc("admin", REOPEN, target_date=day, reason="Late invoice")
            return env.rpc("admin", CONFIRM, target_date=day, **COUNTED)
        return step

    _run(
        repeat(lambda n: env.rpc("finance", "IncomeService.create_income", Decimal("900"),
                                 "Tuition", "CASH", days(n)[0], invoice_status="INVOICED",
                                 **contract)),
        repeat(lambda n: env.rpc("finance", REFUND, ids.enrollment, Decimal("10"), "BANK",
                                 days(n)[1], reason="Overpaid", idempotency_key=f"mixed-{n}",
                                 invoice_status="INVOICED")),
        repeat(lambda n: env.rpc("finance", "IncomeService.update_income", moved[0],
                                 payment_date=days(n)[0])),
        repeat(lambda n: env.rpc("finance", "IncomeService.update_income", moved[n % 2],
                                 payment_date=days(n)[1])),
        repeat(lambda n: env.rpc("finance", "ExpenseService.update_expense", paid,
                                 payment_date=days(n)[0], amount=Decimal(700 + n))),
        repeat(lambda n: env.rpc("finance", "WalletTransferService.create_transfer", days(n)[0],
                                 "CASH", "BANK", Decimal(100 + n))),
        repeat(settle(first)), repeat(settle(second)),
    )

    assert sum(statuses.values()) == 8 * 12 and statuses[200] > 0
    for message in refused:
        assert any(part in message for part in (
            "closed", "has just moved",
            # The two months are closed in order and reopened in the reverse order.
            "kỳ sau đã chốt", "cần chốt kỳ", "Chỉ mở lại được",
            # After such a refusal the next step finds the period as it was.
            "Only a CONFIRMED", "No financial settlement", "immutable",
        )), message
    _assert_chain(env)
    # Whatever the order was, closing now agrees with the rows.
    with env.factory() as db:
        open_months = [
            day for day in (first, second)
            if db.scalars(select(FinancialSettlement.status).where(
                FinancialSettlement.finance_period_start == day.replace(day=1)
            )).one() == "DRAFT"
        ]
    if open_months == [first]:
        env.result("admin", REOPEN, target_date=second, reason="Closed before March")
        open_months.append(second)
    for day in open_months:
        env.result("admin", CONFIRM, target_date=day, **COUNTED)
    with env.factory() as db:
        for month in (first.replace(day=1), second.replace(day=1)):
            assert _closed_totals(db, month) == _booked(db, month)
    _assert_chain(env)


# --- Periods that follow each other (Issue #103) ----------------------------------------


def _counted(amount: int) -> dict:
    return {"actual_closing_cash": Decimal(amount), "actual_closing_bank": Decimal("0"),
            "comment": "Counted"}


def _together(*calls) -> list[int]:
    start = threading.Barrier(len(calls), timeout=WAIT_SECONDS)
    answers = [None] * len(calls)

    def work(number: int) -> None:
        start.wait()
        # 409: the other call changed a row after this one had stated its version.
        while (answer := calls[number]()).status_code == 409:
            pass
        answers[number] = answer

    _run(*(lambda number=number: work(number) for number in range(len(calls))))
    assert all(answer.status_code in (200, 422) for answer in answers), [a.text for a in answers]
    return [answer.status_code for answer in answers]


def test_two_neighbouring_periods_closed_at_once_leave_no_broken_chain(env) -> None:  # noqa: F811
    first, second = date(2021, 3, 10), date(2021, 4, 10)
    for _ in range(15):
        _nothing_closed(env)
        # Neither is closed yet, so either form shows a balance entered by hand.
        statuses = _together(
            lambda: env.rpc("admin", CONFIRM, target_date=first, **_counted(5000)),
            lambda: env.rpc("admin", CONFIRM, target_date=second, opening_cash=Decimal("1"),
                            opening_bank=Decimal("0"), **_counted(7000)),
        )
        assert sorted(statuses) == [200, 422]
        _assert_chain(env)


def test_a_period_is_not_closed_on_one_that_is_being_reopened(env) -> None:  # noqa: F811
    first, second = date(2021, 3, 10), date(2021, 4, 10)
    for _ in range(15):
        _nothing_closed(env)
        env.result("admin", CONFIRM, target_date=first, **_counted(5000))
        statuses = _together(
            lambda: env.rpc("admin", REOPEN, target_date=first, reason="Late invoice"),
            lambda: env.rpc("admin", CONFIRM, target_date=second, **_counted(7000)),
        )
        # Reopened first: April becomes the first closed period and opens by hand.
        assert 200 in statuses
        with env.factory() as db:
            closed = db.scalars(select(FinancialSettlement).where(
                FinancialSettlement.status == "CONFIRMED")).all()
        openings = {row.finance_period_start.month: row.opening_cash for row in closed}
        assert openings in ({3: 0, 4: 5000}, {4: 0}), openings


@pytest.mark.parametrize("name", ["FinancialSettlementService.save_draft", CONFIRM, REOPEN])
def test_settlements_of_all_periods_wait_for_each_other(env, name) -> None:  # noqa: F811
    args, kwargs = WRITE_CASES[name](env.ids)
    with env.factory() as other:
        FinancialSettlementRepository(other).lock_chain()
        with _waiting_call(other, lambda: env.rpc("admin", name, *args, **kwargs)) as waiting:
            pid, answers = waiting
            assert other.scalar(text(
                "SELECT count(*) FROM pg_locks WHERE pid = :pid AND locktype = 'transactionid'"
            ), {"pid": pid}) == 0
    assert answers[0].status_code == 200, answers[0].text


# --- Which lock each command takes ----------------------------------------------------

# Command -> the day whose period it touches, and whether closing refuses it.
LEDGER_WRITES = {
    "IncomeService.create_income": ("today", True),
    "IncomeService.create_tuition_credit_only": ("today", True),
    "IncomeService.create_tuition_payment_with_credit": ("today", True),
    "IncomeService.update_income": ("lesson_day", True),
    "IncomeService.void_income": ("lesson_day", True),
    "IncomeService.delete_income": ("lesson_day", True),
    "ExpenseService.create_expense": ("today", True),
    "ExpenseService.update_expense": ("lesson_day", True),
    "ExpenseService.reimburse_expense": ("today", True),
    "ExpenseService.delete_expense": ("lesson_day", True),
    "WalletTransferService.create_transfer": ("today", True),
    "WalletTransferService.void_transfer": ("lesson_day", True),
    "TuitionAdjustmentService.refund": ("today", True),
    "TuitionAdjustmentService.credit_adjustment": ("today", True),
    "EnrollmentTransferService.transfer": ("today", False),
    "ClassService.archive_class": ("today", False),
}
_WAITING = (
    "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
    " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
)


@contextmanager
def _waiting_call(other_user, call):
    """Start ``call`` and yield its database process once it waits for ``other_user``."""
    answers = []
    thread = threading.Thread(target=lambda: answers.append(call()))
    thread.start()
    try:
        deadline = time.monotonic() + WAIT_SECONDS
        while not (waiting := other_user.scalars(text(_WAITING)).all()):
            assert thread.is_alive(), f"did not wait: {answers}"
            assert time.monotonic() < deadline, "did not reach the lock"
            time.sleep(0.02)
        (pid,) = waiting
        yield pid, answers
    finally:
        other_user.rollback()
        thread.join(WAIT_SECONDS)


@pytest.mark.parametrize("name", LEDGER_WRITES)
def test_a_ledger_write_waits_for_the_closing_of_its_period(env, name) -> None:  # noqa: F811
    day_name, refused = LEDGER_WRITES[name]
    day = TODAY if day_name == "today" else env.ids.lesson_day
    args, kwargs = WRITE_CASES[name](env.ids)
    with env.factory() as closing:
        FinancePeriodRepository(closing).lock_ledger([day], exclusive=True)
        with _waiting_call(closing, lambda: env.rpc("admin", name, *args, **kwargs)) as waiting:
            pid, answers = waiting
            # A row lock taken before this wait could be part of a deadlock.
            assert closing.scalar(text(
                "SELECT count(*) FROM pg_locks WHERE pid = :pid AND locktype = 'transactionid'"
            ), {"pid": pid}) == 0
            start = day.replace(day=1)
            closing.add(FinancialSettlement(
                finance_period_start=start, finance_period_end=day, status="CONFIRMED",
            ))
            closing.commit()
    (response,) = answers
    if refused:
        assert response.status_code == 422, response.text
        assert "closed" in _error(response)
    else:
        assert response.status_code == 200, response.text


@pytest.mark.parametrize("name", [
    "FinancePeriodService.configure", "FinancePeriodService.deactivate",
    "FinancialSettlementService.save_draft", CONFIRM,
])
def test_closing_and_the_setup_wait_for_a_ledger_write(env, name) -> None:  # noqa: F811
    args, kwargs = WRITE_CASES[name](env.ids)
    with env.factory() as writer:
        FinancePeriodRepository(writer).lock_ledger([env.ids.lesson_day])
        with _waiting_call(writer, lambda: env.rpc("admin", name, *args, **kwargs)) as waiting:
            # Other entries of the same period do not wait for this one.
            args, kwargs = WRITE_CASES["ExpenseService.delete_expense"](env.ids)
            if not name.startswith("Finan"):
                env.result("finance", "ExpenseService.delete_expense", *args, **kwargs)
    (response,) = waiting[1]
    assert response.status_code == 200, response.text


def test_reopening_waits_for_a_reader_of_the_closed_period(env) -> None:  # noqa: F811
    args, kwargs = WRITE_CASES[REOPEN](env.ids)
    with env.factory() as writer:
        FinancePeriodRepository(writer).lock_ledger([kwargs["target_date"]])
        with _waiting_call(writer, lambda: env.rpc("admin", REOPEN, *args, **kwargs)) as waiting:
            pass
    assert waiting[1][0].status_code == 200


def test_entries_of_one_period_do_not_wait_for_each_other(env) -> None:  # noqa: F811
    with env.factory() as writer:
        FinancePeriodRepository(writer).lock_ledger([TODAY])
        for name in ("IncomeService.create_income", "ExpenseService.create_expense",
                     "WalletTransferService.create_transfer"):
            args, kwargs = WRITE_CASES[name](env.ids)
            env.result("finance", name, *args, **kwargs)
        writer.rollback()


# --- One submission, one row ------------------------------------------------------------

# Command -> its table and the same command with other details.
SUBMISSIONS = {
    "IncomeService.create_income": (Income, IncomeValidationError, {"note": "Another"}),
    "IncomeService.create_tuition_payment_with_credit": (
        Income, IncomeValidationError, {"amount": Decimal("199999")}),
    "IncomeService.create_tuition_credit_only": (
        TuitionAdjustment, TuitionAdjustmentValidationError, {"credit_amount": Decimal("2999")}),
    "ExpenseService.create_expense": (Expense, ExpenseValidationError, {"note": "Another"}),
    "WalletTransferService.create_transfer": (
        WalletTransfer, WalletTransferValidationError, {"note": "Another"}),
    REFUND: (TuitionAdjustment, TuitionAdjustmentValidationError, {"reason": "Another"}),
    "TuitionAdjustmentService.credit_adjustment": (
        TuitionAdjustment, TuitionAdjustmentValidationError, {"reason": "Another"}),
}


def _count(env, model) -> int:  # noqa: F811
    with env.factory() as db:
        return db.scalar(select(func.count()).select_from(model))


def _id(response) -> int:
    assert response.status_code == 200, response.text
    result = decode(response.json()["result"])
    return (result[0] if isinstance(result, tuple) else result).id


@pytest.mark.parametrize("name", SUBMISSIONS)
def test_the_same_key_saves_one_row(env, name) -> None:  # noqa: F811
    model, error, other = SUBMISSIONS[name]
    args, kwargs = WRITE_CASES[name](env.ids)
    before = _count(env, model)

    first = _id(env.rpc("finance", name, *args, **kwargs))
    assert _id(env.rpc("finance", name, *args, **kwargs)) == first
    assert _count(env, model) == before + 1

    different = env.rpc("finance", name, *args, **{**kwargs, **other})
    assert different.status_code == 422, different.text
    assert isinstance(decode_exception(different.json()["error"]), error)
    assert _count(env, model) == before + 1


@pytest.mark.parametrize("name", SUBMISSIONS)
def test_the_same_key_sent_at_the_same_time_saves_one_row(env, name) -> None:  # noqa: F811
    model, _, _ = SUBMISSIONS[name]
    args, kwargs = WRITE_CASES[name](env.ids)
    before = _count(env, model)
    for round_ in range(5):
        key = {"idempotency_key": f"round-{round_}"}
        amounts = {k: v for k, v in kwargs.items() if k != "idempotency_key"}
        start = threading.Barrier(WRITERS, timeout=WAIT_SECONDS)
        ids = []

        def send() -> None:
            start.wait()
            ids.append(_id(env.rpc("finance", name, *args, **amounts, **key)))

        _run(*[send] * WRITERS)
        assert len(ids) == WRITERS and len(set(ids)) == 1
        assert _count(env, model) == before + round_ + 1
