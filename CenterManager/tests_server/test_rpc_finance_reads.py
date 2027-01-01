"""TECH-108a: finance figures over RPC equal the desktop app on SQLite, to the last dong.

The same bookkeeping is done twice through the real services: once on SQLite, as
the desktop app keeps it, and once on PostgreSQL behind the server. The center's
clock shows 01:30 on 5 December 2026 while the operating system is still on
4 December (UTC), so a figure that follows the computer's date is wrong here.
"""

from __future__ import annotations

import os
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

import centermanager.models  # noqa: F401
from centermanager.core.clock import get_clock, set_clock, zoned_clock
from centermanager.database.base import Base
from centermanager.database.seed import seed_roles_and_permissions
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.expense import Expense
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.income import Income
from centermanager.models.parent import Parent
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.models.user import User
from centermanager.security.password import hash_password
from centermanager.services.expense_service import ExpenseService
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.wire import decode_exception, encode
from centermanager_server.app import create_app
from centermanager_server.db import create_session_factory
from centermanager_server.rpc.arguments import MAX_PAGE_SIZE
from centermanager_server.settings import Settings
from test_rpc_reads import PASSWORD, READ_METHODS, _Env

D = Decimal
TODAY, YESTERDAY = date(2026, 12, 5), date(2026, 12, 4)
DECEMBER = {"period_start": date(2026, 12, 1), "period_end": date(2026, 12, 31)}
NOVEMBER = {"period_start": date(2026, 11, 1), "period_end": date(2026, 11, 30)}
UNIT_FEE = D("300000.25")
BULK = MAX_PAGE_SIZE + 10

# The books, added up by hand from _keep_the_books below.
NOVEMBER_CASH_IN, NOVEMBER_BANK_IN = D("250000.25"), D("900000.75")
NOVEMBER_CASH_OUT = D("100000.50")
DECEMBER_CASH_IN = D("1500000.50") + D("1000000") + D("300000")
# A refund is money out of the wallet it is paid from.
DECEMBER_BANK_IN = D("1200000") - D("100000.25") + D("11111.11") + D("123.45") + D("999.99")
DECEMBER_CASH_OUT, DECEMBER_BANK_OUT = D("20000.05"), D("40000.40")
TODAY_IN = D("1500000.50") + D("123.45")
# Three lessons are due today, the third held today.
DEBTS = {"SHORT": D("650000.50"), "ADJUSTED": D("550000.75"), "LEFT": D("300000.25")}
CREDITS = {"OVER": D("599999.75"), "MOVED": D("99999.25"), "REFUNDED": D("199999.00")}

ROLES = ("admin", "manager", "teacher", "reception", "finance")
FINANCE_READERS = {"admin", "manager", "finance"}


def _center_time(*wall_time: int) -> None:
    zone = ZoneInfo("Asia/Ho_Chi_Minh")
    instant = datetime(*wall_time, tzinfo=zone).astimezone(timezone.utc)
    set_clock(zoned_clock(zone, lambda: instant))


def _seed(factory) -> SimpleNamespace:
    """Users, classes, students and tuition contracts; no money yet."""
    with factory() as db:
        seed_roles_and_permissions(db)
    ids = SimpleNamespace(students={}, enrollments={})
    password_hash = hash_password(PASSWORD)
    with factory.begin() as db:
        db.query(User).filter(User.username == "admin").delete()
        for role_id, role in db.execute(select(Role.id, Role.name).order_by(Role.id)).all():
            db.add(User(
                username=role, password_hash=password_hash, full_name=f"User {role}",
                role_id=role_id, is_active=True, force_password_change=False, login_attempts=0,
            ))
        course = Class(name="PY1", course="Python", capacity=20, status="ACTIVE",
                       course_fee=900000, planned_sessions=3, duration_months=1,
                       sessions_per_week=1, start_date=date(2026, 11, 1))
        target = Class(name="SC1", course="Scratch", capacity=20, status="ACTIVE",
                       course_fee=800000, planned_sessions=8, duration_months=2,
                       sessions_per_week=1, start_date=date(2026, 12, 1))
        closed = Class(name="OLD", course="Robotics", status="ACTIVE",
                       deleted_at=datetime(2026, 1, 2))
        db.add_all([
            course, target, closed,
            FinancePeriod(duration_months=1, status="ACTIVE", effective_from=date(2026, 1, 1)),
        ])
        db.flush()
        ids.course, ids.target = course.id, target.id
        for number, day in enumerate((date(2026, 11, 10), date(2026, 11, 20), TODAY), start=1):
            db.add(Session(class_id=course.id, session_number=number, title=f"Lesson {number}",
                           scheduled_date=day, actual_date=day, status="Completed"))
        for code in ("SHORT", "FULL", "OVER", "MOVED", "REFUNDED", "ADJUSTED", "LEFT", "GONE"):
            student = Student(
                student_code=code, full_name=f"Student {code}", date_of_birth=date(2015, 5, 6),
                status="ARCHIVED" if code == "LEFT" else "ACTIVE",
                deleted_at=datetime(2026, 1, 2) if code == "GONE" else None,
            )
            db.add(student)
            db.flush()
            ids.students[code] = student.id
            if code == "GONE":
                continue
            db.add(Parent(student_id=student.id, name=f"Parent {code}", phone="0987654321"))
            left = code == "LEFT"
            enrollment = Enrollment(
                student_id=student.id, class_id=course.id, class_name="PY1",
                course_name="Python", status="WITHDRAWN" if left else "ACTIVE",
                start_date=date(2026, 11, 1), agreed_course_fee=UNIT_FEE * 3, unit_fee=UNIT_FEE,
                planned_sessions=3, enrolled_from_session=1, enrolled_until_session=3,
                withdrawn_from_session=2 if left else None,
            )
            db.add(enrollment)
            db.flush()
            ids.enrollments[code] = enrollment.id
    return ids


