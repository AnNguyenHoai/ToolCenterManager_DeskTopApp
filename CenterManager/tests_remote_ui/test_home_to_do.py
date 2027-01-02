"""What waits for somebody on Home: per role, the same as on the pages, and a way there and back."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from centermanager.core.clock import get_clock
from centermanager.dto.outstanding_dto import BALANCE_STATE_OWED
from centermanager.services.outstanding_service import OutstandingService
from centermanager.ui.find_widgets import widgets_in
from centermanager.ui.words import money_text

ROLES = {
    "admin": {"sessions", "contracts", "debts"},
    "manager": {"sessions", "contracts", "debts"},
    "teacher": {"sessions", "contracts"},
    "reception": {"contracts"},
    "finance": {"debts"},
}


def _home(opened):
    opened.window._go_home()
    opened.window.home_page.refresh()
    QApplication.processEvents()
    return opened.window.home_page


def _waiting(window) -> list:
    """Sessions up to today that are still planned, as the schedule pages read them."""
    classes = [item.id for item in window._class_service.list_classes() if item.is_active]
    today = get_clock().today()
    return [
        lesson for lessons in window._session_service.get_sessions_for_classes(classes).values()
        for lesson in lessons if lesson.status == "Scheduled" and lesson.scheduled_date <= today
    ]


@pytest.mark.parametrize("role", ROLES)
def test_a_role_sees_only_what_it_can_deal_with(desktop, role) -> None:
    opened = desktop(role)
    to_do = _home(opened).to_do
    shown = {
        name for name in ("sessions", "contracts", "debts")
        if getattr(to_do, f"{name}_card") is not None
    }
    assert shown == ROLES[role]
    assert to_do.isVisible() and all(card.isVisible() for card in to_do.cards)
    assert opened.messages == []


@pytest.mark.parametrize("role", ("teacher", "reception"))
def test_no_amount_for_those_without_finance(desktop, role) -> None:
    home = _home(desktop(role))
    texts = [label.text() for label in widgets_in(home, QLabel)]
    assert texts and not [text for text in texts if "đ" in text.split() or "VND" in text]


def test_the_rows_and_numbers_are_those_of_the_pages(desktop) -> None:
    opened = desktop("admin")
    window, to_do = opened.window, _home(opened).to_do

    waiting = _waiting(window)
    assert waiting, "the seeded center has a session without attendance"
    assert to_do.sessions_card.count_badge.text() == f"{len(waiting)} buổi"
    assert len(to_do.sessions_card.rows) == min(5, len(waiting))

    classes = [item.id for item in window._class_service.list_classes() if item.is_active]
    alerts = window._class_service.get_contract_alerts(classes)
    students = sum(item["ended"] + item["ending"] for item in alerts.values())
    assert students and to_do.contracts_card.count_badge.text() == f"{students} em"
    assert len(to_do.contracts_card.rows) == min(5, len(alerts))

    rows, _total, stats = window._outstanding_service.get_outstanding_page(
        view=OutstandingService.VIEW_COURSE_BALANCES, status_filter=BALANCE_STATE_OWED,
        sort_by="outstanding", ascending=False, limit=5,
    )
    assert rows and to_do.debts_card.count_badge.text() == f"{stats['total_students_with_debt']} em"
    assert [(row.item.title, row.item.value) for row in to_do.debts_card.rows] == [
        (row.student_name, money_text(row.debt_amount)) for row in rows
    ]


def test_a_session_leads_to_its_class_and_back_leads_home(desktop) -> None:
    opened = desktop("admin")
    window, home = opened.window, _home(opened)
    row = home.to_do.sessions_card.rows[0]
    name = row.item.title
    row.click()
    page = opened.class_.detail_page
    assert window.central_stack.currentWidget() is opened.class_
    assert opened.class_.content_stack.currentWidget() is page
    assert page.head.title_label.text() == name
    page.head.back_button.click()
    assert window.central_stack.currentWidget() is home


def test_a_debt_leads_to_the_payments_of_the_student(desktop) -> None:
    opened = desktop("admin")
    window, home = opened.window, _home(opened)
    row = home.to_do.debts_card.rows[0]
    name = row.item.title
    row.setFocus()
    QTest.keyClick(row, Qt.Key.Key_Return)
    page = opened.student.detail_page
    assert window.central_stack.currentWidget() is opened.student
    assert page.financial_tab.isVisible()
    assert name in page.head.title_label.text()
    page.head.back_button.click()
    assert window.central_stack.currentWidget() is home


def test_without_student_records_a_debt_leads_to_the_debt_page(desktop) -> None:
    opened = desktop("finance")
    _home(opened).to_do.debts_card.rows[0].click()
    shell = opened.finance
    assert opened.window.central_stack.currentWidget() is shell
    assert shell.content_stack.currentWidget() is shell.outstanding_page


@pytest.mark.parametrize("card, workspace, page", (
    ("sessions", "class_", "list_page"), ("contracts", "class_", "list_page"),
    ("debts", "finance", "outstanding_page"),
))
def test_the_whole_list_is_one_click_away(desktop, card, workspace, page) -> None:
    opened = desktop("admin")
    getattr(_home(opened).to_do, f"{card}_card").all_button.click()
    shell = getattr(opened, workspace)
    assert opened.window.central_stack.currentWidget() is shell
    assert shell.content_stack.currentWidget() is getattr(shell, page)


def test_one_refused_read_leaves_the_others(broken, monkeypatch) -> None:
    home = broken.window.home_page
    monkeypatch.setattr(
        home.to_do._outstanding, "get_outstanding_page",
        lambda **_options: (_ for _ in ()).throw(RuntimeError("no")), raising=False,
    )
    broken.window._go_home()
    home.to_do.refresh()
    assert home.to_do.debts_card.note_label.text() == "Chưa tải được. Hãy bấm Tải lại."
    assert home.to_do.debts_card.rows == [] and home.to_do.sessions_card.rows
