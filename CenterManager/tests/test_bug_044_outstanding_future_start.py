"""BUG-044 (Issue #147): a taught lesson is owed, also when the contract starts after today."""
from __future__ import annotations

from datetime import date

import pytest

from centermanager.core.clock import reset_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.models.class_ import Class
from centermanager.services.outstanding_service import OutstandingService
from tests.test_bug_027_028_029_enrollment_scope import (  # noqa: F401
    ADMIN as MANAGER, FEE, _billed, _enroll, _get, _pay, _plan, _roster, _teach, center,
)
from tests.test_bug_043_outstanding_dates import ADMIN, ALL, JAN, LAST_OF_DEC, OPEN, Center

LATER = date(2027, 1, 10)


@pytest.fixture
def new_year():
    Center.on(JAN)
    yield
    reset_clock()


@pytest.fixture
def ended(new_year, center):  # noqa: F811
    """A paid contract of sessions 1 to 24, all taught; 25 and 26 are planned for later."""
    with center.factory.begin() as db:
        row = db.get(Class, center.ids.one)
        row.planned_sessions, row.course_fee = 96, 96 * FEE
    _plan(center, 24, days_ago=30)
    center.old = _enroll(center, enrolled_until_session=24)
    _teach(center, *range(1, 25), days_ago=30)
    _pay(center, center.old, 24 * FEE)
    _plan(center, 2, days_ago=-9)
    return center


def _renew(center) -> int:  # noqa: F811
    with CurrentUserContext(MANAGER):
        renewed = center.classes.renew_student(center.ids.one, center.old).id
    # The day a contract starts is not what this changes.
    assert _get(center, renewed).start_date == LATER
    return renewed


def _teach_on(center, number: int, day: date) -> None:  # noqa: F811
    center.sessions.update_session(
        center.lessons[center.ids.one, number],
        scheduled_date=day, actual_date=day, status="Completed",
    )


def _shown(center) -> tuple:  # noqa: F811
    """The open debts of the list, and the totals of the Finance Dashboard and of Home."""
    screens = Center(center.factory)
    with CurrentUserContext(ADMIN):
        rows, total, stats = screens.outstanding.get_outstanding_page(view=OPEN, limit=None)
        classes = screens.outstanding.list_outstanding_classes(view=OPEN)
        debts = screens.debts(JAN)
        home = screens.home_text()
    assert total == len(rows) and len(classes) == len({row.class_id for row in rows})
    assert debts[OPEN] == debts[ALL] == stats["total_outstanding"]
    return {row.enrollment_id: row.debt_amount for row in rows}, debts["dashboard"], home


def _assert_owes_one_lesson(center, enrollment_id: int) -> None:  # noqa: F811
    rows, dashboard, home = _shown(center)
    assert rows == {enrollment_id: FEE}
    assert dashboard == FEE
    assert home.endswith("Outstanding: 100,000 VND")


def test_a_lesson_taught_before_the_first_one_of_the_renewal_is_owed(ended) -> None:
    """The case of the Issue: 25 is planned for 10/01, 26 was taught on 31/12."""
    _teach_on(ended, 26, LAST_OF_DEC)
    renewed = _renew(ended)
    assert _billed(ended, renewed) == (26,) and ended.ids.student in _roster(ended, 26)
    _assert_owes_one_lesson(ended, renewed)


def test_a_first_lesson_moved_forward_after_the_renewal_is_owed(ended) -> None:
    renewed = _renew(ended)
    _teach_on(ended, 25, LAST_OF_DEC)
    _assert_owes_one_lesson(ended, renewed)


@pytest.mark.parametrize("paid", [0, 5 * FEE])
def test_a_contract_that_starts_later_without_a_taught_lesson_is_not_listed(ended, paid) -> None:
    renewed = _renew(ended)
    if paid:
        _pay(ended, renewed, paid)
    rows, dashboard, home = _shown(ended)
    assert rows == {} and dashboard == 0 and home.endswith("Outstanding: 0 VND")
    # The contract is still found where every balance is shown.
    balances = OutstandingService(ended.factory).get_outstanding_page(view=ALL, limit=None)[0]
    assert {row.enrollment_id: row.outstanding for row in balances} == {
        ended.old: 0, renewed: -paid}