def _keep_the_books(env: _Env) -> None:
    """Two months of bookkeeping, done by the administrator in the real services."""
    ids = env.ids

    def do(name: str, *args, **kwargs):
        return env.direct("admin", name, *args, **kwargs)

    def tuition(code: str, amount: str, wallet: str, day: date) -> int:
        return do("IncomeService.create_income", D(amount), "Tuition", wallet, day,
                  student_id=ids.students[code], class_id=ids.course,
                  enrollment_id=ids.enrollments[code],
                  invoice_status="INVOICED").id

    def other(amount: str, wallet: str, day: date) -> int:
        return do("IncomeService.create_income", D(amount), "Other", wallet, day,
                  invoice_status="NOT_INVOICED").id

    def spend(category: str, amount: str, wallet: str, day: date) -> int:
        return do("ExpenseService.create_expense", category, f"{category} {day}", D(amount),
                  wallet, day).id

    ids.income = tuition("SHORT", "250000.25", "CASH", date(2026, 11, 12))
    tuition("FULL", "900000.75", "BANK", date(2026, 11, 15))
    ids.voided = other("777777", "BANK", date(2026, 11, 16))
    do("IncomeService.void_income", ids.voided, "Entered twice")
    ids.expense = spend("Office Rent", "100000.50", "CASH", date(2026, 11, 20))
    # Paid by a teacher; one is still to be repaid, the other is repaid in December.
    spend("Equipment", "60000.20", "PERSONAL", date(2026, 11, 21))
    advance = spend("Equipment", "40000.40", "PERSONAL", date(2026, 11, 22))
    do("FinancialSettlementService.confirm", target_date=date(2026, 11, 30),
       opening_cash=D("1000000"), opening_bank=D("2000000"),
       actual_closing_cash=D("1149999.75"), actual_closing_bank=D("2900000.75"))

    tuition("MOVED", "1000000", "CASH", date(2026, 12, 1))
    refunded = tuition("REFUNDED", "1200000", "BANK", date(2026, 12, 2))
    tuition("ADJUSTED", "300000", "CASH", date(2026, 12, 3))
    other("999.99", "BANK", YESTERDAY)
    tuition("OVER", "1500000.50", "CASH", TODAY)
    other("123.45", "BANK", TODAY)
    do("TuitionAdjustmentService.refund", ids.enrollments["REFUNDED"], D("100000.25"), "BANK",
       YESTERDAY, reason="Overpaid", idempotency_key="refund-1", origin_income_id=refunded)
    do("TuitionAdjustmentService.credit_adjustment", ids.enrollments["ADJUSTED"], D("50000"),
       YESTERDAY, reason="Missed lesson", idempotency_key="credit-1")
    do("EnrollmentTransferService.transfer", ids.enrollments["MOVED"], ids.target,
       transfer_all_credit=True, reason="New course", idempotency_key="transfer-1")
    do("ExpenseService.reimburse_expense", advance, "BANK", YESTERDAY)
    spend("Equipment", "5000", "PERSONAL", YESTERDAY)
    spend("Electricity", "20000.05", "CASH", TODAY)
    # Between the wallets: in no figure of income or expense.
    do("WalletTransferService.create_transfer", YESTERDAY, "CASH", "BANK", D("700000.50"),
       note="Slip 12")
    do("WalletTransferService.create_transfer", TODAY, "BANK", "CASH", D("50000.25"))
    wrong = do("WalletTransferService.create_transfer", TODAY, "CASH", "BANK", D("888888"))
    do("WalletTransferService.void_transfer", wrong.id, "Entered twice")
    with env.factory.begin() as db:
        # A legacy payment that names no contract: finding D01.
        db.add(Income(
            student_id=ids.students["FULL"], class_id=ids.target, amount=D("11111.11"),
            income_type="Tuition", payment_method="BANK", payment_date=date(2026, 12, 3),
            finance_period_start=DECEMBER["period_start"], status="ACTIVE",
        ))


