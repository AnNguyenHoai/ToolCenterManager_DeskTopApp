"""TECH-108c: the Finance workspace in server mode, by role and beside the local app."""

from __future__ import annotations

import sys
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from itertools import zip_longest

import pytest
from PySide6.QtCore import QEvent, QPoint
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QInputDialog, QLabel, QLineEdit, QMenu,
    QMessageBox, QPlainTextEdit, QPushButton, QTableWidget,
)

from centermanager.core.current_user import set_current_user
from centermanager.services.permission_service import PermissionService
from centermanager.ui.edit_access import (
    NOT_PERMITTED_TEXT, use_server_permissions,
)
from centermanager.ui.finance_workspace import FinanceWorkspaceShell
from centermanager.ui.finance_workspace import (
    expense_list_page, income_list_page, wallet_transfer_list_page,
)
from centermanager.ui.finance_workspace.action_state import PERIOD_CLOSED_TEXT
from centermanager.ui.shared import row_actions
from conftest import Desktop
from test_buttons_by_role import _menu
# The same bookkeeping on SQLite and behind the server.
from test_rpc_finance_reads import books, make_books, shared_books  # noqa: F401
from test_rpc_reads import CLOSED_MONTH, TODAY
from test_rpc_writes import ALLOWED_ROLES, ROLES

FINANCE_ROLES = ("admin", "manager", "finance")
PAGES = (
    "dashboard", "income", "expense", "wallet_transfer", "outstanding", "settlement", "diagnostics",
)


def _add_income(desktop) -> int:
    """The seeded payments belong to no period, so its list does not show them."""
    return desktop.window._income_service.create_income(
        Decimal("250000.50"), "Tuition", "CASH", desktop.ids.lesson_day,
        student_id=desktop.ids.student, class_id=desktop.ids.class_,
        enrollment_id=desktop.ids.enrollment, invoice_status="INVOICED",
    ).id


def _buttons(desktop, monkeypatch) -> dict:
    """Every control that writes: name -> (control, its server method)."""
    added = _add_income(desktop)
    income = desktop.open_finance("income", desktop.ids.lesson_day)
    row = next(n for n, item in enumerate(income._incomes) if item.id == added)
    menu = _menu(monkeypatch, income_list_page, lambda: income._on_context_menu(QPoint(), row))
    voided = _menu(monkeypatch, income_list_page, lambda: (
        setattr(income._incomes[row], "status", "VOIDED"),
        income._on_context_menu(QPoint(), row),
    ))
    expense = desktop.open_finance("expense")
    row = next(n for n, item in enumerate(expense._expenses) if item.id == desktop.ids.advance)
    expense.data_table.table.selectRow(row)
    advance = _menu(monkeypatch, expense_list_page, lambda: expense._on_context_menu(QPoint(), row))
    transfers = desktop.open_finance("wallet_transfer")
    transfers.data_table.table.selectRow(0)
    transfer = _menu(
        monkeypatch, wallet_transfer_list_page, lambda: transfers._on_context_menu(QPoint(), 0)
    )
    settlement = desktop.open_finance("settlement")
    return {
        "income add": (income.add_btn, "IncomeService.create_income"),
        "income edit": (menu["Sửa…"], "IncomeService.update_income"),
        "income void": (menu["Hủy khoản thu…"], "IncomeService.void_income"),
        "income delete": (voided["Xóa khỏi danh sách…"], "IncomeService.delete_income"),
        "expense add": (expense.add_btn, "ExpenseService.create_expense"),
        "expense edit": (advance["Sửa…"], "ExpenseService.update_expense"),
        "expense delete": (advance["Xóa…"], "ExpenseService.delete_expense"),
        "expense reimburse": (expense.reimburse_btn, "ExpenseService.reimburse_expense"),
        "menu reimburse": (advance["Hoàn trả…"], "ExpenseService.reimburse_expense"),
        "transfer add": (transfers.add_btn, "WalletTransferService.create_transfer"),
        "transfer void": (transfers.void_btn, "WalletTransferService.void_transfer"),
        "menu void transfer": (transfer["Hủy…"], "WalletTransferService.void_transfer"),
        "save draft": (settlement.save_btn, "FinancialSettlementService.save_draft"),
        "confirm": (settlement.confirm_btn, "FinancialSettlementService.confirm"),
        "period settings": (desktop.finance.period_config_action, "FinancePeriodService.configure"),
    }


