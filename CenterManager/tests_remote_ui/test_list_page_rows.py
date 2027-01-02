"""BUG-019: in client-server mode, too, page 2 of a list acts on the record of the row."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

import centermanager.ui.auto_refresh as auto_refresh
from centermanager.core.data_areas import DataArea
from centermanager.events.server_events import ServerDataChanged
from centermanager.models.class_ import Class
from centermanager.models.employee import Employee
from centermanager.models.user import User
from centermanager.ui.admin_workspace import user_list_page
from test_buttons_by_role import _menu


def _key(table, row: int) -> int:
    return table.item(row, 0).data(Qt.ItemDataRole.UserRole)


def _add(window, kind: str, *numbers: int) -> None:
    with window.factory.begin() as db:
        if kind == "classes":
            db.add_all(Class(name=f"0 {n:03d}", course="Zebra", status="ACTIVE") for n in numbers)
        else:
            db.add_all(
                Employee(employee_code=f"0{n:03d}", full_name=f"0 {n:03d}") for n in numbers
            )


@pytest.mark.parametrize("kind", ("classes", "employees"))
def test_the_selected_record_stays_when_page_two_refreshes(desktop, monkeypatch, kind) -> None:
    monkeypatch.setattr(auto_refresh, "SECONDS_BETWEEN", 0.0)
    window = desktop("admin")
    _add(window, kind, *range(100, 150))
    if kind == "classes":
        page, area = window.open_page("class", "classes"), DataArea.CLASSES
        data_table, chosen = page.data_table, lambda: page._selected_ids
    else:
        page, area = window.open_page("employee", "employees"), DataArea.EMPLOYEES
        data_table, chosen = page.table, lambda: [page._selected_employee_id]
    table = data_table.table
    data_table.next_btn.click()
    table.selectRow(5)
    key, total = _key(table, 5), data_table.total_rows
    assert chosen() == [key]

    _add(window, kind, 1)  # Now every record is one row further down.
    window.window._event_bus.publish(ServerDataChanged(frozenset({area})))
    for _ in range(150):
        if data_table.total_rows == total + 1:
            break
        QTest.qWait(20)
    QTest.qWait(50)
    assert data_table.total_rows == total + 1 and data_table.current_page == 2
    assert _key(table, 6) == key
    assert {index.row() for index in table.selectedIndexes()} == {6}
    assert chosen() == [key]


def test_archive_on_page_two_archives_the_class_shown(desktop) -> None:
    window = desktop("admin")
    _add(window, "classes", *range(100, 150))
    page = window.open_page("class", "classes")
    first = _key(page.data_table.table, 3)
    page.data_table.next_btn.click()
    page.data_table.table.selectRow(3)
    key, name = _key(page.data_table.table, 3), page.data_table.table.item(3, 0).text()
    page.bulk_archive_btn.click()
    assert [title for title, _text in window.messages] == ["Lưu trữ lớp"]
    assert f"- {name}\n" in window.messages[0][1]
    with window.factory() as db:
        assert db.get(Class, key).deleted_at is not None
        assert db.get(Class, first).deleted_at is None


def test_deactivate_on_page_two_reaches_the_account_shown(desktop, monkeypatch) -> None:
    window = desktop("admin")
    with window.factory.begin() as db:
        role_id = db.query(User).filter_by(username="teacher").one().role_id
        db.add_all(User(
            username=f"extra{n:03d}", full_name=f"Extra {n:03d}", password_hash="x",
            role_id=role_id, is_active=True,
        ) for n in range(50))
    page = window.open_page("admin", "users")
    first = _key(page.data_table.table, 3)
    page.data_table.next_btn.click()
    table = page.data_table.table
    key, full_name, username = _key(table, 3), table.item(3, 0).text(), table.item(3, 1).text()
    assert key != first and full_name
    _menu(
        monkeypatch, user_list_page,
        lambda: page.data_table.context_menu_requested.emit(QPoint(), 3),
    )["Ngừng dùng tài khoản"].trigger()
    assert window.messages == [
        ("Ngừng dùng tài khoản", f"Ngừng dùng {username} ({full_name})?")]
    with window.factory() as db:
        assert not db.get(User, key).is_active
        assert db.get(User, first).is_active