def _add_bulk(env: _Env) -> None:
    """More rows today than one page may hold: income, expenses and debts."""
    with env.factory.begin() as db:
        crowd = Class(name="BIG", course="Camp", status="ACTIVE", planned_sessions=1)
        students = [
            Student(student_code=f"BULK-{n:03d}", full_name=f"Bulk {n:03d}", status="ACTIVE")
            for n in range(BULK)
        ]
        db.add_all([crowd, *students])
        db.flush()
        db.add(Session(class_id=crowd.id, session_number=1, title="Camp", status="Completed",
                       scheduled_date=TODAY, actual_date=TODAY))
        for number, student in enumerate(students):
            db.add_all([
                Enrollment(student_id=student.id, class_id=crowd.id, class_name="BIG",
                           status="ACTIVE", start_date=TODAY, agreed_course_fee=D("1000.50"),
                           unit_fee=D("1000.50"), planned_sessions=1,
                           enrolled_from_session=1, enrolled_until_session=1),
                Income(amount=D("1000.01"), income_type="Other", payment_method="BANK",
                       payment_date=TODAY, finance_period_start=DECEMBER["period_start"],
                       status="ACTIVE", note=f"bulk {number}"),
                Expense(category="Bulk", description=f"bulk {number}", amount=D("10.01"),
                        payment_method="CASH", payment_date=TODAY, status="Completed"),
            ])


class _Books:
    """The server and the desktop app after the same work."""

    def __init__(self, server: _Env, desktop: _Env) -> None:
        self.server, self.desktop = server, desktop
        self.ids = server.ids

    def both(self, name: str, *args, **kwargs):
        """The value the server's client receives, once equal to the desktop's."""
        response = self.server.rpc("admin", name, *args, **kwargs)
        assert response.status_code == 200, response.text
        local = self.desktop.direct("admin", name, *args, **kwargs)
        assert _comparable(response.json()["result"]) == _comparable(encode(local)), name
        return self.server.result("admin", name, *args, **kwargs)


def _comparable(value):
    """Equal amounts compare equal at any scale; row timestamps are left out."""
    if isinstance(value, dict):
        if set(value) == {"$d"}:
            return D(value["$d"]).normalize() + 0
        return {
            key: _comparable(item) for key, item in value.items()
            if key not in ("created_at", "updated_at", "detected_at")
        }
    return [_comparable(item) for item in value] if isinstance(value, list) else value


@pytest.fixture(scope="module")
def make_books(tmp_path_factory):
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for finance read tests.")
    admin_engine = create_engine(configured_url)
    closing = []
    installed, system_zone = get_clock(), os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()

    def make(*steps) -> _Books:
        schema = "cm_rpc_finance_" + uuid.uuid4().hex[:12]
        with admin_engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        url = make_url(configured_url).update_query_dict(
            {"options": f"-csearch_path={schema}"}
        ).render_as_string(hide_password=False)
        server_engine = create_engine(url)
        local_engine = create_engine(f"sqlite:///{tmp_path_factory.mktemp('books')}/center.db")
        client = TestClient(create_app(Settings(
            _env_file=None, database_url=url,
            jwt_secret="test-only-secret-with-at-least-32-characters",
            min_client_version="1.2.0",
        )))
        client.__enter__()
        closing.append((client, server_engine, local_engine, schema))
        _center_time(2026, 12, 5, 1, 30)
        envs = []
        for engine in (server_engine, local_engine):
            Base.metadata.create_all(engine)
            factory = create_session_factory(engine)
            env = _Env(client, factory, _seed(factory))
            for step in steps:
                step(env)
            envs.append(env)
        assert vars(envs[0].ids) == vars(envs[1].ids)
        return _Books(*envs)

    yield make
    for client, server_engine, local_engine, schema in closing:
        client.__exit__(None, None, None)
        server_engine.dispose()
        local_engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    admin_engine.dispose()
    set_clock(installed)
    if system_zone is None:
        del os.environ["TZ"]
    else:
        os.environ["TZ"] = system_zone
    time.tzset()


@pytest.fixture(scope="module")
def shared_books(make_books) -> _Books:
    return make_books(_keep_the_books)


class _FixedDatetime(datetime):
    """Diagnostics write the moment of the run into every line of their CSV."""

    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 4, 18, 30, tzinfo=tz)


@pytest.fixture
def books(shared_books, monkeypatch) -> _Books:
    _center_time(2026, 12, 5, 1, 30)
    monkeypatch.setattr(
        "centermanager.services.finance_diagnostics_service.datetime", _FixedDatetime
    )
    return shared_books


def _dashboard(books: _Books, period: dict, target: date) -> dict:
    return books.both("FinanceDashboardService.get_dashboard_data", target_date=target,
                      period_configured=True, **period)


# --- What each screen asks for ----------------------------------------------------

