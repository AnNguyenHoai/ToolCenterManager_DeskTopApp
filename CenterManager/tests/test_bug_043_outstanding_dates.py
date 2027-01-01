"""BUG-043 (Issue #145): a debt does not depend on the finance period on the screen."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import Clock, reset_clock, set_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.database.engine import create_engine_for_path
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.income import Income
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.services.expense_service import ExpenseService
from centermanager.services.finance_dashboard_service import FinanceDashboardService
from centermanager.services.finance_period_service import FinancePeriodService
from centermanager.services.home_dashboard_service import HomeDashboardService
from centermanager.services.income_service import IncomeService
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.tuition_detail_service import TuitionDetailService
from centermanager.services.wallet_service import WalletService

ADMIN = SimpleNamespace(
    id=None, username="admin", full_name="Admin", is_admin=True, is_active=True,
    role=SimpleNamespace(name="admin"), has_permission=lambda _name: True,
    permissions={"finance.view", "finance.period.view", "finance.settlement.view"},
)
OCT, NOV, DEC, JAN = date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1)
LAST_OF_DEC = date(2026, 12, 31)
FEE = Decimal("100000")
ALL = OutstandingService.VIEW_COURSE_BALANCES
OPEN = OutstandingService.VIEW_OPEN_RECEIVABLES
PERIOD = OutstandingService.VIEW_PERIOD_ACTIVITY


class Center:
    """Two contracts of made-up students, seen on the first day of a new period."""

    def __init__(self, factory) -> None:
        self.factory = factory
        self.outstanding = OutstandingService(factory)
        self.home = HomeDashboardService(factory)
        self.details = TuitionDetailService(factory)
        self.dashboard = FinanceDashboardService(
            IncomeService(factory, None, None, None, None), ExpenseService(factory, None, None),
            self.outstanding, FinancePeriodService(factory), wallet_service=WalletService(factory),
        )

    @staticmethod
    def on(day: date) -> None:
        set_clock(Clock(now_fn=lambda: datetime(day.year, day.month, day.day, 9),
                        today_fn=lambda: day))

    def contract(self, code: str, lessons: list[date], **values) -> int:
        """A student in a class of their own; every lesson is taught and costs FEE."""
        archived = values.pop("archived", False)
        with self.factory.begin() as db:
            student = Student(student_code=code, full_name=f"Student {code}",
                              status="ARCHIVED" if archived else "ACTIVE")
            class_ = Class(name=f"Class {code}", course="Python", planned_sessions=len(lessons),
                           status="ACTIVE", deleted_at=datetime(2026, 12, 31) if archived else None)
            db.add_all([student, class_])
            db.flush()
            self.teach(db, class_.id, lessons)
            row = Enrollment(**{
                "student_id": student.id, "class_id": class_.id, "class_name": class_.name,
                "status": "ACTIVE", "start_date": NOV, "planned_sessions": len(lessons),
                "agreed_course_fee": FEE * len(lessons), "unit_fee": FEE,
                "enrolled_from_session": 1, "enrolled_until_session": len(lessons), **values,
            })
            db.add(row)
            db.flush()
            return row.id

    @staticmethod
    def teach(db, class_id: int, days: list[date]) -> None:
        for number, day in enumerate(days, start=1):
            db.add(Session(class_id=class_id, session_number=number, title=f"Lesson {number}",
                           scheduled_date=day, actual_date=day, status="Completed"))

    def pay(self, enrollment_id: int, amount, day: date) -> None:
        with self.factory.begin() as db:
            row = db.get(Enrollment, enrollment_id)
            db.add(Income(
                student_id=row.student_id, class_id=row.class_id, enrollment_id=row.id,
                amount=Decimal(amount), income_type="Tuition", payment_method="CASH",
                payment_date=day, finance_period_start=day.replace(day=1), status="ACTIVE",
            ))

    def home_text(self) -> str:
        cards = {card.workspace_id: card.summary_text for card in
                 self.home.get_workspace_summaries()}
        return cards["finance"]

    def debts(self, chosen: date | None) -> dict:
        """The debt of each place, with the calls its screen makes for a chosen period."""
        day = chosen or JAN
        target = JAN if day == JAN else day  # FinanceWorkspaceShell._target_date_for_period
        end = (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        period = {"period_start": chosen, "period_end": end if chosen else None}
        result = {
            view: self.outstanding.get_outstanding_page(
                view=view, on_date=target, period_start=chosen, limit=20,
                hide_settled_inactive=True,
            )[2]["total_outstanding"]
            for view in (ALL, OPEN)
        }
        result["dashboard"] = self.dashboard.get_dashboard_data(
            target_date=target, period_configured=chosen is not None, **period
        )["total_outstanding"]
        return result


def _days(first: date, count: int) -> list[date]:
    return [first + timedelta(days=n % 28) for n in range(count)]


@pytest.fixture
def center(test_db_path):
    engine = create_engine_for_path(test_db_path)
    factory = sessionmaker(bind=engine)
    with factory.begin() as db:
        db.add(FinancePeriod(duration_months=1, status="ACTIVE", effective_from=date(2026, 1, 1)))
    with CurrentUserContext(ADMIN):
        center = Center(factory)
        center.on(JAN)
        yield center
    reset_clock()
    engine.dispose()


@pytest.fixture
def issue(center):
    """The figures of the Issue: 1,200,000 of an ended contract and 5,000,000 of an open one."""
    after_first = DEC + timedelta(days=1)
    center.ended = center.contract(
        "ENDED", _days(NOV, 12) + _days(after_first, 12), status="COMPLETED", end_date=LAST_OF_DEC)
    center.pay(center.ended, 12 * FEE, date(2026, 11, 30))
    center.running = center.contract("RUNNING", _days(NOV, 13) + _days(after_first, 37))
    return center


@pytest.mark.parametrize("chosen", [JAN, DEC, NOV, None], ids=["current", "last", "before", "none"])
def test_the_debt_is_the_same_everywhere_for_every_period(issue, chosen) -> None:
    if chosen is None:
        with issue.factory.begin() as db:
            db.query(FinancePeriod).delete()
    total = 62 * FEE
    assert issue.debts(chosen) == {ALL: total, OPEN: total, "dashboard": total}
    assert "Outstanding: 6,200,000 VND" in issue.home_text()


@pytest.mark.parametrize("view", [ALL, OPEN])
def test_changing_the_period_changes_nothing_in_the_views_without_one(issue, view) -> None:
    def shown(period: date):
        call = {"view": view, "on_date": period, "period_start": period}
        return (
            issue.outstanding.get_outstanding_page(**call, limit=None),
            issue.outstanding.list_outstanding_classes(**call),
            issue.outstanding.export_outstanding_csv(**call),
        )

    (rows, total, stats), classes, _ = current = shown(JAN)
    assert (total, len(rows), stats["as_of_date"]) == (2, 2, JAN)
    assert [name for _id, name in classes] == ["Class ENDED", "Class RUNNING"]
    assert shown(DEC) == shown(NOV) == current


def test_the_view_of_a_period_stops_at_its_last_day(center) -> None:
    lessons = [date(2026, 11, 10), date(2026, 12, 10), LAST_OF_DEC, JAN]
    enrollment = center.contract("SPAN", lessons)
    center.pay(enrollment, 50_000, LAST_OF_DEC)
    center.pay(enrollment, 70_000, JAN)

    def figures(period: date):
        (row,), _, stats = center.outstanding.get_outstanding_page(
            view=PERIOD, period_start=period, on_date=period)
        detail = center.details.get_detail(enrollment, as_of_date=stats["as_of_date"])
        assert (detail.net_accrued, detail.paid, detail.balance) == (
            row.expected_tuition, row.paid, row.outstanding)
        return stats["as_of_date"], row.expected_tuition, row.paid

    assert figures(NOV) == (date(2026, 11, 30), FEE, 0)
    assert figures(DEC) == (LAST_OF_DEC, 3 * FEE, 50_000)
    # The running period has not ended: up to today, also later in the month.
    assert figures(JAN) == (JAN, 4 * FEE, 120_000)
    center.on(date(2027, 1, 20))
    assert figures(JAN)[0] == date(2027, 1, 20)
    assert figures(DEC) == (LAST_OF_DEC, 3 * FEE, 50_000)


@pytest.fixture
def mixed(center):
    """One contract of each kind, all ended before the current period, and a credit."""
    lessons = _days(DEC, 3)
    center.ids = {
        "STUDYING": center.contract("STUDYING", lessons),
        "DONE": center.contract("DONE", lessons, status="COMPLETED", end_date=LAST_OF_DEC),
        "LEFT": center.contract("LEFT", lessons, status="WITHDRAWN", end_date=LAST_OF_DEC,
                                withdrawn_from_session=3),
        "ARCHIVED": center.contract("ARCHIVED", lessons, status="COMPLETED",
                                    end_date=LAST_OF_DEC, archived=True),
        "SETTLED": center.contract("SETTLED", lessons, status="COMPLETED", end_date=LAST_OF_DEC),
        "CREDIT": center.contract("CREDIT", lessons),
    }
    center.pay(center.ids["SETTLED"], 3 * FEE, DEC)
    center.pay(center.ids["CREDIT"], 5 * FEE, DEC)
    return center


@pytest.mark.parametrize("period", [JAN, DEC])
def test_every_ended_contract_in_debt_is_listed_with_its_state(mixed, period) -> None:
    rows, _, stats = mixed.outstanding.get_outstanding_page(
        view=OPEN, on_date=period, period_start=period, sort_by="student_code", ascending=True)
    assert [(row.student_code, row.enrollment_status, row.outstanding) for row in rows] == [
        ("ARCHIVED", "COMPLETED", 3 * FEE), ("DONE", "COMPLETED", 3 * FEE),
        ("LEFT", "WITHDRAWN", 2 * FEE), ("STUDYING", "ACTIVE", 3 * FEE),
    ]
    assert stats["total_outstanding"] == 11 * FEE
    # The credit of one student never lowers the debt of the others (TUI-006).
    stats = mixed.outstanding.get_outstanding_page(view=ALL, on_date=period)[2]
    assert (stats["total_outstanding"], stats["total_prepaid"]) == (11 * FEE, 2 * FEE)
    assert "Outstanding: 1,100,000 VND" in mixed.home_text()


def test_the_list_filters_and_sorts_by_the_state_of_the_contract(mixed) -> None:
    def codes(**call) -> list[str]:
        rows, total, _ = mixed.outstanding.get_outstanding_page(
            view=ALL, hide_settled_inactive=True, **call)
        assert total == len(rows)
        return sorted(row.student_code for row in rows)

    assert codes() == ["ARCHIVED", "CREDIT", "DONE", "LEFT", "STUDYING"]
    assert codes(enrollment_status="ACTIVE") == ["CREDIT", "STUDYING"]
    assert codes(enrollment_status="WITHDRAWN") == ["LEFT"]
    # Asked for by name, a settled contract is shown, as with the other filter.
    assert codes(enrollment_status="COMPLETED") == ["ARCHIVED", "DONE", "SETTLED"]
    assert codes(enrollment_status="COMPLETED", status_filter="OWED") == ["ARCHIVED", "DONE"]
    rows, _, _ = mixed.outstanding.get_outstanding_page(
        view=ALL, sort_by="enrollment_status", ascending=True)
    states = [row.enrollment_status for row in rows]
    assert states == sorted(states) and len(set(states)) == 3


def test_the_csv_ends_with_the_state_and_keeps_its_other_columns(mixed) -> None:
    content = mixed.outstanding.export_outstanding_csv(view=ALL, enrollment_status="WITHDRAWN")
    header, line = csv.reader(io.StringIO(content))
    assert header == [
        "Student Code", "Student", "Class", "Course", "Expected Tuition", "Paid", "Outstanding",
        "Prepaid Credit", "Balance State", "Status", "Finance Period Start", "Finance Period End",
        "Enrollment Status",
    ]
    assert (line[0], line[8], line[-1]) == ("LEFT", "OWED", "WITHDRAWN")


def test_the_home_page_counts_again_on_a_new_day(center) -> None:
    enrollment = center.contract("SPAN", [LAST_OF_DEC, date(2027, 1, 2)])
    assert enrollment and "Outstanding: 100,000 VND" in center.home_text()
    center.on(date(2027, 1, 2))
    assert "Outstanding: 200,000 VND" in center.home_text()
