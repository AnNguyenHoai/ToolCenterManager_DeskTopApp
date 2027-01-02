"""FEAT-018: what a double click, Enter and the context menu of a row do, and the way back.

Here: the finance tables and those of the students; test_row_actions_staff.py has the others.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QListWidget, QMenu, QPushButton, QTabWidget

import centermanager.ui.auto_refresh as auto_refresh
from centermanager.core.data_areas import DataArea
from centermanager.events.server_events import ServerDataChanged
from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.income import Income
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.models.wallet_transfer import WalletTransfer
from centermanager.ui.admin_workspace import role_list_page, user_list_page
from centermanager.ui.class_workspace import class_list_page
from centermanager.ui.finance_workspace import (
    expense_list_page, income_list_page, wallet_transfer_list_page,
)
from centermanager.ui.finance_workspace.student_payments_dialog import StudentPaymentsDialog
from centermanager.ui.finance_workspace.tuition_detail_dialog import TuitionDetailDialog
from centermanager.ui.shared import row_actions
from centermanager.ui.shared.data_table import DataTable
from centermanager.ui.student_workspace import student_list_page
from centermanager.ui.teacher_workspace import teacher_list_page
from test_rpc_reads import LESSON_MONTH, TODAY
from test_rpc_writes import ROLES

MANY = 26  # A page holds 20 rows.
UNLINKED = 60  # A page of the diagnostics holds 50.
OF_DIALOG = {
    "TuitionDetailDialog": lambda dialog: dialog._detail.enrollment_id,
    "IncomeDetailDialog": lambda dialog: dialog._income_id,
    "SessionDetailDialog": lambda dialog: dialog._session_id,
    "WalletTransferDetailDialog": lambda dialog: dialog.windowTitle(),
    "StudentPaymentsDialog": lambda dialog: dialog._student_id,
    "VoucherAttachmentDialog": lambda dialog: None,
    "ExpenseDetailDialog": lambda dialog: None,
}


def _fill(desktop) -> None:
    """The main student in many classes, each with a lesson, a debt and a payment."""
    ids, day = desktop.ids, desktop.ids.lesson_day
    with desktop.factory.begin() as db:
        period = db.query(FinancePeriod).one()
        money = {"student_id": ids.student, "payment_date": day, "status": "ACTIVE",
                 "income_type": "Tuition", "finance_period_start": LESSON_MONTH}
        for n in range(MANY):
            class_ = Class(name=f"Many {n:02d}", course="Zebra", status="ACTIVE",
                           course_fee=1_000_000, planned_sessions=2)
            db.add(class_)
            db.flush()
            enrollment = Enrollment(
                student_id=ids.student, class_id=class_.id, class_name=class_.name,
                course_name="Zebra", status="ACTIVE", start_date=day,
                agreed_course_fee=Decimal(1_000_000), unit_fee=Decimal(500_000),
                planned_sessions=2, enrolled_from_session=1, enrolled_until_session=2,
            )
            lesson = Session(class_id=class_.id, session_number=1, title=f"First of {n:02d}",
                             scheduled_date=day - timedelta(days=n), status="Completed",
                             actual_date=day - timedelta(days=n))
            db.add_all([enrollment, lesson])
            db.flush()
            db.add_all([
                Attendance(session_id=lesson.id, student_id=ids.student, status="Present"),
                # From 20,000 to 520,000: as text, 40,000 would come after 100,000.
                Income(**money, class_id=class_.id, enrollment_id=enrollment.id,
                       payment_method="CASH", amount=Decimal(20_000 * (n + 1))),
                WalletTransfer(transfer_date=day, finance_period_id=period.id, from_wallet="CASH",
                               to_wallet="BANK", amount=Decimal(1000 + n), note=f"Slip {n}",
                               created_by="Cashier", status="ACTIVE"),
            ])
        db.add_all(Income(**money, class_id=ids.class_, payment_method="BANK",
                          amount=Decimal(100 + n)) for n in range(UNLINKED))


class _Watch:
    """Which record was opened, whether in a dialog or in another part of the app."""

    def __init__(self, desktop, monkeypatch) -> None:
        self.window = desktop.window
        self.dialogs: list[tuple[str, object]] = []
        self.menu: QMenu | None = None

        def show(dialog) -> int:
            dialog.show()
            QApplication.processEvents()
            name = type(dialog).__name__
            self.dialogs.append((name, OF_DIALOG[name](dialog)))
            dialog.reject()
            return dialog.result()

        watch = self

        class KeptMenu(QMenu):
            def exec(self, *_args):
                watch.menu = self

        monkeypatch.setattr(QDialog, "exec", show)
        for module in (row_actions, income_list_page, expense_list_page,
                       wallet_transfer_list_page, student_list_page, class_list_page,
                       teacher_list_page, user_list_page, role_list_page):
            monkeypatch.setattr(module, "QMenu", KeptMenu)

    def record_in_front(self):
        shell = self.window.central_stack.currentWidget()
        for name in ("student", "class", "teacher", "employee"):
            if shell is getattr(self.window, f"{name}_workspace"):
                record = shell.current_record()
                return record and (name, record[0])
        return None

    def opened_by(self, act: Callable[[], object]):
        self.dialogs.clear()
        before = self.record_in_front()
        act()
        QApplication.processEvents()
        if self.dialogs:
            assert self.record_in_front() == before, "A detail left the page in front."
            return self.dialogs[0]
        return self.record_in_front()

    def menu_of(self, table, row: int) -> QMenu | None:
        grid = _grid(table)
        self.menu = None
        grid.scrollToItem(_item(grid, row))
        rect = grid.visualItemRect(_item(grid, row))
        grid.customContextMenuRequested.emit(rect.center())
        return self.menu


def _grid(table):
    return table.table if isinstance(table, DataTable) else table


def _item(grid, row: int):
    return grid.item(row) if isinstance(grid, QListWidget) else grid.item(row, 0)


def _key(table, row: int):
    return _item(_grid(table), row).data(Qt.ItemDataRole.UserRole)


def _choose(grid, row: int) -> None:
    grid.setCurrentRow(row) if isinstance(grid, QListWidget) else grid.setCurrentCell(row, 0)


def _double_click(table, row: int) -> None:
    grid = _grid(table)
    _choose(grid, row)
    grid.doubleClicked.emit(grid.model().index(row, 0))


def _enter(table, row: int) -> None:
    grid = _grid(table)
    _choose(grid, row)
    QTest.keyClick(grid, Qt.Key.Key_Return)


def _sort(table: DataTable, key: str, ascending: bool = True) -> None:
    column = [item["key"] for item in table._columns].index(key)
    for _ in range(1 if ascending else 2):
        table.table.horizontalHeader().sectionClicked.emit(column)
    QApplication.processEvents()


def _second_page(table: DataTable) -> None:
    table.next_btn.click()
    QApplication.processEvents()
    assert table.current_page == 2 and table.table.rowCount() > 3


# ----- Every table: the page to open, and the record its rows must lead to -----


def _overview(desktop):
    page = desktop.open_page("student", "overview")
    page.year.setValue(LESSON_MONTH.year)
    page.month.setValue(LESSON_MONTH.month)
    page.search.setText("bulk")
    assert page.table.table.rowCount() > 3
    return page.table


def _profile(desktop, tab: str):
    page = desktop.open_student(desktop.ids.student)
    tabs = page.tab_widget
    tabs.setCurrentIndex(next(n for n in range(tabs.count()) if tabs.tabText(n) == tab))
    QApplication.processEvents()
    return page


def _attendance(desktop):
    table = _profile(desktop, "Điểm danh").attendance_widget.data_table
    _sort(table, "date")
    _second_page(table)
    return table


def _tuition(desktop):
    table = _profile(desktop, "Học phí").financial_tab.detail_data_table
    _sort(table, "class", ascending=False)
    _second_page(table)
    return table


def _payments(desktop):
    table = _profile(desktop, "Học phí").financial_tab.payment_table
    _sort(table, "amount", ascending=False)
    _second_page(table)
    return table


def _outstanding(desktop):
    page = desktop.open_finance("outstanding", TODAY)
    page.search_bar.setText("Student Main")
    page._search_debounce.stop()
    page._filters_changed()
    _sort(page.data_table, "class_name")
    _second_page(page.data_table)
    return page.data_table


def _income(desktop):
    page = desktop.open_finance("income", desktop.ids.lesson_day)
    page.method_combo.setCurrentIndex(max(page.method_combo.findData("CASH"), 0))
    _sort(page.data_table, "amount")
    _second_page(page.data_table)
    return page.data_table


def _transfers(desktop):
    page = desktop.open_finance("wallet_transfer", desktop.ids.lesson_day)
    _sort(page.data_table, "amount")
    _second_page(page.data_table)
    return page.data_table


def _diagnostics(desktop):
    page = desktop.open_finance("diagnostics")
    page.rule_combo.setCurrentText("D01")
    _second_page(page.data_table)
    return page.data_table


def _shown_dialog(desktop, dialog):
    desktop.open_dialogs = [*getattr(desktop, "open_dialogs", []), dialog]
    dialog.show()
    QApplication.processEvents()
    return dialog


def _tuition_dialog(desktop):
    page = desktop.open_finance("outstanding", TODAY)
    detail = desktop.window._tuition_detail_service.get_detail(desktop.ids.enrollment)
    return _shown_dialog(desktop, TuitionDetailDialog(detail, page, can_open_student=True))


def _tuition_sessions(desktop):
    return _brought_to_front(_tuition_dialog(desktop).session_table)


def _tuition_payments(desktop):
    return _brought_to_front(_tuition_dialog(desktop).payment_table)


def _brought_to_front(table):
    [tabs] = table.window().findChildren(QTabWidget)
    tabs.setCurrentIndex(
        next(n for n in range(tabs.count()) if tabs.widget(n).isAncestorOf(table)))
    return table


def _all_payments(desktop):
    page = desktop.open_finance("outstanding", TODAY)
    dialog = _shown_dialog(desktop, StudentPaymentsDialog(
        desktop.window._income_service, desktop.ids.student, "Student Main", page))
    _sort(dialog.data_table, "amount")
    _second_page(dialog.data_table)
    return dialog.data_table


def _by_name(model, column, value):
    return lambda db: db.query(model.id).filter(getattr(model, column) == value).scalar()


def _cell(table, row: int, column: int) -> str:
    return _grid(table).item(row, column).text()


def _amount(text: str) -> Decimal:
    """``1,200,000.00 VND`` of the pages of before, and ``Nợ 1.200.000`` of the new ones."""
    return Decimal(re.sub(r"\D", "", re.sub(r"\.00\b(?!\d)", "", text)))


@dataclass(frozen=True)
class Case:
    open: Callable
    # What the text of the row stands for, looked up in the database.
    expected: Callable
    menu: tuple[str, ...]
    row: int = 2


def _attendance_target(db, table, row):
    title = _cell(table, row, 2).split(" · ", 1)[1]
    return "SessionDetailDialog", _by_name(Session, "title", title)(db)


def _enrollment_target(name_column):
    def find(db, table, row):
        class_id = _by_name(Class, "name", _cell(table, row, name_column))(db)
        return "TuitionDetailDialog", db.query(Enrollment.id).filter_by(
            class_id=class_id, status="ACTIVE").order_by(Enrollment.id).first()[0]
    return find


def _income_target(amount_column):
    def find(db, table, row):
        amount = _amount(_cell(table, row, amount_column))
        return "IncomeDetailDialog", db.query(Income.id).filter_by(amount=amount).one()[0]
    return find


def _column(key):
    """The column of a DataTable by its key."""
    return lambda table: [item["key"] for item in table._columns].index(key)


CASES = {
    "student overview": Case(
        _overview,
        lambda db, table, row: (
            "student", _by_name(Student, "student_code", _cell(table, row, 1))(db)),
        ("Mở học sinh", "Xem học phí"),
    ),
    "profile attendance": Case(_attendance, _attendance_target, ("Xem buổi học", "Mở lớp")),
    "profile tuition": Case(_tuition, _enrollment_target(0), ("Xem chi tiết học phí", "Mở lớp")),
    "profile payments": Case(_payments, _income_target(3), ("Xem khoản thu", "Chứng từ…")),
    "outstanding": Case(
        _outstanding,
        lambda db, table, row: _enrollment_target(_column("class_name")(table))(db, table, row),
        ("Xem chi tiết học phí", "Ghi thu học phí", "Mở học sinh", "Mở lớp",
         "Các khoản đã thu của em này"),
    ),
    "income": Case(
        _income,
        lambda db, table, row: _income_target(_column("amount")(table))(db, table, row),
        ("Xem", "Chứng từ…", "Chi tiết học phí", "Mở học sinh", "Mở lớp"),
    ),
    "wallet transfers": Case(
        _transfers, lambda db, table, row: ("WalletTransferDetailDialog", "Chi tiết chuyển ví"),
        ("Xem chi tiết", "Hủy…"),
    ),
    "tuition detail sessions": Case(
        _tuition_sessions,
        lambda db, table, row: (
            "SessionDetailDialog", db.query(Session.id).join(Class).filter(
                Class.name == "CLS001", Session.session_number == int(_cell(table, row, 0))
            ).scalar()),
        ("Xem buổi học",),
    ),
    "tuition detail payments": Case(
        _tuition_payments, lambda db, table, row: (
            "IncomeDetailDialog", db.query(Income.id).join(
                Enrollment, Income.enrollment_id == Enrollment.id
            ).join(Class, Enrollment.class_id == Class.id).filter(Class.name == "CLS001").scalar()),
        ("Xem khoản thu", "Chứng từ…"), row=0,
    ),
    "all payments of a student": Case(
        _all_payments,
        lambda db, table, row: _income_target(_column("amount")(table))(db, table, row),
        ("Xem khoản thu", "Chứng từ…"),
    ),
}


@pytest.fixture
def filled(desktop, monkeypatch):
    opened: list = []

    def open_as(username: str):
        window = desktop(username)
        _fill(window)
        opened.append(window)
        return window, _Watch(window, monkeypatch)

    yield open_as
    for window in opened:
        for dialog in getattr(window, "open_dialogs", []):
            dialog.close()


@pytest.mark.parametrize("name", CASES)
def test_double_click_enter_and_the_first_entry_open_the_record_of_the_row(filled, name) -> None:
    case = CASES[name]
    desktop, watch = filled("admin")
    for act in (
        lambda table: _double_click(table, case.row),
        lambda table: _enter(table, case.row),
        lambda table: watch.menu_of(table, case.row).actions()[0].trigger(),
    ):
        table = case.open(desktop)
        with desktop.factory() as db:
            expected = case.expected(db, table, case.row)
        assert expected[1] is not None
        assert watch.opened_by(lambda: act(table)) == expected
    assert desktop.messages == []


@pytest.mark.parametrize("name", CASES)
def test_the_menu_names_what_the_row_offers_and_the_first_is_bold(filled, name) -> None:
    case = CASES[name]
    desktop, watch = filled("admin")
    menu = watch.menu_of(case.open(desktop), case.row)
    entries = [action for action in menu.actions() if not action.isSeparator()]
    texts = [action.text() for action in entries]
    assert tuple(texts[:len(case.menu)]) == case.menu
    assert menu.defaultAction() is entries[0]
    assert [action.font().bold() for action in entries] == [True] + [False] * (len(entries) - 1)


def test_the_diagnostics_show_the_text_of_the_row_and_lead_to_its_records(filled) -> None:
    desktop, watch = filled("admin")
    page = desktop.finance.diagnostics_page

    def details(act) -> str:
        table = _diagnostics(desktop)
        page.detail_label.setText("")
        act(table)
        assert page._detail_of == page._key(page._findings[4])
        assert page._income_id(page._findings[4]) == _cell(table, 4, 1)
        return page.detail_label.text().split("Chạy lúc (UTC)")[0]

    first = details(lambda table: _double_click(table, 4))
    assert first and first == details(lambda table: _enter(table, 4))
    assert first == details(lambda table: watch.menu_of(table, 4).actions()[0].trigger())

    table = _diagnostics(desktop)
    menu = {action.text(): action for action in watch.menu_of(table, 4).actions()}
    assert list(menu) == ["Xem chi tiết", "Mở khoản thu", "Mở học sinh", "Mở lớp"]
    income_id = int(_cell(table, 4, 1))
    assert watch.opened_by(menu["Mở khoản thu"].trigger) == ("IncomeDetailDialog", income_id)
    assert watch.opened_by(menu["Mở học sinh"].trigger) == ("student", desktop.ids.student)


def test_a_lesson_and_a_transfer_are_only_shown(filled, monkeypatch) -> None:
    desktop, watch = filled("admin")
    seen = []
    monkeypatch.setitem(OF_DIALOG, "SessionDetailDialog", lambda dialog: seen.append(
        [dialog.save_btn.isHidden(), dialog.title_edit.isEnabled(), dialog.attendance_widget.may_edit()]))
    monkeypatch.setitem(OF_DIALOG, "WalletTransferDetailDialog", lambda dialog: seen.append(
        [button.text() for button in dialog.findChildren(QPushButton)]))
    with desktop.factory() as db:
        active = db.query(WalletTransfer).filter_by(status="ACTIVE").count()
    _double_click(_attendance(desktop), 1)
    _double_click(_transfers(desktop), 1)
    assert seen[0] == [True, False, False]
    assert len(seen[1]) == 1 and "Hủy" not in seen[1][0]
    with desktop.factory() as db:
        assert db.query(WalletTransfer).filter_by(status="ACTIVE").count() == active


# ----- Other parts of the app, and back -----


def _look(desktop, table) -> dict:
    window = desktop.window
    shell = window.central_stack.currentWidget()
    grid = _grid(table)
    return {
        "page": shell.content_stack.currentWidget(),
        "menu": window.global_sidebar.active_item(),
        "nav": shell.nav.active_page(),
        "number": table.current_page,
        "rows": [_key(table, row) for row in range(grid.rowCount())],
        "selected": sorted({index.row() for index in grid.selectedIndexes()}),
        "sort": (table._sort_column, table._sort_ascending),
    }


@pytest.mark.parametrize("entry", ("Mở học sinh", "Mở lớp"))
@pytest.mark.parametrize("origin", ("outstanding", "income", "student overview", "diagnostics"))
def test_back_returns_to_the_same_row_of_the_page_it_was_opened_from(
    filled, origin, entry
) -> None:
    desktop, watch = filled("admin")
    if origin == "student overview":
        table = _overview(desktop)
        table.parent().search.setText("Main")
        row = 0
        if entry == "Mở lớp":
            entry = "Mở lớp Many 03"
    else:
        table = {"outstanding": _outstanding, "income": _income, "diagnostics": _diagnostics}[
            origin](desktop)
        row = 3
    _grid(table).selectRow(row)
    before = _look(desktop, table)
    menu = {action.text(): action for action in watch.menu_of(table, row).actions()}
    kind, _id = watch.opened_by(menu[entry].trigger)
    assert kind == ("student" if entry == "Mở học sinh" else "class")
    assert desktop.window.global_sidebar.active_item() == kind

    getattr(desktop, "student" if kind == "student" else "class_").detail_page.back_clicked.emit()
    QApplication.processEvents()
    assert _look(desktop, table) == before
    assert desktop.messages == []


def test_back_goes_step_by_step_and_keeps_the_tab(filled) -> None:
    desktop, watch = filled("admin")
    table = _income(desktop)
    menu = {action.text(): action for action in watch.menu_of(table, 2).actions()}
    menu["Mở học sinh"].trigger()
    page = desktop.student.detail_page
    page.tab_widget.setCurrentWidget(page.attendance_widget)
    attendance = page.attendance_widget.data_table
    _sort(attendance, "date")
    _second_page(attendance)
    before = _look(desktop, attendance)
    menu = {action.text(): action for action in watch.menu_of(attendance, 1).actions()}
    menu["Mở lớp"].trigger()
    class_id = desktop.class_.current_record()[0]
    desktop.window.records.open_student(desktop.ids.student)

    desktop.student.detail_page.back_clicked.emit()
    assert watch.record_in_front() == ("class", class_id)
    desktop.class_.detail_page.back_clicked.emit()
    QApplication.processEvents()
    assert watch.record_in_front() == ("student", desktop.ids.student)
    assert page.tab_widget.currentWidget() is page.attendance_widget
    after = _look(desktop, attendance)
    assert {**after, "selected": None} == {**before, "selected": None}
    desktop.student.detail_page.back_clicked.emit()
    assert desktop.window.central_stack.currentWidget() is desktop.finance
    assert _look(desktop, table)["number"] == 2


def test_the_menu_on_the_left_forgets_the_way_back(filled) -> None:
    desktop, watch = filled("admin")
    table = _outstanding(desktop)
    menu = {action.text(): action for action in watch.menu_of(table, 1).actions()}
    menu["Mở học sinh"].trigger()
    desktop.window._on_workspace_selected("class")
    desktop.window._on_workspace_selected("student")
    desktop.student.show_student(desktop.ids.student)
    desktop.student.detail_page.back_clicked.emit()
    assert desktop.window.central_stack.currentWidget() is desktop.student
    assert desktop.student.content_stack.currentWidget() is not desktop.student.detail_page


def test_tuition_of_a_student_opens_on_the_finance_tab(filled) -> None:
    desktop, watch = filled("admin")
    menu = {action.text(): action for action in watch.menu_of(_overview(desktop), 2).actions()}
    menu["Xem học phí"].trigger()
    page = desktop.student.detail_page
    assert page.tab_widget.currentWidget() is page.finance_scroll_tab


def test_the_enrollment_cards_open_their_class(filled) -> None:
    desktop, watch = filled("admin")
    widget = _profile(desktop, "Lớp và hợp đồng").enrollment_widget
    with desktop.factory() as db:
        assert widget.table.rowCount() == db.query(Enrollment).filter_by(
            student_id=desktop.ids.student).count()
    for row in reversed(range(widget.table.rowCount())):
        widget.table.selectRow(row)
        QApplication.processEvents()
        (button,) = [b for b in widget.findChildren(QPushButton)
                     if b.text() == "Mở lớp" and b.isVisible()]
    kind, class_id = watch.opened_by(button.click)
    with desktop.factory() as db:
        assert kind == "class" and db.query(Enrollment).filter_by(
            student_id=desktop.ids.student, class_id=class_id, status="ACTIVE").count() == 1


# ----- Roles -----

SEEN_BY = {  # A role that is not named does not reach the table at all.
    "student overview": {
        "admin": ("Mở học sinh", "Xem học phí"), "manager": ("Mở học sinh", "Xem học phí"),
        "teacher": ("Mở học sinh",), "reception": ("Mở học sinh",),
    },
    "profile attendance": {
        "admin": ("Xem buổi học", "Mở lớp"), "manager": ("Xem buổi học", "Mở lớp"),
        "teacher": ("Xem buổi học", "Mở lớp"), "reception": ("Mở lớp",),
    },
    "profile tuition": dict.fromkeys(("admin", "manager"), ("Xem chi tiết học phí", "Mở lớp")),
    "profile payments": dict.fromkeys(("admin", "manager"), ("Xem khoản thu", "Chứng từ…")),
    "outstanding": {
        **dict.fromkeys(("admin", "manager"), CASES["outstanding"].menu),
        "finance": (
            "Xem chi tiết học phí", "Ghi thu học phí", "Các khoản đã thu của em này"),
    },
    "income": {
        **dict.fromkeys(("admin", "manager"), CASES["income"].menu),
        "finance": ("Xem", "Chứng từ…", "Chi tiết học phí"),
    },
    "tuition detail sessions": dict.fromkeys(("admin", "manager"), ("Xem buổi học",)),
    "tuition detail payments": dict.fromkeys(
        ("admin", "manager", "finance"), ("Xem khoản thu", "Chứng từ…")),
    "all payments of a student": dict.fromkeys(
        ("admin", "manager", "finance"), ("Xem khoản thu", "Chứng từ…")),
}


@pytest.mark.parametrize("role", ROLES)
def test_no_entry_leads_to_a_refused_page(filled, role, monkeypatch) -> None:
    desktop, watch = filled(role)
    refused = []
    send = desktop.transport.request

    def request(method, path, **kwargs):
        response = send(method, path, **kwargs)
        call = kwargs.get("json")
        # The seeded student has no picture in the folder of the files: 404 without a call.
        if response.status_code in (401, 403) or (call and response.status_code >= 400):
            refused.append((call, response.status_code))
        return response

    monkeypatch.setattr(desktop.transport, "request", request)
    changes = {"Hủy…", "Sửa", "Sửa…", "Hủy khoản thu…", "Xóa khỏi danh sách…"}
    for name, roles in SEEN_BY.items():
        if role not in roles:
            continue
        case = CASES[name]
        menu = watch.menu_of(case.open(desktop), case.row)
        offered = [a.text() for a in menu.actions() if not a.isSeparator()]
        offered = tuple(
            text for text in offered if text not in changes and not text.startswith("Mở lớp "))
        assert offered == roles[role], name
        for text in offered:
            if text == "Ghi thu học phí":
                continue  # opens an empty form, no record
            menu = watch.menu_of(case.open(desktop), case.row)
            action = next(a for a in menu.actions() if a.text() == text)
            assert watch.opened_by(action.trigger) is not None, (name, text)
            assert not getattr(desktop.window.central_stack.currentWidget(), "message", "")
    if role == "finance":
        # Nothing to show for a lesson, so nothing happens and no empty menu opens.
        table = _tuition_sessions(desktop)
        assert watch.menu_of(table, 1) is None
        _double_click(table, 1)
        _enter(table, 1)
        assert watch.dialogs == [] or watch.dialogs[0][0] != "SessionDetailDialog"
    assert refused == [] and desktop.messages == []


# ----- Somebody else changes the data meanwhile -----


def test_a_record_that_is_gone_is_told_clearly(filled) -> None:
    desktop, watch = filled("admin")
    lesson = _attendance(desktop)
    with desktop.factory.begin() as db:
        _dialog, session_id = _attendance_target(db, lesson, 2)
        db.query(Attendance).filter_by(session_id=session_id).delete()
        db.query(Session).filter_by(id=session_id).delete()
    _double_click(lesson, 2)
    assert [title for title, _text in desktop.messages] == ["Không mở được buổi học"]
    assert "không còn trong dữ liệu" in desktop.messages.pop()[1] and watch.dialogs == []

    payments = _payments(desktop)
    tuition = _profile(desktop, "Học phí").financial_tab.detail_data_table
    with desktop.factory.begin() as db:
        db.query(Income).filter_by(id=_key(payments, 1)).delete()
        gone = _key(tuition, 1)
        db.query(Income).filter_by(enrollment_id=gone).delete()
        db.query(Enrollment).filter_by(id=gone).delete()
    _double_click(payments, 1)
    assert [title for title, _text in desktop.messages] == ["Không mở được khoản thu"]
    desktop.messages.clear()
    _double_click(tuition, 1)
    assert [title for title, _text in desktop.messages] == ["Không mở được chi tiết học phí"]


def test_a_class_that_is_gone_is_told_and_an_archived_one_opens(filled) -> None:
    desktop, watch = filled("admin")
    table = _income(desktop)
    menu = {action.text(): action for action in watch.menu_of(table, 2).actions()}
    with desktop.factory.begin() as db:
        class_id = db.get(Income, _key(table, 2)).class_id
        db.get(Class, class_id).deleted_at = desktop.ids.lesson_day
    menu["Mở lớp"].trigger()
    page = desktop.class_.detail_page
    assert page.overview_tab.isVisible() and page._archived_read_only

    desktop.window.records.open_class(999_999)
    assert not page.overview_tab.isVisible() and page.not_loaded_state.isVisible()
    assert "không còn trong dữ liệu" in page.not_loaded_state.title_label.text()
    page.back_clicked.emit()
    assert page.overview_tab.isVisible() and not page.not_loaded_state.isVisible()
    page.back_clicked.emit()
    assert desktop.window.central_stack.currentWidget() is desktop.finance
    desktop.window.records.open_student(999_999)
    assert desktop.student.detail_page._error_state.isVisible()
    assert desktop.messages == []


@pytest.mark.parametrize("name", (
    "student overview", "profile attendance", "profile tuition", "profile payments",
    "outstanding", "income", "wallet transfers",
))
def test_the_automatic_refresh_keeps_the_row_the_order_and_an_open_detail(
    filled, monkeypatch, name
) -> None:
    monkeypatch.setattr(auto_refresh, "SECONDS_BETWEEN", 0.0)
    desktop, _watch = filled("admin")
    table = CASES[name].open(desktop)
    reads = []
    reload = desktop.window.reload_current_page
    monkeypatch.setattr(desktop.window, "reload_current_page", lambda: (reads.append(1), reload()))
    _grid(table).selectRow(3)
    before, key = _look(desktop, table), _key(table, 3)

    detail = QDialog(desktop.window)
    detail.show()
    desktop.window._event_bus.publish(ServerDataChanged(frozenset(DataArea)))
    QTest.qWait(400)
    assert reads == [] and detail.isVisible()
    detail.close()
    for _ in range(150):
        if reads:
            break
        QTest.qWait(20)
    QTest.qWait(50)
    assert reads and _look(desktop, table) == before and _key(table, 3) == key


# ----- BUG-032: the arrows of the profile tables order the values, not the texts -----


def test_the_columns_of_the_profile_tables_sort(filled) -> None:
    desktop, _watch = filled("admin")
    payments = _payments(desktop)
    shown = [_amount(_cell(payments, row, 3)) for row in range(payments.table.rowCount())]
    payments.prev_btn.click()
    first = [_amount(_cell(payments, row, 3)) for row in range(payments.table.rowCount())]
    assert first + shown == sorted(first + shown, reverse=True) and first[0] == 520_000

    attendance = _attendance(desktop)
    days = [_cell(attendance, row, 0).split("/")[::-1] for row in range(attendance.table.rowCount())]
    assert days == sorted(days)
    for table, columns in (
        (attendance, ("date", "class", "status")),
        (_tuition(desktop), ("class", "expected", "paid", "outstanding", "status")),
        (_payments(desktop), ("date", "class", "type", "amount", "method", "received_by")),
    ):
        assert tuple(c["key"] for c in table._columns if c.get("sortable")) == columns
        table._sort_column = None
        for key in columns:
            _sort(table, key)
            up = [row["_id"] for row in table._data]
            values = [row.get("_sort", {}).get(key, row[key]) for row in table._data]
            filled_values = [value for value in values if value is not None]
            assert values[:len(filled_values)] == filled_values
            if not isinstance(filled_values[0] if filled_values else "", str):
                assert filled_values == sorted(filled_values)
            _sort(table, key)
            assert sorted(up) == sorted(row["_id"] for row in table._data)
