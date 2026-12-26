"""Issue #103 (FEAT-013, D-025) over RPC: opening balances and the order of closing."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import delete, select

from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.wire import decode_exception
from test_concurrent_codes import env, seeded_env  # noqa: F401
from test_rpc_reads import CLOSED_MONTH, LESSON_MONTH, TODAY

PREVIEW = "FinancialSettlementService.get_preview"
DRAFT = "FinancialSettlementService.save_draft"
CONFIRM = "FinancialSettlementService.confirm"
REOPEN = "FinancialSettlementService.reopen"
COUNTED = {"actual_closing_cash": Decimal("7000"), "actual_closing_bank": Decimal("50"),
           "comment": "Counted"}
THIS_MONTH = TODAY.replace(day=1)


def _refused(env, name: str, **arguments) -> str:  # noqa: F811
    before = env.database.fingerprint()
    response = env.rpc("admin", name, **arguments)
    assert response.status_code == 422, response.text
    error = decode_exception(response.json()["error"])
    assert type(error) is ValueError
    assert env.database.fingerprint() == before
    return str(error)


def _opening(env, day: date) -> tuple:  # noqa: F811
    shown = env.result("finance", PREVIEW, target_date=day)
    return shown["carry_state"], shown["opening_cash"], shown["opening_bank"]


def test_the_counted_balance_is_carried_and_another_one_is_refused(env) -> None:  # noqa: F811
    # The seeded month before expected 0 and counted 1000.
    assert _opening(env, LESSON_MONTH) == ("CARRIED", 1000, 0)
    for name in (DRAFT, CONFIRM):
        for stated in ({"opening_cash": Decimal("0")}, {"opening_bank": Decimal("1")}):
            message = _refused(env, name, target_date=LESSON_MONTH, **stated, **COUNTED)
            assert "Cash 1,000 ₫, Bank 0 ₫" in message
    closed = env.result("admin", CONFIRM, target_date=LESSON_MONTH,
                        opening_cash=Decimal("1000"), opening_bank=Decimal("0"), **COUNTED)
    assert (closed.opening_cash, closed.opening_bank) == (1000, 0)
    assert _opening(env, TODAY) == ("CARRIED", 7000, 50)


def test_a_draft_without_the_period_before(env) -> None:  # noqa: F811
    shown = env.result("finance", PREVIEW, target_date=TODAY)
    assert shown["carry_state"] == "WAITING" and shown["opening_cash"] is None
    assert f"cần chốt kỳ {LESSON_MONTH:%d/%m/%Y}" in shown["carry_note"]
    assert "Chưa nhập được số dư đầu kỳ" in _refused(
        env, DRAFT, target_date=TODAY, opening_cash=Decimal("0"))
    env.result("finance", DRAFT, target_date=TODAY, comment="Mine")
    assert env.result("finance", PREVIEW, target_date=TODAY)["comment"] == "Mine"


def test_the_first_period_is_entered_by_hand(env) -> None:  # noqa: F811
    with env.factory.begin() as db:
        db.execute(delete(FinancialSettlement))
    env.result("finance", DRAFT, target_date=CLOSED_MONTH, opening_cash=Decimal("12.50"))
    assert _opening(env, CLOSED_MONTH) == ("MANUAL", Decimal("12.50"), 0)


def test_closing_and_reopening_keep_the_order(env) -> None:  # noqa: F811
    env.result("admin", CONFIRM, target_date=LESSON_MONTH, **COUNTED)
    assert f"Mở lại kỳ {LESSON_MONTH:%d/%m/%Y}" in _refused(
        env, REOPEN, target_date=CLOSED_MONTH, reason="Late invoice")
    # The month before the seeded one was never closed.
    older = CLOSED_MONTH - timedelta(days=1)
    assert "kỳ sau đã chốt" in _refused(env, CONFIRM, target_date=older, **COUNTED)
    for month in (LESSON_MONTH, CLOSED_MONTH):
        env.result("admin", REOPEN, target_date=month, reason="Late invoice")
    with env.factory() as db:
        assert set(db.scalars(select(FinancialSettlement.status))) == {"DRAFT"}


def test_the_last_day_ends_at_midnight_of_the_center(env, at_center_time) -> None:  # noqa: F811
    last = THIS_MONTH - timedelta(days=1)
    at_center_time(last.year, last.month, last.day, 23, 30)
    assert f"Chỉ chốt được sau ngày cuối kỳ {last:%d/%m/%Y}" in _refused(
        env, CONFIRM, target_date=LESSON_MONTH, **COUNTED)
    # The server's own computer is on UTC and still has the last day.
    at_center_time(THIS_MONTH.year, THIS_MONTH.month, 1, 0, 30)
    assert env.result("admin", CONFIRM, target_date=LESSON_MONTH, **COUNTED).is_confirmed


def test_the_dashboard_shows_the_same_opening_balance(env) -> None:  # noqa: F811
    board = env.result("finance", "FinanceDashboardService.get_dashboard_data",
                       target_date=LESSON_MONTH)
    assert _opening(env, LESSON_MONTH)[1:] == (
        board["opening_balance"]["Cash"], board["opening_balance"]["Bank"])


def test_a_broken_chain_is_listed(env) -> None:  # noqa: F811
    with env.factory.begin() as db:
        db.add(FinancialSettlement(
            finance_period_start=LESSON_MONTH, finance_period_end=THIS_MONTH - timedelta(days=1),
            status="CONFIRMED", opening_cash=Decimal("5"),
            actual_closing_cash=Decimal("5"), actual_closing_bank=Decimal("0"),
        ))
    page = env.result("finance", "FinanceDiagnosticsService.get_findings",
                      as_of_date=TODAY, rule_id="D15")
    (finding,) = page.findings
    assert finding.entity_type == "FinancialSettlement" and "(Cash)" in finding.evidence
