"""Issue #93 in client-server mode: parent form, sorted lists, questions and the report."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QInputDialog

import centermanager.ui.auto_refresh as auto_refresh
from centermanager.core.data_areas import DataArea
from centermanager.events.server_events import ServerDataChanged
from centermanager.models.class_ import Class
from centermanager.models.employee import Employee
from centermanager.models.parent import Parent
from centermanager.models.role import Role
from centermanager.models.user import User
from centermanager.ui.admin_workspace import role_list_page, user_list_page
from centermanager.ui.class_workspace import class_list_page
from centermanager.ui.parents.parent_dialog import ParentDialog
from centermanager.ui.workspace_navigation import NavItem
from test_buttons_by_role import _menu

FIELDS = ("relation_type", "phone", "email", "occupation", "address", "notes")


def _until(condition, seconds: float = 10) -> None:
    for _ in range(int(seconds * 100)):
        if condition():
            return
        QTest.qWait(10)
    raise AssertionError("it did not happen")


def _key(table, row: int) -> int:
    return table.item(row, 0).data(Qt.ItemDataRole.UserRole)


def _click(data_table, heading: str) -> None:
    table = data_table.table
    table.horizontalHeader().sectionClicked.emit(next(
        n for n in range(table.columnCount()) if table.horizontalHeaderItem(n).text() == heading))


# --- BUG-016 ---------------------------------------------------------------------------


def test_a_parent_is_stored_as_the_form_shows_it(desktop) -> None:
    window = desktop("admin")
    service = window.open_student(window.ids.student)._parent_service

    def stored(parent_id: int) -> tuple:
        with window.factory() as db:
            return tuple(getattr(db.get(Parent, parent_id), name) for name in FIELDS)

    form = ParentDialog(service, window.ids.student)
    form.name_edit.setText("Bố")
    form.address_edit.setText("5 Trần Phú")
    form.save_btn.click()
    with window.factory() as db:
        added = db.query(Parent).order_by(Parent.id.desc()).first().id
    assert added != window.ids.parent
    assert stored(added) == (None, None, None, None, "5 Trần Phú", None)

    form = ParentDialog(service, window.ids.student, added)
    form.relationship_combo.setCurrentText("Bố")
    for box, text in (
        (form.phone_edit, "0900000001"), (form.email_edit, "bo@example.com"),
        (form.occupation_edit, "Kế toán"), (form.address_edit, "12 Lê Lợi"),
    ):
        box.setText(text)
    form.notes_edit.setPlainText("Gọi buổi tối")
    form.save_btn.click()
    assert stored(added) == (
        "Father", "0900000001", "bo@example.com", "Kế toán", "12 Lê Lợi", "Gọi buổi tối")

    form = ParentDialog(service, window.ids.student, added)
    form.relationship_combo.setCurrentIndex(0)
    for box in (
        form.phone_edit, form.email_edit, form.occupation_edit, form.address_edit, form.notes_edit,
    ):
        box.clear()
    form.save_btn.click()
    assert form.result() == ParentDialog.DialogCode.Accepted
    assert stored(added) == (None,) * 6
    assert window.messages == []


# --- BUG-020 ---------------------------------------------------------------------------


def test_the_question_before_archiving_one_class(desktop, monkeypatch) -> None:
    window = desktop("admin")
    page = window.open_page("class", "classes")
    row = next(n for n, item in enumerate(page._filtered) if item.id == window.ids.class_)
    shown = page._filtered[row]
    _menu(
        monkeypatch, class_list_page,
        lambda: page.data_table.context_menu_requested.emit(QPoint(), row),
    )["Lưu trữ lớp"].trigger()
    (title, text), = window.messages
    assert title == "Lưu trữ lớp" and "\\n" not in text
    assert text.startswith(f"Lưu trữ lớp này?\n- {shown.name} ({shown.course})\n\n")
    with window.factory() as db:
        assert db.get(Class, window.ids.class_).deleted_at is not None


# --- BUG-021 ---------------------------------------------------------------------------


def _add_people(window) -> None:
    """Fifty of each; the order of their dates is neither that of the ids nor of the text."""
    with window.factory.begin() as db:
        role_id = db.query(User).filter_by(username="teacher").one().role_id
        for n in range(50):
            day = date(2020, 1, 1) + timedelta(days=(n * 37 % 50) * 17)
            db.add(User(
                username=f"{'EXTRA' if n % 2 else 'extra'}{n:03d}", full_name=f"Extra {n:03d}",
                password_hash="x", role_id=role_id, is_active=True,
                last_login=datetime(day.year, day.month, day.day, 8),
            ))
            db.add(Employee(employee_code=f"0{n:03d}", full_name=f"0 {n:03d}", hire_date=day))
            db.add(Role(
                name=f"extra_{n:02d}", display_name=f"{'EXTRA' if n % 2 else 'extra'} {n:02d}",
                description=None if n < 3 else f"About {n * 37 % 50:02d}",
            ))


def _newest_first(window, model, column: str) -> list[int]:
    with window.factory() as db:
        rows = [(getattr(row, column), row.id) for row in db.query(model)]
    filled = [row for row in rows if row[0] is not None]
    return [key for _value, key in sorted(filled, key=lambda row: row[0], reverse=True)]


def test_deactivate_on_page_two_of_the_sorted_accounts(desktop, monkeypatch) -> None:
    window = desktop("admin")
    _add_people(window)
    page = window.open_page("admin", "users")
    _click(page.data_table, "Đăng nhập gần nhất")
    _click(page.data_table, "Đăng nhập gần nhất")
    order = _newest_first(window, User, "last_login")
    page.data_table.next_btn.click()
    table = page.data_table.table
    assert [_key(table, row) for row in range(20)] == order[20:40]
    full_name, username = (table.item(3, column).text() for column in (0, 1))
    _menu(
        monkeypatch, user_list_page,
        lambda: page.data_table.context_menu_requested.emit(QPoint(), 3),
    )["Ngừng dùng tài khoản"].trigger()
    assert window.messages[0][1].startswith(f"Ngừng dùng {username} ({full_name})")
    with window.factory() as db:
        assert [row.id for row in db.query(User) if row.username.lower().startswith("extra")
                and not row.is_active] == [order[23]]
    # The list was read again after the change and keeps its order.
    assert [_key(table, row) for row in range(20)] == order[:20]


def test_delete_on_page_two_of_the_sorted_roles(desktop, monkeypatch) -> None:
    window = desktop("admin")
    _add_people(window)
    page = window.open_page("admin", "roles")
    page.search_bar.setText("extra")
    _until(lambda: page.data_table.total_rows == 50)
    _click(page.data_table, "Mô tả")
    with window.factory() as db:
        rows = [row for row in db.query(Role) if row.name.startswith("extra_")]
        order = [row.id for row in sorted(
            rows, key=lambda row: (row.description is None, row.description or "", row.id))]
    page.data_table.next_btn.click()
    _menu(
        monkeypatch, role_list_page,
        lambda: page.data_table.context_menu_requested.emit(QPoint(), 6),
    )["Xóa"].trigger()
    with window.factory() as db:
        left = {row.id for row in db.query(Role) if row.name.startswith("extra_")}
    assert {row for row in order} - left == {order[26]}


def test_a_selected_employee_stays_when_the_sorted_list_refreshes(desktop, monkeypatch) -> None:
    monkeypatch.setattr(auto_refresh, "SECONDS_BETWEEN", 0.0)
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *_args: ("Nhầm", True)))
    window = desktop("admin")
    _add_people(window)
    page = window.open_page("employee", "employees")
    _click(page.table, "Ngày vào làm")
    _click(page.table, "Ngày vào làm")
    order = _newest_first(window, Employee, "hire_date")
    page.table.next_btn.click()
    page.table.table.selectRow(5)
    chosen, total = order[25], page.table.total_rows
    assert page._selected_employee_id == chosen

    with window.factory.begin() as db:  # Somebody adds the newest one: all rows move down.
        db.add(Employee(employee_code="1000", full_name="Newest", hire_date=date(2030, 1, 1)))
    window.window._event_bus.publish(ServerDataChanged(frozenset({DataArea.EMPLOYEES})))
    _until(lambda: page.table.total_rows == total + 1)
    QTest.qWait(50)
    assert page.table.current_page == 2 and _key(page.table.table, 6) == chosen
    assert page._selected_employee_id == chosen
    page.delete_action.trigger()
    with window.factory() as db:
        assert db.get(Employee, chosen) is None
        assert db.query(Employee).filter(Employee.id.in_(order)).count() == len(order) - 1


# --- BUG-015 and BUG-023 -----------------------------------------------------------------


def test_the_menu_names_the_page_of_the_roles(desktop) -> None:
    window = desktop("admin")
    window.open_page("admin", "roles")
    button = next(
        item for item in window.window.admin_workspace.nav._buttons if item._page_id == "roles")
    assert button.text() == button.accessibleName() == "Vai trò và quyền"


def test_the_menu_shows_an_ampersand(qapp) -> None:
    button = NavItem("x", "Roles & Permissions")
    assert button.text() == "Roles && Permissions"  # Qt draws one of them.
    assert button.accessibleName() == "Roles & Permissions"


@pytest.mark.parametrize("role", ("admin", "teacher"))
def test_the_report_of_the_server_names_the_relationship(desktop, role) -> None:
    window = desktop(role)
    report = window.backend.service("StudentReportService").get_student_report_data(
        window.ids.student)
    assert {(item.name, item.relationship) for item in report.parents} == {
        ("Parent Main", "Mother"), ("Parent Second", "Father")}
