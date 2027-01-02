"""BUG-021: a click on a heading sorts the whole list, and actions still reach the row shown."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QMenu

from centermanager.core.current_user import CurrentUserContext
from centermanager.models.role import RoleDefinitions
from centermanager.ui.admin_workspace import role_list_page, user_list_page
from centermanager.ui.employee_workspace.employee_list_page import EmployeeListPage
from centermanager.ui.shared.sorting import sorted_records
from centermanager.ui.view_state import ViewState

RECORDS = 45
WRITING = SimpleNamespace(is_initialized=lambda: True, is_writing=lambda: True)
NOTIFY = SimpleNamespace(notify=lambda *_args: None)


@pytest.mark.parametrize("values, ascending", [
    (["b", None, "A", "", "c", "B "], ["A", "b", "B ", "c", None, ""]),
    ([10, 9, None, 100, 0], [0, 9, 10, 100, None]),
    ([date(2026, 2, 1), None, date(2025, 12, 31)], [date(2025, 12, 31), date(2026, 2, 1), None]),
])
def test_order_of_values(values, ascending) -> None:
    empty = [value for value in ascending if value in (None, "")]
    filled = ascending[:len(ascending) - len(empty)]
    assert sorted_records(values, lambda value: value, True) == ascending
    descending = sorted_records(values, lambda value: value, False)
    assert descending[len(filled):] == empty  # last in this order as well
    assert [str(v).strip().lower() for v in descending[:len(filled)]] == [
        str(v).strip().lower() for v in reversed(filled)]


def _mix(n: int) -> int:
    return n * 37 % RECORDS


def _word(n: int, stem: str) -> str:
    """Capitals change from one record to the next."""
    word = f"{stem} {_mix(n):02d}"
    return word.upper() if n % 2 else word.lower()


def _day(n: int):
    """As text, 01/12/2025 would come before 31/01/2025."""
    return None if n % 9 == 0 else date(2025, 1, 1) + timedelta(days=_mix(n) * 17)


def _user(n: int):
    day = _day(n)
    return SimpleNamespace(
        id=1000 + n, username=_word(n, "user"), full_name=_word(n * 2, "name"), email=None,
        role=SimpleNamespace(name=f"key{n % 4}", display_name=_word(n % 4, "role")) if n % 5 else None, role_id=n % 4,
        is_active=n % 2 == 0, is_locked=n % 10 == 5, force_password_change=n % 3 == 0,
        last_login=day and datetime(day.year, day.month, day.day, n % 24),
    )


def _role(n: int):
    return SimpleNamespace(
        id=1000 + n, name=_word(n, "key"), display_name=_word(n * 2, "role"),
        description=None if n % 9 == 0 else _word(n, "about"), permissions=[None] * _mix(n),
        users=[None] * (_mix(n) % 13), is_system=n % 4 == 0,
    )


def _employee(n: int):
    return SimpleNamespace(
        id=1000 + n, employee_code=_word(n, "e"), full_name=_word(n * 2, "name"), email=None,
        phone=None if n % 9 == 0 else f"09{_mix(n):08d}", hire_date=_day(n),
        position=None if n % 7 == 0 else _word(n, "job"), department=_word(n % 3, "room"),
        employment_status="ACTIVE" if n % 2 else "INACTIVE",
        user=SimpleNamespace(username=_word(n, "login")) if n % 4 else None,
    )


def _users():
    page = user_list_page.UserListPage(SimpleNamespace(
        get_all_users=lambda: page_records["users"], get_all_roles=list,
        has_permission=lambda _name: True,
    ), WRITING, NOTIFY)
    return page, page.data_table


def _roles():
    page = role_list_page.RoleListPage(
        SimpleNamespace(get_all_roles=lambda: page_records["roles"]), WRITING, NOTIFY)
    return page, page.data_table


def _employees():
    page = EmployeeListPage(
        SimpleNamespace(
            list_visible_employees=lambda: page_records["employees"],
            get_employee=lambda employee_id: SimpleNamespace(id=employee_id),
        ), None, None, None, None, admin_management_service=None,
    )
    return page, page.table


page_records: dict = {}
MAKE = {"users": _user, "roles": _role, "employees": _employee}
OPEN = {"users": _users, "roles": _roles, "employees": _employees}
# For each heading what a record is sorted by, written down apart from the pages.
VALUES = {
    "users": {
        "Họ tên": lambda u: u.full_name.lower(), "Tên đăng nhập": lambda u: u.username.lower(),
        "Vai trò": lambda u: u.role and u.role.display_name.lower(),
        # Bị khóa, Đang dùng, Ngừng dùng
        "Tình trạng": lambda u: 0 if u.is_locked else 1 if u.is_active else 2,
        "Đăng nhập gần nhất": lambda u: u.last_login,
        # Bị khóa, Bình thường, Phải đổi mật khẩu
        "Mật khẩu": lambda u: 0 if u.is_locked else 2 if u.force_password_change else 1,
    },
    "roles": {
        "Vai trò": lambda r: r.display_name.lower(), "Mã vai trò": lambda r: r.name.lower(),
        "Mô tả": lambda r: r.description and r.description.lower(),
        "Số quyền": lambda r: len(r.permissions), "Số tài khoản": lambda r: len(r.users),
        "Loại": lambda r: 0 if r.is_system else 1,  # Có sẵn, Tự tạo
    },
    "employees": {
        "Họ tên": lambda e: e.full_name.lower(), "Mã": lambda e: e.employee_code.lower(),
        "Chức vụ": lambda e: e.position and e.position.lower(),
        "Bộ phận": lambda e: e.department.lower(), "Điện thoại": lambda e: e.phone,
        "Tình trạng": lambda e: e.employment_status.lower(), "Ngày vào làm": lambda e: e.hire_date,
        "Tài khoản": lambda e: e.user and e.user.username.lower(),
    },
}


@pytest.fixture
def open_list(qtbot):
    def build(name: str):
        page_records[name] = [MAKE[name](n) for n in range(RECORDS)]
        page, table = OPEN[name]()
        qtbot.addWidget(page)
        return page, table

    admin = SimpleNamespace(role=SimpleNamespace(name=RoleDefinitions.ADMIN), id=1)
    with CurrentUserContext(admin):
        yield build


def _click(table, heading: str) -> None:
    header = table.table.horizontalHeader()
    header.sectionClicked.emit(next(
        n for n in range(header.count()) if table.table.horizontalHeaderItem(n).text() == heading))


def _keys(table) -> list[int]:
    return [
        table.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        for row in range(table.table.rowCount())
    ]


def _all_keys(table) -> list[int]:
    while table.prev_btn.isEnabled():
        table.prev_btn.click()
    keys = _keys(table)
    while table.next_btn.isEnabled():
        table.next_btn.click()
        keys += _keys(table)
    return keys


def _expected(name: str, heading: str, *, descending: bool = False) -> list[int]:
    value = VALUES[name][heading]
    records = page_records[name]
    filled = sorted(
        (item for item in records if value(item) is not None), key=value, reverse=descending)
    return [item.id for item in filled + [item for item in records if value(item) is None]]


@pytest.mark.parametrize("name", MAKE)
def test_every_heading_with_an_arrow_is_covered(open_list, name) -> None:
    _page, table = open_list(name)
    assert [column["label"] for column in table._columns if column["sortable"]] == [*VALUES[name]]


@pytest.mark.parametrize(
    "name, heading", [(name, heading) for name in VALUES for heading in VALUES[name]])
def test_a_heading_sorts_all_pages_both_ways(open_list, name, heading) -> None:
    _page, table = open_list(name)
    _click(table, heading)
    assert _all_keys(table) == _expected(name, heading)
    assert table.current_page == 3
    _click(table, heading)
    assert _all_keys(table) == _expected(name, heading, descending=True)


@pytest.mark.parametrize("name", MAKE)
def test_filter_and_refresh_keep_the_order(open_list, qtbot, name) -> None:
    page, table = open_list(name)
    page.search_bar.setText("name 1" if name != "roles" else "role 1")
    qtbot.waitUntil(lambda: table.total_rows == 10)
    _click(table, "Họ tên" if name != "roles" else "Vai trò")
    found = set(_all_keys(table))
    order = _expected(name, "Họ tên" if name != "roles" else "Vai trò")
    assert _all_keys(table) == [key for key in order if key in found]
    page.search_bar.setText("")
    qtbot.waitUntil(lambda: table.total_rows == RECORDS)
    assert _all_keys(table) == order
    page_records[name] = page_records[name][::-1][:-1]
    page.refresh()
    assert _all_keys(table) == _expected(name, "Họ tên" if name != "roles" else "Vai trò")


@pytest.mark.parametrize("name", ("users", "roles"))
def test_the_menu_on_page_two_of_a_sorted_list(open_list, monkeypatch, name) -> None:
    page, table = open_list(name)
    reached = []
    module, method, text = {
        "users": (user_list_page, "_show_user_detail", "Xem chi tiết"),
        "roles": (role_list_page, "_show_edit", "Xem hoặc sửa"),
    }[name]
    setattr(page, method, reached.append)

    class Menu(QMenu):
        def exec(self, *_args):
            next(item for item in self.actions() if item.text() == text).trigger()

    monkeypatch.setattr(module, "QMenu", Menu)
    heading = {"users": "Đăng nhập gần nhất", "roles": "Số quyền"}[name]
    _click(table, heading)
    table.next_btn.click()
    table.context_menu_requested.emit(QPoint(), 4)
    assert reached == [_expected(name, heading)[24]] == [_keys(table)[4]]


def test_selection_in_a_sorted_employee_list(open_list) -> None:
    page, table = open_list("employees")
    page.set_write_enabled(True)
    _click(table, "Ngày vào làm")
    order = _expected("employees", "Ngày vào làm")
    table.next_btn.click()
    table.table.selectRow(4)
    assert page._selected_employee_id == order[24]

    # An automatic refresh, after somebody added an employee who comes first.
    page_records["employees"].append(SimpleNamespace(
        **{**vars(_employee(1)), "id": 5000, "hire_date": date(2000, 1, 1)}))
    view = ViewState(page)
    page.refresh()
    view.restore()
    assert table.current_page == 2 and _keys(table)[5] == order[24]
    assert page._selected_employee_id == order[24] and page.delete_action.isEnabled()

    _click(table, "Ngày vào làm")
    assert page._selected_employee_id is None and not page.delete_action.isEnabled()
    opened = []
    page.set_profile_opener(lambda employee: opened.append(employee.id))
    table.next_btn.click()
    table.table.doubleClicked.emit(table.table.model().index(4, 0))
    assert opened == [_expected("employees", "Ngày vào làm", descending=True)[24]]