@pytest.mark.parametrize("role", FINANCE_ROLES)
def test_buttons_follow_the_approved_roles(desktop, monkeypatch, role) -> None:
    opened = desktop(role)
    found = _buttons(opened, monkeypatch)
    assert {name: control.isEnabled() for name, (control, _method) in found.items()} == {
        name: role in ALLOWED_ROLES[method] for name, (_control, method) in found.items()
    }
    for name, (control, _method) in found.items():
        assert (control.toolTip() == NOT_PERMITTED_TEXT) is (not control.isEnabled()), name
    reopen = opened.open_finance("settlement", CLOSED_MONTH).reopen_btn
    assert reopen.isVisible()
    assert reopen.isEnabled() is (role in ALLOWED_ROLES["FinancialSettlementService.reopen"])


def test_a_closed_period_locks_its_entries_and_says_why(desktop, monkeypatch) -> None:
    opened = desktop("admin")
    income = opened.open_finance("income", CLOSED_MONTH)
    expense = opened.open_finance("expense")
    transfers = opened.open_finance("wallet_transfer")
    settlement = opened.open_finance("settlement")
    for control in (income.add_btn, expense.add_btn, transfers.add_btn, settlement.save_btn, settlement.confirm_btn):
        assert not control.isEnabled() and control.toolTip() == PERIOD_CLOSED_TEXT
    # Open again in another period, with their own tooltip.
    opened.open_finance("income", opened.ids.lesson_day)
    opened.open_finance("expense")
    opened.open_finance("wallet_transfer")
    for control in (income.add_btn, expense.add_btn, transfers.add_btn):
        assert control.isEnabled() and control.toolTip() != PERIOD_CLOSED_TEXT


def test_a_settlement_that_must_wait_says_why(desktop) -> None:
    opened = desktop("admin")
    page = opened.open_finance("settlement", TODAY)
    lesson_month = f"{opened.ids.lesson_day.replace(day=1):%d/%m/%Y}"
    assert page.opening_cash.text() == "" and not page.opening_cash.isEnabled()
    assert page.opening_note.isVisible() and f"cần chốt kỳ {lesson_month}" in page.opening_note.text()
    assert page.save_btn.isEnabled() and not page.confirm_btn.isEnabled()
    assert "Chỉ chốt được sau ngày cuối kỳ" in page.confirm_btn.toolTip()
    board = opened.open_finance("dashboard", TODAY)
    assert f"cần chốt kỳ {lesson_month}" in board.opening_label.text()

    page = opened.open_finance("settlement", opened.ids.lesson_day)
    assert page.confirm_btn.isEnabled() and "Số thực tế cuối kỳ" in page.opening_note.text()
    page.actual_cash.setText("0")
    page.actual_bank.setText("0")
    page.comment_edit.setPlainText("Counted")
    page.confirm_btn.click()
    assert page.status_label.text() == "Đã chốt"
    reopen = opened.open_finance("settlement", CLOSED_MONTH).reopen_btn
    assert not reopen.isEnabled() and lesson_month in reopen.toolTip()
    assert "Tiền mặt 1.000 đ" in opened.open_finance("dashboard", opened.ids.lesson_day).opening_label.text()


def test_a_period_that_could_not_be_checked_is_not_called_closed(broken) -> None:
    income = broken.open_finance("income", broken.ids.lesson_day)
    broken.lose_connection()
    broken.finance.navigate_to("income")
    assert income.add_btn.toolTip() != PERIOD_CLOSED_TEXT
    assert income.data_table.table.rowCount() == 0


# --- Every page and every button that is on ------------------------------------------


