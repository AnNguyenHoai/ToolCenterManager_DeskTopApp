"""What a page starts after the user has left it concerns that page alone (Issue #142)."""

from __future__ import annotations

import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox
from sqlalchemy import update

from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.models.income import Income
from centermanager.ui.page_loading import is_loading
from centermanager.ui.student_workspace.documents_widget import UploadDocumentDialog
from desktop_app import FILES, CountingTransport, DesktopApp, until
from test_files_on_screen import PDF
from test_page_loading import _content, _covers
from test_rpc_reads import PASSWORD

AWAY = 0.15
NOWHERE = "zzz"  # found in no list


@pytest.fixture
def away_app(link) -> DesktopApp:
    return DesktopApp(link(round_trip=AWAY).url)


def _open_list(app: DesktopApp, name: str, ids):
    if name == "students":
        return app.open_students().list_page
    if name == "audit":
        app.window._on_workspace_selected("admin")
        app.window.admin_workspace.navigate_to("audit")
        app.settle()
        return app.window.visible_page()
    return app.open_finance(name, ids.lesson_day)


def _type(page, word: str) -> None:
    """As the user does: the search starts a moment after the last letter."""
    getattr(page.search_bar, "search_input", page.search_bar).setText(word)
    assert page._search_debounce.isActive()


@pytest.fixture(autouse=True)
def books_of_the_month(database) -> None:
    """Income that belongs to the month of the lesson, and a draft of its settlement."""
    first = database.ids.lesson_day.replace(day=1)
    with database.factory.begin() as db:
        db.execute(update(Income).values(finance_period_start=first))
        db.add(FinancialSettlement(
            finance_period_start=first,
            finance_period_end=(first + timedelta(days=31)).replace(day=1) - timedelta(days=1),
            status="DRAFT", actual_closing_cash=Decimal("7000"),
            actual_closing_bank=Decimal("8000"), comment="Counted on Monday",
        ))


def _search_starts(page, meanwhile) -> None:
    """The moment comes while ``meanwhile`` is on its way, however slow this computer is."""
    assert page._search_debounce.isActive() and is_loading(meanwhile)
    page._search_debounce.start(20)


def _is_as_read_directly(app: DesktopApp, page) -> None:
    app.settle()
    until(lambda: _covers(page) == [], 3)
    assert app.window.visible_page() is page
    shown = _content(page)
    with app.reading_directly():
        app.window.reload_current_page()
        app.settle()
    assert shown == _content(page)


@pytest.mark.parametrize("name, other", (
    ("students", "classes"), ("students", "settlement"), ("income", "student"),
    ("expense", "settlement"), ("outstanding", "classes"), ("audit", "student"),
))
def test_a_search_left_before_it_starts_leaves_the_next_page_alone(
    away_app, database, name, other,
) -> None:
    ids = database.ids

    def work(app) -> None:
        # The period that the finance pages are opened with.
        app.open_finance("dashboard", ids.lesson_day)
        page = _open_list(app, name, ids)
        everything = page.data_table.total_rows
        assert everything > 0
        page._search_debounce.setInterval(5000)
        _type(page, NOWHERE)
        window = app.window
        if other == "classes":
            window._on_workspace_selected("class")
            window.class_workspace.navigate_to("classes")
        elif other == "student":
            window._on_workspace_selected("student")
            window.student_workspace.show_student(ids.student)
        else:
            if window.central_stack.currentWidget() is not window.finance_workspace:
                window._on_workspace_selected("finance")
            window.finance_workspace.navigate_to("settlement")
        opened = window.visible_page()
        _search_starts(page, opened)
        until(lambda: not page._search_debounce.isActive(), 3)
        _is_as_read_directly(app, opened)
        if other == "classes":
            assert opened.data_table.table.rowCount() > 0
        elif other == "settlement":
            assert opened.comment_edit.toPlainText() == "Counted on Monday"

        # The list still has the word, and shows what it finds.
        page = _open_list(app, name, ids)
        assert page.data_table.total_rows == 0 < everything
        _is_as_read_directly(app, page)

    away_app.run("admin", PASSWORD, work)
    assert away_app.boxes == []


@pytest.mark.parametrize("name", ("income", "expense"))
def test_a_search_does_not_bring_back_the_period_before(away_app, database, name) -> None:
    def work(app) -> None:
        page = app.open_finance(name, database.ids.lesson_day)
        combo = app.window.finance_workspace.period_combo
        assert page.data_table.total_rows > 0
        page._search_debounce.setInterval(5000)
        _type(page, "0")
        combo.setCurrentIndex((combo.currentIndex() + 1) % combo.count())
        _search_starts(page, page)
        while page._search_debounce.isActive() or is_loading(page):
            assert _covers(page), "rows of one period under the name of another"
            QTest.qWait(5)
        _is_as_read_directly(app, page)

    away_app.run("admin", PASSWORD, work)
    assert away_app.boxes == []


def test_an_upload_that_ends_behind_another_page_leaves_its_input_alone(
    app, database, tmp_path, monkeypatch,
) -> None:
    app.chosen = [tmp_path / "slow.pdf"]
    app.chosen[0].write_bytes(PDF)
    may_go_on = threading.Event()
    request = CountingTransport.request

    def send(transport, method, path, **kwargs):
        if method != "GET" and path.startswith(FILES):
            assert may_go_on.wait(60)
        return request(transport, method, path, **kwargs)

    monkeypatch.setattr(CountingTransport, "request", send)

    def work(app) -> None:
        ids = database.ids
        app.open_finance("settlement", ids.lesson_day)
        widget = app.open_student(ids.student, "documents_tab").documents_widget
        before = len(widget._documents)
        app.answer(UploadDocumentDialog, lambda dialog: dialog.accept())
        widget.upload_btn.click()
        page = app.open_finance("settlement")
        page.actual_cash.setText("1234")
        page.comment_edit.setPlainText("Half entered")
        assert widget.transfer.busy, "the upload still runs"
        may_go_on.set()
        until(lambda: not widget.transfer.busy)
        app.settle()
        assert page.comment_edit.toPlainText() == "Half entered"
        assert page.has_unsaved_input()
        # The record shows the new file when it is opened again.
        widget = app.open_student(ids.student, "documents_tab").documents_widget
        assert len(widget._documents) == before + 1
        app.answer(QMessageBox, lambda box: next(
            item for item in box.buttons() if item.text() == "Vẫn đóng").click())

    app.run("admin", PASSWORD, work)
    assert app.boxes == []