# name -> (ids -> calls as the Finance screens make them).
SCREEN_CALLS = {
    "FinancePeriodService.list_resolved_periods": lambda i: [((TODAY,), {})],
    "FinancePeriodService.is_period_closed": lambda i: [((TODAY,), {}), ((date(2026, 11, 1),), {})],
    "FinancePeriodService.list_period_configurations": lambda i: [((), {})],
    "FinancePeriodService.get_active_period": lambda i: [((TODAY,), {})],
    "FinanceDashboardService.get_dashboard_data": lambda i: [
        ((), {"target_date": TODAY, "period_configured": True, **DECEMBER}),
        ((), {"target_date": date(2026, 11, 1), "period_configured": True, **NOVEMBER}),
        ((), {"target_date": TODAY, "period_configured": False}),
    ],
    "IncomeService.list_incomes": lambda i: [
        ((), {"finance_period_start": DECEMBER["period_start"], "per_page": 50}),
        ((), {"status": "ALL", "per_page": 50, "sort_by": "amount", "ascending": True}),
        ((), {"search_text": "short"}),
    ],
    "IncomeService.sum_incomes": lambda i: [
        ((), {"finance_period_start": DECEMBER["period_start"]}),
        ((), {"status": "VOIDED"}),
        ((), {"payment_method": "CASH", "date_from": date(2026, 11, 1), "date_to": TODAY}),
    ],
    "IncomeService.get_income": lambda i: [((i.income,), {}), ((i.voided,), {})],
    "IncomeService.search_tuition_enrollment_choices": lambda i: [
        (("",), {"mode": mode, "limit": 20}) for mode in ("ACTIVE", "OLD_DEBT", "ALL")
    ],
    "IncomeService.list_tuition_enrollments": lambda i: [
        ((i.students["SHORT"], i.course), {}), ((i.students["MOVED"], i.target), {}),
    ],
    "IncomeService.list_student_choices": lambda i: [((), {}), ((), {"include_archived": True})],
    "IncomeService.list_class_choices": lambda i: [((), {})],
    "ExpenseService.list_expenses": lambda i: [
        ((), {"finance_period_start": DECEMBER["period_start"], "per_page": 50}),
        ((), {"status": "Pending"}),
    ],
    "ExpenseService.sum_expenses": lambda i: [((), {}), ((), {"realized_only": True})],
    "ExpenseService.get_expense": lambda i: [((i.expense,), {})],
    "WalletTransferService.list_transfers": lambda i: [
        ((), {}), ((), {"status": None, "sort_by": "amount", "ascending": True}),
    ],
    "WalletTransferService.sum_by_direction": lambda i: [
        ((DECEMBER["period_start"], TODAY), {})],
    "WalletTransferService.get_expected_balance": lambda i: [
        ((wallet, day), {}) for wallet in ("CASH", "BANK") for day in (TODAY, date(2026, 11, 1))
    ],
    "WalletTransferService.export_transfers_csv_text": lambda i: [((), {"status": None})],
    "OutstandingService.get_outstanding_page": lambda i: [
        ((), {"view": view, "on_date": TODAY, "as_of_date": TODAY, "limit": 50})
        for view in ("PERIOD_ACTIVITY", "OPEN_RECEIVABLES", "COURSE_BALANCES")
    ] + [
        # As the page asks for an older period, and for one state of the contract.
        ((), {"view": view, "on_date": date(2026, 11, 1), "period_start": date(2026, 11, 1),
              "enrollment_status": "WITHDRAWN", "sort_by": "enrollment_status"})
        for view in ("PERIOD_ACTIVITY", "OPEN_RECEIVABLES", "COURSE_BALANCES")
    ],
    "OutstandingService.list_outstanding_classes": lambda i: [
        ((), {"view": view, "on_date": TODAY})
        for view in ("PERIOD_ACTIVITY", "OPEN_RECEIVABLES", "COURSE_BALANCES")
    ],
    "OutstandingService.get_student_summary": lambda i: [((i.students["MOVED"],), {})],
    "TuitionDetailService.get_detail": lambda i: [
        ((enrollment,), {"as_of_date": TODAY}) for enrollment in i.enrollments.values()
    ],
    "TuitionPeriodMovementService.build": lambda i: [((), NOVEMBER), ((), DECEMBER)],
    "TuitionAdjustmentService.preview": lambda i: [((i.enrollments["OVER"],), {})],
    "FinancialSettlementService.get_preview": lambda i: [
        ((), {"target_date": TODAY}), ((), {"target_date": date(2026, 11, 1)}),
    ],
    "FinanceDiagnosticsService.get_findings": lambda i: [((), {"as_of_date": TODAY})],
    # The content of the four CSV files; the client writes them.
    "IncomeService.export_incomes_csv": lambda i: [
        ((), {"status": "ALL"}),
        ((), {"finance_period_start": DECEMBER["period_start"], "sort_by": "amount",
              "ascending": True}),
    ],
    "ExpenseService.export_expenses_csv_text": lambda i: [
        ((), {}), ((), {"status": "Pending", "sort_by": "amount"}),
    ],
    "OutstandingService.export_outstanding_csv": lambda i: [
        ((), {"view": view, "on_date": TODAY, "as_of_date": TODAY})
        for view in ("PERIOD_ACTIVITY", "OPEN_RECEIVABLES", "COURSE_BALANCES")
    ],
    "FinanceDiagnosticsService.export_findings_csv": lambda i: [((), {"as_of_date": TODAY})],
}
_FINANCE_SERVICES = {name.split(".")[0] for name in SCREEN_CALLS}