class _Clicker:
    """Presses whatever a role is offered, also in the dialogs that this opens."""

    def __init__(
        self, desktop, monkeypatch, folder, menus=(
            income_list_page, expense_list_page, wallet_transfer_list_page,
        )
    ) -> None:
        self.pressed: set[str] = set()
        self.dialogs: set[str] = set()
        self.errors: list[BaseException] = []
        self.answers: list[tuple[str, int]] = []
        self._depth = 0
        send = desktop.transport.request

        def request(method, path, **kwargs):
            response = send(method, path, **kwargs)
            body = kwargs.get("json") or {}
            self.answers.append((f"{body.get('service')}.{body.get('method')}",
                                 response.status_code))
            return response

        clicker = self

        class PressedMenu(QMenu):
            def exec(self, *_args):
                for action in self.actions():
                    if action.isEnabled():
                        clicker.pressed.add(action.text())
                        action.trigger()

        files = iter(range(1000))
        monkeypatch.setattr(desktop.transport, "request", request)
        monkeypatch.setattr(sys, "excepthook", lambda _type, error, _trace: self.errors.append(error))
        monkeypatch.setattr(QDialog, "exec", lambda dialog: self._use_dialog(dialog))
        for module in (*menus, row_actions):
            monkeypatch.setattr(module, "QMenu", PressedMenu)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
            lambda *_args, **_kwargs: (str(folder / f"{next(files)}.csv"), "")))
        # The user looks for a file, and then chooses none.
        monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(
            lambda *_args, **_kwargs: ("", "")))
        monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(
            lambda *_args, **_kwargs: ([], "")))
        monkeypatch.setattr(QInputDialog, "getText", staticmethod(
            lambda *_args, **_kwargs: ("Reason", True)))

    def _use_dialog(self, dialog) -> int:
        self.dialogs.add(type(dialog).__name__)
        dialog.show()
        QApplication.processEvents()
        if self._depth < 2 and dialog.isVisible():
            self._depth += 1
            self.press_all(dialog)
            self._depth -= 1
        dialog.reject()
        return dialog.result()

    def _press_entries(self, menu) -> None:
        for action in menu.actions():
            if action.isVisible() and action.isEnabled() and not action.isSeparator():
                self.pressed.add(action.text())
                action.trigger()
                QApplication.processEvents()

    def press_all(self, parent) -> None:
        for control in parent.findChildren(QPushButton):
            if parent.isVisible() and control.isVisible() and control.isEnabled():
                self.pressed.add(control.text())
                if control.menu() is None:
                    control.click()
                else:
                    self._press_entries(control.menu())
                QApplication.processEvents()


@pytest.mark.parametrize("role", ROLES)
def test_no_offered_button_fails(desktop, monkeypatch, tmp_path, role) -> None:
    opened = desktop(role)
    clicker = _Clicker(opened, monkeypatch, tmp_path)
    window = opened.window
    window._on_workspace_selected("finance")
    if role not in FINANCE_ROLES:
        assert window.finance_workspace.message == NOT_PERMITTED_TEXT
        assert window.global_sidebar._items["finance"].isHidden()
        assert window.central_stack.currentWidget() is window.home_page
        clicker.press_all(window.central_stack.currentWidget())
    else:
        _add_income(opened)
        for day in (opened.ids.lesson_day, CLOSED_MONTH):
            for page_id in PAGES:
                page = opened.open_finance(page_id, day)
                table = getattr(page, "data_table", None)
                rows = range(min(3, table.table.rowCount())) if table is not None else ()
                for row in rows:
                    table.row_double_clicked.emit(row)
                    opened.open_finance(page_id)  # a student may have been opened
                    table.context_menu_requested.emit(QPoint(), row)
                opened.open_finance(page_id)
                if table is not None and table.table.rowCount():
                    table.table.selectRow(0)
                clicker.press_all(page)
                clicker.press_all(opened.finance.header)
        assert {"IncomeFormDialog", "ExpenseFormDialog", "IncomeDetailDialog",
                "ExpenseDetailDialog", "TuitionDetailDialog", "WalletTransferFormDialog",
                "TuitionPeriodMovementDialog", "WalletTransferDetailDialog",
                "StudentPaymentsDialog"} <= clicker.dialogs
        assert ("FinancePeriodConfigDialog" in clicker.dialogs) is (role == "admin")
        assert {
            "Xuất CSV", "Danh sách (CSV)", "Lưu nháp", "Hủy khoản thu…", "Sửa…", "Hủy…",
            "Biến động công nợ trong kỳ…",
        } <= clicker.pressed
        assert len(list(tmp_path.glob("*.csv"))) >= 5

    assert clicker.errors == []
    assert [item for item in clicker.answers if item[1] in (401, 403) or item[1] >= 500] == []
    assert not window.connection_banner.isVisible()


def test_finance_role_works_only_in_finance(desktop) -> None:
    opened = desktop("finance")
    window = opened.window
    page = opened.open_finance("outstanding", opened.ids.lesson_day)
    assert window.central_stack.currentWidget() is window.finance_workspace
    page.student_selected.emit(opened.ids.student)
    assert window.central_stack.currentWidget() is window.finance_workspace
    window._on_workspace_selected("student")
    assert window.student_workspace.message == NOT_PERMITTED_TEXT
    assert opened.messages == []


# --- The same figures as the local app -----------------------------------------------


