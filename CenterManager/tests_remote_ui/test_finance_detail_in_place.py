"""BUG-035: a detail opens on the finance page in front, and closing it leaves the page as it was."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QMessageBox, QPushButton

import test_rpc_finance_reads
from centermanager.core.current_user import set_current_user
from centermanager.ui.edit_access import use_server_permissions
from centermanager.ui.finance_workspace.tuition_detail_dialog import TuitionDetailDialog
from conftest import Desktop
from test_finance_workspace import _Rows, _local_finance
from test_rpc_finance_reads import (  # noqa: F401
    _add_bulk, _center_time, _keep_the_books, make_books,
)

OPEN_STUDENT = "Mở học sinh"
DASHBOARD_TABLES = {"income_table": "IncomeDetailDialog", "expense_table": "ExpenseDetailDialog"}


@pytest.fixture(scope="module")
def many_books(make_books):  # noqa: F811
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(test_rpc_finance_reads, "BULK", 30)  # two pages
        return make_books(_keep_the_books, _add_bulk)


@pytest.fixture(params=("local", "server"))
def finance(request, qapp, many_books, monkeypatch):
    """Open the Finance workspace for a role, in the local app and in server mode."""
    _center_time(2026, 12, 5, 1, 30)
    messages, dialogs, closing = [], [], []
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(
        lambda _parent, *args, **_kwargs: messages.append(args[:2])))

    def open_as(username: str) -> SimpleNamespace:
        opened = SimpleNamespace(
            messages=messages, dialogs=dialogs, students=[], press=None, window=None)
        if request.param == "server":
            desktop = Desktop(many_books.server.client, _Rows(many_books.server), username)
            _center_time(2026, 12, 5, 1, 30)  # signing in set the real clock of the center
            closing.append(desktop.window.deleteLater)
            closing.append(desktop.window.close)
            desktop.window._on_workspace_selected("finance")
            opened.window, opened.shell = desktop.window, desktop.finance
        else:
            local = _local_finance(many_books, username)
            opened.shell = local.__enter__()
            closing.append(lambda: local.__exit__(None, None, None))
        opened.shell.student_selected.connect(opened.students.append)

        def use(dialog) -> int:
            dialog.show()
            QApplication.processEvents()
            buttons = {b.text(): b for b in dialog.findChildren(QPushButton) if b.isVisible()}
            dialogs.append((type(dialog).__name__, buttons.keys()))
            if opened.press is None:
                dialog.reject()
            else:
                buttons[opened.press].click()
            return dialog.result()

        monkeypatch.setattr(QDialog, "exec", use)
        return opened

    yield open_as
    for close in reversed(closing):
        close()
    use_server_permissions(None)
    set_current_user(None)


def _double_click(table, row: int) -> None:
    table.selectRow(row)
    table.doubleClicked.emit(table.model().index(row, 0))
    QApplication.processEvents()


def _looks(page, table) -> dict:
    grid = table.table
    return {
        "chosen": [combo.currentText() for combo in page.findChildren(QComboBox)],
        "rows": [grid.item(n, 0).data(Qt.ItemDataRole.UserRole) for n in range(grid.rowCount())],
        "selected": sorted({index.row() for index in grid.selectedIndexes()}),
        "page": (table.current_page, table.page_size, table.total_rows),
    }


def _is_in_front(opened, page_id: str) -> bool:
    shell = opened.shell
    if opened.window is not None and (
        opened.window.central_stack.currentWidget() is not shell
        or not opened.window.global_sidebar._items["finance"].isChecked()
    ):
        return False
    return (
        shell.content_stack.currentWidget() is getattr(shell, f"{page_id}_page")
        and [button._page_id for button in shell.nav._buttons if button.isChecked()] == [page_id]
    )


def _outstanding_page_two(opened):
    """Page 2 of the debts of one class, sorted by name."""
    opened.shell.navigate_to("outstanding")
    page = opened.shell.outstanding_page
    page.status_combo.setCurrentIndex(page.status_combo.findText("Còn nợ"))
    page.class_combo.setCurrentIndex(page.class_combo.findText("BIG"))
    page.search_bar.setText("Bulk")
    page._search_debounce.stop()
    page._filters_changed()
    page.data_table.sort_requested.emit("student_name", True)
    page.data_table.next_btn.click()
    assert page.data_table.current_page == 2 and len(page._items) > 3
    return page


@pytest.mark.parametrize("role", ("admin", "finance"))
def test_closing_the_tuition_detail_leaves_outstanding_as_it_was(finance, role) -> None:
    opened = finance(role)
    page = _outstanding_page_two(opened)
    page.data_table.table.selectRow(3)
    before = _looks(page, page.data_table)
    assert before["selected"] == [3]

    _double_click(page.data_table.table, 3)

    [(name, buttons)] = opened.dialogs
    assert name == "TuitionDetailDialog"
    assert (OPEN_STUDENT in buttons) is (role == "admin")
    assert opened.students == [] and opened.messages == []
    assert _is_in_front(opened, "outstanding")
    assert _looks(page, page.data_table) == before
    assert page.search_bar.text() == "Bulk"
    assert (page._sort_by, page._sort_ascending) == ("student_name", True)


def test_the_button_in_the_tuition_detail_opens_the_student(finance) -> None:
    opened = finance("admin")
    page = _outstanding_page_two(opened)
    opened.press = OPEN_STUDENT
    student_id = page._items[3].student_id

    _double_click(page.data_table.table, 3)

    assert opened.students == [student_id]
    if opened.window is not None:
        window = opened.window
        assert window.central_stack.currentWidget() is window.student_workspace
        assert window.student_workspace._current_student_id == student_id
        assert window.global_sidebar._items["student"].isChecked()
        assert not window.global_sidebar._items["finance"].isChecked()


@pytest.mark.parametrize("table_name", DASHBOARD_TABLES)
@pytest.mark.parametrize("role", ("admin", "finance"))
def test_a_recent_entry_opens_on_the_dashboard(finance, role, table_name) -> None:
    opened = finance(role)
    page = opened.shell.dashboard_page
    table = getattr(page, table_name)
    table.table.selectRow(2)
    before = _looks(page, table)
    assert before["selected"] == [2]

    _double_click(table.table, 2)

    assert [name for name, _buttons in opened.dialogs] == [DASHBOARD_TABLES[table_name]]
    assert opened.messages == []
    assert _is_in_front(opened, "dashboard")
    assert _looks(page, table) == before


def test_a_detail_that_cannot_be_read_is_reported_on_the_same_page(finance, monkeypatch) -> None:
    opened = finance("admin")
    shell = opened.shell

    def fail(*_args, **_kwargs):
        raise ValueError("gone")

    for service, method in (
        (shell._income_service, "get_income"), (shell._expense_service, "get_expense"),
        (shell._tuition_detail_service, "get_detail"),
    ):
        monkeypatch.setattr(service, method, fail, raising=False)
    for table_name in DASHBOARD_TABLES:
        _double_click(getattr(shell.dashboard_page, table_name).table, 0)
        assert len(opened.messages) == 1
        opened.messages.clear()
        assert _is_in_front(opened, "dashboard")
    page = _outstanding_page_two(opened)
    before = _looks(page, page.data_table)["rows"]
    _double_click(page.data_table.table, 3)
    assert opened.messages == [("Lỗi", "Không thể tải chi tiết học phí.\ngone")]
    assert _is_in_front(opened, "outstanding") and opened.students == []
    assert _looks(page, page.data_table)["rows"] == before


def test_a_lost_connection_leaves_the_page_and_shows_the_banner(broken, monkeypatch) -> None:
    monkeypatch.setattr(QDialog, "exec", lambda dialog: (
        dialog.show(), QApplication.processEvents(), dialog.result())[-1])
    page = broken.open_finance("outstanding")
    rows = page.data_table.table.rowCount()
    assert rows
    opened = SimpleNamespace(window=broken.window, shell=broken.finance)
    broken.lose_connection()
    _double_click(page.data_table.table, 0)
    assert broken.window.connection_banner.isVisible()
    assert _is_in_front(opened, "outstanding")
    assert page.data_table.table.rowCount() == rows
    assert broken.messages == []


def test_enter_closes_the_tuition_detail(finance) -> None:
    opened = finance("admin")
    page = _outstanding_page_two(opened)
    detail = opened.shell._tuition_detail_service.get_detail(page._items[0].enrollment_id)
    dialog = TuitionDetailDialog(detail, page, can_open_student=True)
    dialog.show()
    QApplication.processEvents()
    QTest.keyClick(dialog, Qt.Key.Key_Return)
    assert not dialog.isVisible()
    assert not dialog.student_requested