def test_every_finance_read_is_compared_with_the_desktop() -> None:
    declared = {name for name in READ_METHODS if name.split(".")[0] in _FINANCE_SERVICES}
    assert set(SCREEN_CALLS) == declared


@pytest.mark.parametrize("name", sorted(SCREEN_CALLS))
def test_the_server_gives_the_figures_of_the_desktop(books, name: str) -> None:
    for args, kwargs in SCREEN_CALLS[name](books.ids):
        books.both(name, *args, **kwargs)


_MONEY = re.compile(
    r"amount|paid|outstanding|prepaid|expected|accrued|balance$|opening|closing|difference|"
    r"^(income|expense|transfer_in|transfer_out)_(cash|bank)$|^transfer_(in|out)$|revenue|^expense_(today|month|\w*period)$|net_cash|"
    r"unit_fee|agreed_course_fee|discount|received$|adjustments|contribution"
)
# Counts and texts whose names resemble amounts.
_NOT_MONEY = {
    "paid_by", "discount_type", "discount_reason", "discount_rule",
    "total_unconfigured_tuition", "total_students_with_prepaid",
}


def _amounts(value, key: str = ""):
    """Every (key, encoded value) that holds money, at any depth."""
    if isinstance(value, float):
        yield key, value
    elif isinstance(value, dict) and not any(k.startswith("$") and k not in ("$dc", "$orm") for k in value):
        for name, item in value.items():
            yield from _amounts(item, name)
    elif isinstance(value, dict) and "$tuple" in value:
        yield from _amounts(value["$tuple"], key)
    elif isinstance(value, dict) and "$orm" in value:
        yield from _amounts(value["f"])
        yield from _amounts(value["r"])
    elif isinstance(value, list):
        for item in value:
            yield from _amounts(item, key)
    elif value is not None and _MONEY.search(key) and key not in _NOT_MONEY:
        yield key, value


@pytest.mark.parametrize("name", sorted(SCREEN_CALLS))
def test_every_amount_travels_as_a_decimal(books, name: str) -> None:
    for args, kwargs in SCREEN_CALLS[name](books.ids):
        payload = books.server.rpc("admin", name, *args, **kwargs).json()["result"]
        for key, value in _amounts(payload):
            assert isinstance(value, dict) and set(value) == {"$d"}, (key, value)


# --- The figures themselves ---------------------------------------------------------


def test_december_is_the_same_on_every_screen(books) -> None:
    income, spent = DECEMBER_CASH_IN + DECEMBER_BANK_IN, DECEMBER_CASH_OUT + DECEMBER_BANK_OUT
    data = _dashboard(books, DECEMBER, TODAY)
    assert data["cash_vs_bank"] == {
        "Cash": {"income": DECEMBER_CASH_IN, "expense": DECEMBER_CASH_OUT,
                 "net": DECEMBER_CASH_IN - DECEMBER_CASH_OUT},
        "Bank": {"income": DECEMBER_BANK_IN, "expense": DECEMBER_BANK_OUT,
                 "net": DECEMBER_BANK_IN - DECEMBER_BANK_OUT},
    }
    assert (data["revenue_period"], data["expense_period"]) == (income, spent)
    assert data["net_cash_flow"] == income - spent
    assert data["expense_pending_period"] == D("5000")
    assert data["expense_recorded_period"] == spent + D("5000")

    period = {"finance_period_start": DECEMBER["period_start"]}
    rows, total = books.both("IncomeService.list_incomes", per_page=500, **period)
    assert (len(rows), sum(row.amount for row in rows)) == (total, income)
    assert books.both("IncomeService.sum_incomes", **period) == income
    assert books.both("ExpenseService.sum_expenses", realized_only=True, **period) == spent

    preview = books.both("FinancialSettlementService.get_preview", target_date=TODAY)
    assert (preview["income_cash"], preview["income_bank"]) == (DECEMBER_CASH_IN, DECEMBER_BANK_IN)
    assert (preview["expense_cash"], preview["expense_bank"]) == (
        DECEMBER_CASH_OUT, DECEMBER_BANK_OUT)
    assert (preview["transfer_out_cash"], preview["transfer_in_bank"]) == (
        D("700000.50"), D("700000.50"))
    assert (preview["transfer_in_cash"], preview["transfer_out_bank"]) == (
        D("50000.25"), D("50000.25"))
    # November closed with 1149999.75 and 2900000.75 counted.
    assert preview["expected_closing_cash"] == (
        D("1149999.75") + DECEMBER_CASH_IN - DECEMBER_CASH_OUT - D("700000.50") + D("50000.25"))
    assert preview["expected_closing_cash"] + preview["expected_closing_bank"] == (
        D("1149999.75") + D("2900000.75") + income - spent)
    assert data["wallet_position"] == {
        name: {"transfer_in": preview[f"transfer_in_{name.lower()}"],
               "transfer_out": preview[f"transfer_out_{name.lower()}"],
               "expected": preview[f"expected_closing_{name.lower()}"]}
        for name in ("Cash", "Bank")
    }
    assert preview["status"] == "DRAFT"
    assert not books.both("FinancePeriodService.is_period_closed", TODAY)