@contextmanager
def _local_finance(books, username="admin"):  # noqa: F811
    """The workspace as app.py builds it, on the SQLite copy of the same books."""
    services = books.desktop.desktop
    permissions = PermissionService(books.desktop.factory)
    use_server_permissions(None)
    set_current_user(permissions.get_user(permissions.get_user_by_username(username).id))
    shell = FinanceWorkspaceShell(
        income_service=services["IncomeService"], student_service=services["StudentService"],
        class_service=services["ClassService"], expense_service=services["ExpenseService"],
        dashboard_service=services["FinanceDashboardService"],
        outstanding_service=services["OutstandingService"],
        finance_period_service=services["FinancePeriodService"],
        wallet_transfer_service=services["WalletTransferService"],
        settlement_service=services["FinancialSettlementService"],
        diagnostics_service=services["FinanceDiagnosticsService"],
        attachment_service=None,
        tuition_period_movement_service=services["TuitionPeriodMovementService"],
        tuition_detail_service=services["TuitionDetailService"],
    )
    shell.resize(1400, 900)
    shell.show()
    try:
        yield shell
    finally:
        shell.close()
        shell.deleteLater()
        set_current_user(None)


def _on_screen(page) -> dict[str, list]:
    """All that a user can read on the page, apart from the moment it was read."""
    return {
        "labels": [
            item.text() for item in page.findChildren(QLabel)
            if item.text() and item.isVisibleTo(page) and "Chạy lúc" not in item.text()
        ],
        "tables": [
            [[table.item(row, column).text() if table.item(row, column) else ""
              for column in range(table.columnCount())] for row in range(table.rowCount())]
            for table in page.findChildren(QTableWidget)
        ],
        "entered": [item.text() for item in page.findChildren(QLineEdit)]
        + [item.toPlainText() for item in page.findChildren(QPlainTextEdit)]
        + [item.currentText() for item in page.findChildren(QComboBox)],
    }


def _read_all(shell, folder, monkeypatch) -> dict:
    """Every page in two periods, plus the CSV files its buttons write."""
    seen: dict = {}
    pool_wait = shell.diagnostics_page._pool.waitForDone
    for day in (date(2026, 12, 5), date(2026, 11, 5)):
        combo = shell.period_combo
        combo.setCurrentIndex(next(
            index for index in range(combo.count()) if combo.itemData(index).contains(day)
        ))
        for page_id in PAGES:
            shell.navigate_to(page_id)
            pool_wait(20_000)
            QApplication.processEvents()
            # Cards of the period before wait here until they are deleted.
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            page = shell.content_stack.currentWidget()
            seen[page_id, day.month] = _on_screen(page)
            export = getattr(page, "export_btn", None) or getattr(page, "export_action", None)
            if export is not None:
                target = folder / f"{page_id}-{day.month}.csv"
                monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
                    lambda *_args, target=target, **_kwargs: (str(target), "")))
                export.click() if isinstance(export, QPushButton) else export.trigger()
                pool_wait(20_000)
                QApplication.processEvents()
                seen["file", page_id, day.month] = target.read_bytes()
    seen["periods"] = [shell.period_combo.itemText(n) for n in range(shell.period_combo.count())]
    return seen


def test_every_page_shows_and_exports_what_the_local_app_does(
    qapp, books, monkeypatch, tmp_path  # noqa: F811
) -> None:
    messages: list = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(
            lambda _parent, *args, **_kwargs: messages.append(args[:2])))
    (tmp_path / "server").mkdir()
    (tmp_path / "local").mkdir()
    opened = Desktop(books.server.client, _Rows(books.server), "admin")
    try:
        opened.window._on_workspace_selected("finance")
        server = _read_all(opened.finance, tmp_path / "server", monkeypatch)
    finally:
        opened.window.close()
        opened.window.deleteLater()
        use_server_permissions(None)
    with _local_finance(books) as shell:
        local = _read_all(shell, tmp_path / "local", monkeypatch)

    assert messages == []
    assert server.keys() == local.keys() and len(server) == 2 * len(PAGES) + 2 * 5 + 1
    for key in local:
        if isinstance(local[key], dict):
            for part in local[key]:
                pairs = zip_longest(server[key][part], local[key][part])
                assert [pair for pair in pairs if pair[0] != pair[1]] == [], (key, part)
        assert server[key] == local[key], key
    # Real figures, not two empty screens.
    shown = str(server["dashboard", 12]) + str(server["settlement", 11])
    assert "3.912.235 đ" in shown and "Đã chốt" in shown
    assert "700.000,50" in str(server["wallet_transfer", 12])
    assert "Slip 12".encode() in server["file", "wallet_transfer", 12]
    assert b"Student SHORT" in server["file", "outstanding", 12]


class _Rows:
    """What ``Desktop`` reads of a database."""

    def __init__(self, env) -> None:
        self.ids, self.factory = env.ids, env.factory