def test_the_closed_month_keeps_its_confirmed_balances(books) -> None:
    data = _dashboard(books, NOVEMBER, date(2026, 11, 1))
    # The voided receipt and the unpaid advance count nowhere.
    assert data["revenue_period"] == NOVEMBER_CASH_IN + NOVEMBER_BANK_IN
    assert data["expense_period"] == NOVEMBER_CASH_OUT
    assert data["expense_pending_period"] == D("60000.20")
    preview = books.both("FinancialSettlementService.get_preview", target_date=date(2026, 11, 1))
    assert preview["status"] == "CONFIRMED"
    assert preview["expected_closing_cash"] == D("1149999.75")
    assert preview["expected_closing_bank"] == D("2900000.75")
    assert preview["difference_cash"] == preview["difference_bank"] == 0
    assert books.both("FinancePeriodService.is_period_closed", date(2026, 11, 1)) is True


def test_debt_is_the_same_on_every_screen(books) -> None:
    owed, prepaid = sum(DEBTS.values()), sum(CREDITS.values())
    rows, total, stats = books.both(
        "OutstandingService.get_outstanding_page", view="COURSE_BALANCES", limit=None)
    balances = {}
    for row in rows:
        balances[row.student_code] = balances.get(row.student_code, D(0)) + row.outstanding
    assert balances == {
        "FULL": 0, **DEBTS, **{code: -amount for code, amount in CREDITS.items()}
    }
    assert total == len(rows) == 8  # the transferred student has two contracts
    assert (stats["total_outstanding"], stats["total_prepaid"]) == (owed, prepaid)
    assert stats["total_students_with_debt"] == len(DEBTS)

    data = _dashboard(books, DECEMBER, TODAY)
    assert (data["total_outstanding"], data["students_with_debt"]) == (owed, len(DEBTS))
    movement = books.both("TuitionPeriodMovementService.build", **DECEMBER).totals
    assert (movement["receivable"], movement["prepaid"]) == (owed, prepaid)
    details = [
        books.both("TuitionDetailService.get_detail", row.enrollment_id) for row in rows
    ]
    assert sum(item.debt_amount for item in details) == owed
    assert sum(item.prepaid_amount for item in details) == prepaid
    old = books.both("IncomeService.search_tuition_enrollment_choices", mode="OLD_DEBT")
    assert [(item.student_code, item.debt_amount) for item in old] == [("LEFT", DEBTS["LEFT"])]


def test_an_older_period_shows_the_same_debt_on_the_server(books) -> None:
    """BUG-043: Outstanding, Dashboard and Home agree, whatever period is chosen."""
    owed = sum(DEBTS.values())
    for period, target in ((DECEMBER, TODAY), (NOVEMBER, NOVEMBER["period_start"])):
        for view in ("COURSE_BALANCES", "OPEN_RECEIVABLES"):
            _, _, stats = books.both(
                "OutstandingService.get_outstanding_page", view=view, on_date=target,
                period_start=period["period_start"])
            assert (stats["total_outstanding"], stats["as_of_date"]) == (owed, TODAY)
        assert _dashboard(books, period, target)["total_outstanding"] == owed
    cards = books.both("HomeDashboardService.get_workspace_summaries")
    (finance,) = [card for card in cards if card.workspace_id == "finance"]
    assert f"Outstanding: {owed:,.0f} VND" in finance.summary_text


def test_the_legacy_payment_is_reported_not_corrected(books) -> None:
    page = books.both("FinanceDiagnosticsService.get_findings", as_of_date=TODAY)
    assert page.state == "OK"
    assert [(item.rule_id, item.observed_amount) for item in page.findings] == [
        ("D01", D("11111.11"))
    ]


def test_the_csv_files_are_the_desktop_files_byte_for_byte(books, tmp_path) -> None:
    """The four exports, written to disk the way the desktop writes them."""
    local_expenses = tmp_path / "expenses.csv"
    count = books.desktop.direct(
        "admin", "ExpenseService.export_expenses_csv", str(local_expenses), sort_by="amount")
    csv_text, server_count = books.server.result(
        "finance", "ExpenseService.export_expenses_csv_text", sort_by="amount")
    ExpenseService.write_csv_file(str(tmp_path / "from_server.csv"), csv_text)
    assert (tmp_path / "from_server.csv").read_bytes() == local_expenses.read_bytes()
    assert count == server_count == 5
    assert local_expenses.read_bytes().startswith(b"\xef\xbb\xbfTransaction ID,Date,")

    for name, kwargs, lines in (
        ("IncomeService.export_incomes_csv", {"status": "ALL"}, 1 + 11),
        ("OutstandingService.export_outstanding_csv", {"view": "COURSE_BALANCES"}, 1 + 8),
        ("FinanceDiagnosticsService.export_findings_csv", {"as_of_date": TODAY}, 1 + 1),
    ):
        contents = [
            env.result("admin", name, **kwargs) if env is books.server
            else env.direct("admin", name, **kwargs)
            for env in (books.server, books.desktop)
        ]
        server, local = (getattr(item, "csv_text", item).encode("utf-8-sig") for item in contents)
        assert server == local, name
        assert len(local.splitlines()) == lines, name


@pytest.mark.parametrize("ascending", [True, False])
@pytest.mark.parametrize("name, column", [
    ("IncomeService.export_incomes_csv", "payment_period"),
    ("IncomeService.export_incomes_csv", "received_by"),
    ("ExpenseService.export_expenses_csv_text", "paid_by"),
    ("ExpenseService.export_expenses_csv_text", "description"),
])
def test_text_columns_sort_as_on_the_desktop(books, name, column, ascending) -> None:
    """Empty, accented and lower-case values, which PostgreSQL would order its own way."""
    values = [None, "", "an", "Bình", "Ánh", "đức", "Đức", "zoe"]
    model = Income if name.startswith("Income") else Expense
    added = []
    try:
        for env in (books.server, books.desktop):
            with env.factory.begin() as db:
                rows = [
                    Income(id=9000 + n, amount=D("1"), income_type="Book", payment_method="CASH",
                           payment_date=date(2026, 1, 5), status="ACTIVE", **{column: value})
                    if model is Income else
                    Expense(id=9000 + n, category="Water", amount=D("1"), payment_method="CASH",
                            payment_date=date(2026, 1, 5), status="Completed",
                            **{"description": "d", column: value or ""})
                    for n, value in enumerate(values)
                ]
                db.add_all(rows)
            added.append(env)
        content = books.both(name, sort_by=column, ascending=ascending)
        assert "Đức" in str(content)
    finally:
        for env in added:
            with env.factory.begin() as db:
                db.query(model).filter(model.id >= 9000).delete()


# --- 01:30 at the center, the evening before in UTC ------------------------------------


def test_today_is_the_date_at_the_center(books) -> None:
    assert datetime.now().astimezone().utcoffset() == timedelta(0)
    data = books.both("FinanceDashboardService.get_dashboard_data")
    assert data["selected_target_date"] == TODAY
    assert data["revenue_today"] == TODAY_IN
    assert data["expense_today"] == DECEMBER_CASH_OUT
    # The lesson held on the 5th is due although UTC is still on the 4th.
    _, _, stats = books.both("OutstandingService.get_outstanding_page", view="OPEN_RECEIVABLES")
    assert stats["total_outstanding"] == sum(DEBTS.values())
    detail = books.both("TuitionDetailService.get_detail", books.ids.enrollments["SHORT"])
    assert (detail.as_of_date, detail.balance) == (TODAY, DEBTS["SHORT"])
    choice, = books.both("IncomeService.search_tuition_enrollment_choices", "SHORT")
    assert choice.outstanding == DEBTS["SHORT"]


def test_the_current_period_starts_at_midnight_at_the_center(books) -> None:
    """A period that begins on the 5th is already the current one."""
    environments = (books.server, books.desktop)
    try:
        for env in environments:
            with env.factory.begin() as db:
                db.scalars(select(FinancePeriod)).one().effective_to = YESTERDAY
                db.add(FinancePeriod(duration_months=1, status="ACTIVE", effective_from=TODAY))
        assert books.both("FinancePeriodService.get_active_period").effective_from == TODAY
        latest = books.both("FinancePeriodService.list_resolved_periods")[0]
        assert (latest.period_start, latest.period_end) == (TODAY, date(2027, 1, 4))
        assert books.both("FinancialSettlementService.get_preview")["period_start"] == TODAY
        assert books.both("FinanceDashboardService.get_dashboard_data")["period_start"] == TODAY
        assert books.both("FinancePeriodService.is_period_closed") is False
    finally:
        for env in environments:
            with env.factory.begin() as db:
                first, second = db.scalars(select(FinancePeriod).order_by(FinancePeriod.id))
                first.effective_to = None
                db.delete(second)


def test_the_day_changes_at_midnight_at_the_center(books) -> None:
    name = "FinanceDashboardService.get_dashboard_data"
    _center_time(2026, 12, 4, 23, 59)
    before = books.both(name)
    _center_time(2026, 12, 5, 0, 0)
    after = books.both(name)
    refund = D("100000.25")
    assert (before["selected_target_date"], before["revenue_today"]) == (
        YESTERDAY, D("999.99") - refund)
    assert (after["selected_target_date"], after["revenue_today"]) == (TODAY, TODAY_IN)


# --- Roles ----------------------------------------------------------------------------


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("name", sorted(SCREEN_CALLS))
def test_each_role_reads_exactly_what_it_may(books, name: str, role: str) -> None:
    allowed = FINANCE_READERS
    if name == "FinancePeriodService.list_period_configurations":
        allowed = {"admin", "manager"}
    args, kwargs = SCREEN_CALLS[name](books.ids)[0]
    response = books.server.rpc(role, name, *args, **kwargs)
    if role in allowed:
        assert response.status_code == 200, response.text
    else:
        assert response.status_code == 403
        assert isinstance(decode_exception(response.json()["error"]), PermissionDeniedError)


def test_the_income_form_lists_names_without_personal_data(books) -> None:
    """The finance role may not open student or class records."""
    for name in ("StudentService.list_students", "ClassService.list_classes"):
        assert books.server.rpc("finance", name).status_code == 403

    offered = books.server.rpc("finance", "IncomeService.list_student_choices")
    everyone = books.server.rpc(
        "finance", "IncomeService.list_student_choices", include_archived=True)
    classes = books.server.rpc("finance", "IncomeService.list_class_choices")
    for response, fields in (
        (offered, {"id", "student_code", "full_name", "status"}),
        (everyone, {"id", "student_code", "full_name", "status"}),
        (classes, {"id", "name", "course", "status"}),
    ):
        assert response.status_code == 200, response.text
        assert all(set(item["f"]) == fields for item in response.json()["result"])
        assert "0987654321" not in response.text
        assert "Parent" not in response.text
        assert "2015-05-06" not in response.text

    # The same rows, in the same order, as the lists the desktop form uses.
    for name, source, kwargs in (
        ("list_student_choices", "StudentService.list_active_non_archived_students", {}),
        ("list_student_choices", "StudentService.list_students", {"include_archived": True}),
        ("list_class_choices", "ClassService.list_classes", {}),
    ):
        choices = books.server.result("finance", f"IncomeService.{name}", **kwargs)
        rows = books.server.direct("admin", source)
        assert [vars(choice) for choice in choices] == [
            {field: getattr(row, field) for field in vars(choices[0])} for row in rows
        ]


# --- More rows than one page may hold --------------------------------------------------


def test_totals_cover_every_row_beyond_the_page_limit(make_books) -> None:
    books = make_books(_keep_the_books, _add_bulk)
    income = DECEMBER_CASH_IN + DECEMBER_BANK_IN + BULK * D("1000.01")
    spent = DECEMBER_CASH_OUT + DECEMBER_BANK_OUT + BULK * D("10.01")
    owed = sum(DEBTS.values()) + BULK * D("1000.50")
    period = {"finance_period_start": DECEMBER["period_start"]}

    data = _dashboard(books, DECEMBER, TODAY)
    assert (data["revenue_period"], data["expense_period"]) == (income, spent)
    assert (data["total_outstanding"], data["students_with_debt"]) == (owed, len(DEBTS) + BULK)
    assert data["revenue_today"] == TODAY_IN + BULK * D("1000.01")
    preview = books.both("FinancialSettlementService.get_preview", target_date=TODAY)
    assert preview["income_cash"] + preview["income_bank"] == income
    assert preview["expense_cash"] + preview["expense_bank"] == spent
    movement = books.both("TuitionPeriodMovementService.build", **DECEMBER)
    assert movement.totals["receivable"] == owed

    for name, total_name, expected, extra in (
        ("IncomeService.list_incomes", "IncomeService.sum_incomes", income, {}),
        ("ExpenseService.list_expenses", "ExpenseService.sum_expenses", spent,
         {"realized_only": True}),
    ):
        assert books.both(total_name, **period, **extra) == expected
        first, count = books.both(name, per_page=MAX_PAGE_SIZE, **period, **extra)
        rest, _ = books.both(name, per_page=MAX_PAGE_SIZE, page=2, **period, **extra)
        assert len(first) == MAX_PAGE_SIZE and len(first) + len(rest) == count
        assert sum(row.amount for row in [*first, *rest]) == expected
        # Too large a page is refused, never cut short.
        refused = books.server.rpc("admin", name, per_page=MAX_PAGE_SIZE + 1, **period, **extra)
        assert refused.status_code == 422

    page, count, stats = books.both(
        "OutstandingService.get_outstanding_page", view="OPEN_RECEIVABLES", limit=100)
    assert (len(page), count) == (100, len(DEBTS) + BULK)
    assert stats["total_outstanding"] == owed
    assert len(books.both("IncomeService.list_student_choices")) > MAX_PAGE_SIZE
