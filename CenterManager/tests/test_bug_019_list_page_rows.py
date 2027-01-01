"""BUG-019: on every page of a list an action reaches the record that is shown in the row."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QItemSelectionModel, QPoint, Qt
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import centermanager.models  # noqa: F401
from centermanager.core.current_user import CurrentUserContext
from centermanager.database.base import Base
from centermanager.database.seed import seed_roles_and_permissions
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.role import RoleDefinitions
from centermanager.models.student import Student
from centermanager.services.class_service import ClassService
from centermanager.services.permission_service import PermissionService
from centermanager.ui.admin_workspace import role_list_page, user_list_page
from centermanager.ui.class_workspace import class_list_page
from centermanager.ui.employee_workspace.employee_list_page import EmployeeListPage
from centermanager.ui.finance_workspace.finance_dashboard_page import FinanceDashboardPage

RECORDS = 90
NOTIFY = SimpleNamespace(notify=lambda *_args: None)
WRITING = SimpleNamespace(
    is_initialized=lambda: True, is_writing=lambda: True, ensure_write=lambda: True,
)


def _label(n: int) -> str:
    """Not in the order of the ids; every third one is found with ``Zebra``."""
    return f"{'Zebra' if n % 3 == 0 else 'Horse'} {n * 37 % RECORDS:02d}"


def _class(n: int):
    return SimpleNamespace(
        id=1000 + n, name=_label(n), course="Python", teachers=[], student_count=0,
        start_date=None, end_date=None, status="ACTIVE" if n % 2 else "INACTIVE",
        deleted_at=date(2026, 1, 1) if n % 10 == 5 else None,
    )


def _user(n: int):
    return SimpleNamespace(
        id=1000 + n, username=f"user{n:02d}", full_name=_label(n), email=None, role=None,
        role_id=None, is_active=n % 2 == 0, is_locked=n % 10 == 5, last_login=None,
        force_password_change=False,
    )


def _role(n: int):
    return SimpleNamespace(
        id=1000 + n, name=f"role{n:02d}", display_name=_label(n), description="",
        permissions=[], users=[], is_system=False,
    )


def _employee(n: int):
    return SimpleNamespace(
        id=1000 + n, employee_code=f"E{n:02d}", full_name=_label(n), phone=None, email=None,
        position=None, department=None, hire_date=None, user=None,
        employment_status="ACTIVE" if n % 2 else "INACTIVE",
    )


class _List:
    """One list page with 90 records; ``reached`` collects the ids its actions work on."""

    def __init__(self, page, table) -> None:
        self.page, self.table, self.reached = page, table, []

    def record(self, *methods: str) -> None:
        for method in methods:
            setattr(self.page, method, lambda target, *_rest: self.reached.append(
                getattr(target, "id", target)
            ))

    def key(self, row: int) -> int:
        return self.table.table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def select(self, *rows: int) -> None:
        view = self.table.table
        view.clearSelection()
        for row in rows:
            view.selectionModel().select(
                view.model().index(row, 0),
                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
            )

    def double_click(self, row: int) -> None:
        self.table.table.doubleClicked.emit(self.table.table.model().index(row, 0))


def _classes(_monkeypatch) -> _List:
    page = class_list_page.ClassListPage(
        SimpleNamespace(
            list_classes=lambda **_kwargs: [_class(n) for n in range(RECORDS)],
            get_contract_alerts=lambda _ids: {},
        ),
        None, None, WRITING, NOTIFY,
    )
    page.search_bar.set_filter_value("status", "")
    listing = _List(page, page.data_table)
    listing.record("_edit_class", "_archive_class", "_restore_class")
    page.class_selected.connect(listing.reached.append)
    listing.chosen = lambda: page._selected_ids
    listing.filter = lambda: page.search_bar.set_filter_value("status", "Active")
    return listing


def _users(_monkeypatch) -> _List:
    page = user_list_page.UserListPage(SimpleNamespace(
        get_all_users=lambda: [_user(n) for n in range(RECORDS)], get_all_roles=list,
        has_permission=lambda _name: True,
    ), WRITING, NOTIFY)
    listing = _List(page, page.data_table)
    listing.record(
        "_show_user_detail", "_show_edit_dialog", "_reset_password", "_toggle_active",
        "_unlock_user", "_delete_user",
    )
    listing.filter = lambda: page.status_filter.setCurrentIndex(
        page.status_filter.findData("active")
    )
    return listing


def _roles(_monkeypatch) -> _List:
    page = role_list_page.RoleListPage(
        SimpleNamespace(get_all_roles=lambda: [_role(n) for n in range(RECORDS)]), WRITING, NOTIFY,
    )
    listing = _List(page, page.data_table)
    listing.record("_show_edit", "_delete")
    return listing


def _employees(monkeypatch) -> _List:
    deleted = []
    page = EmployeeListPage(
        SimpleNamespace(
            list_visible_employees=lambda: [_employee(n) for n in range(RECORDS)],
            get_employee=lambda employee_id: SimpleNamespace(id=employee_id),
        ), None, None, None, None,
        admin_management_service=SimpleNamespace(
            delete_employee=lambda employee_id, reason: deleted.append(employee_id)
        ),
    )
    listing = _List(page, page.table)
    page.set_profile_opener(lambda employee: listing.reached.append(employee.id))
    page.set_write_enabled(True)
    listing.deleted = deleted
    listing.chosen = lambda: [page._selected_employee_id] * (page._selected_employee_id is not None)
    listing.filter = lambda: page.search_bar.set_filter_value("status", "Active")
    return listing


LISTS = {"classes": _classes, "users": _users, "roles": _roles, "employees": _employees}
MODULES = {"classes": class_list_page, "users": user_list_page, "roles": role_list_page}


@pytest.fixture
def open_list(qtbot, monkeypatch):
    admin = SimpleNamespace(role=SimpleNamespace(name=RoleDefinitions.ADMIN), id=1)

    def build(name: str) -> _List:
        listing = LISTS[name](monkeypatch)
        qtbot.addWidget(listing.page)
        return listing

    with CurrentUserContext(admin):
        yield build


def _second_page(_qtbot, listing) -> None:
    listing.table.next_btn.click()


def _search(qtbot, listing) -> None:
    listing.page.search_bar.setText("Zebra")
    qtbot.waitUntil(lambda: listing.table.total_rows == RECORDS // 3)
    listing.table.next_btn.click()


def _filter(_qtbot, listing) -> None:
    listing.filter()
    assert 20 < listing.table.total_rows < RECORDS
    listing.table.next_btn.click()


def _sort(_qtbot, listing) -> None:
    listing.table.table.horizontalHeader().sectionClicked.emit(0)
    listing.table.table.horizontalHeader().sectionClicked.emit(0)
    listing.table.next_btn.click()


def _page_size(_qtbot, listing) -> None:
    listing.table.next_btn.click()
    listing.table.page_size_combo.setCurrentText("10")
    assert listing.table.current_page == 1
    listing.table.next_btn.click()
    listing.table.next_btn.click()


VIEWS = {
    "page 2": _second_page, "searched": _search, "filtered": _filter,
    "sorted": _sort, "10 rows a page": _page_size,
}


@pytest.fixture
def show(qtbot):
    def go(listing, view: str) -> None:
        VIEWS[view](qtbot, listing)
        assert listing.table.current_page > 1
    return go


def _in_every_view(*names: str):
    """The roles have a search only, no filter."""
    return pytest.mark.parametrize("name, view", [
        (name, view) for name in names for view in VIEWS if (name, view) != ("roles", "filtered")
    ])


@_in_every_view(*LISTS)
def test_double_click_opens_the_record_of_the_row(open_list, show, name, view) -> None:
    listing = open_list(name)
    show(listing, view)
    rows = range(listing.table.table.rowCount())
    for row in rows:
        listing.double_click(row)
    assert listing.reached == [listing.key(row) for row in rows]


@_in_every_view("classes", "employees")
def test_selected_rows_are_the_records_of_the_rows(open_list, show, name, view) -> None:
    listing = open_list(name)
    show(listing, view)
    for row in range(listing.table.table.rowCount()):
        listing.select(row)
        assert listing.chosen() == [listing.key(row)]


@_in_every_view("classes")
def test_several_selected_classes(open_list, show, name, view) -> None:
    listing = open_list(name)
    show(listing, view)
    listing.select(0, 3, 7)
    assert listing.chosen() == [listing.key(row) for row in (0, 3, 7)]


ACTIONS = {
    "classes": {"View Class", "Edit Class", "Archive Class", "Restore Class"},
    "users": {
        "View Details", "Edit", "Reset Password", "Deactivate Account", "Activate Account",
        "Unlock", "Delete Account Permanently",
    },
    "roles": {"View / Edit", "Delete"},
}


@_in_every_view(*MODULES)
def test_every_menu_action_works_on_the_record_of_the_row(
    open_list, show, monkeypatch, name, view,
) -> None:
    listing = open_list(name)
    show(listing, view)
    used = set()

    class Menu(QMenu):
        def exec(self, *_args):
            for action in self.actions():
                if not action.isSeparator():
                    assert action.isEnabled()
                    action.trigger()
                    used.add(action.text())

    monkeypatch.setattr(MODULES[name], "QMenu", Menu)
    for row in range(listing.table.table.rowCount()):
        listing.reached.clear()
        listing.table.context_menu_requested.emit(QPoint(), row)
        assert len(listing.reached) >= 2 and set(listing.reached) == {listing.key(row)}
    # A filter by status leaves only one kind of record.
    assert used == ACTIONS[name] or listing.table.total_rows < RECORDS


@pytest.mark.parametrize("change", ("next page", "previous page", "rows per page"))
@pytest.mark.parametrize("name", ("classes", "employees"))
def test_another_page_starts_without_a_selection(open_list, name, change) -> None:
    listing = open_list(name)
    page, table = listing.page, listing.table
    table.next_btn.click()
    listing.select(2)
    assert listing.chosen()
    if name == "classes":
        assert not page.bulk_bar.isHidden() and page.bulk_count_label.text() == "1 selected"
    else:
        assert page.delete_btn.isEnabled()
    {
        "next page": table.next_btn.click, "previous page": table.prev_btn.click,
        "rows per page": lambda: table.page_size_combo.setCurrentText("50"),
    }[change]()
    assert listing.chosen() == []
    if name == "classes":
        assert page.bulk_bar.isHidden() and page.bulk_count_label.text() == "0 selected"
    else:
        assert not page.delete_btn.isEnabled()


@pytest.fixture
def questions(monkeypatch):
    asked = []
    yes = QMessageBox.StandardButton.Yes
    for kind in ("question", "information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, kind, staticmethod(
            lambda _parent, _title, text, *_rest, kind=kind: asked.append((kind, text)) or yes
        ))
    return asked


def test_delete_on_page_two_removes_the_employee_shown(open_list, questions, monkeypatch) -> None:
    listing = open_list("employees")
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *_args: ("Left", True)))
    listing.table.next_btn.click()
    listing.select(4)
    key, code = listing.key(4), listing.table.table.item(4, 0).text()
    listing.page.delete_btn.click()
    assert listing.deleted == [key]
    assert code in questions[0][1]


@pytest.mark.parametrize("kind", ("income", "expense"))
def test_dashboard_tables_open_the_record_of_the_row(qtbot, kind) -> None:
    page = FinanceDashboardPage(object())
    qtbot.addWidget(page)
    table = getattr(page, f"{kind}_table")
    getattr(page, f"_update_{kind}_table")([
        SimpleNamespace(
            id=1000 + n, payment_date=date(2026, 8, 31), student=None, class_=None,
            income_type="Other", amount=Decimal(n), payment_method="Cash", category="Rent",
            description="", status="Paid",
        ) for n in range(15)
    ])
    opened = []
    getattr(page, f"{kind}_selected").connect(opened.append)
    table.next_btn.click()
    table.table.doubleClicked.emit(table.table.model().index(2, 0))
    assert opened == [1012] == [table.table.item(2, 0).data(Qt.ItemDataRole.UserRole)]


# ----- What the questions say -----

@pytest.mark.parametrize("action, text", (
    (lambda page: page._reset_password(1030), "Reset password for user30 ({name})?"),
    (lambda page: page._toggle_active(1030, False), "Deactivate user30 ({name})?"),
    (lambda page: page._toggle_active(1031, True), "Activate user31 ({name})?"),
))
def test_questions_about_an_account_name_it(qtbot, questions, action, text) -> None:
    changed = []
    page = user_list_page.UserListPage(SimpleNamespace(
        get_all_users=lambda: [_user(n) for n in range(RECORDS)], get_all_roles=list,
        has_permission=lambda _name: True,
        reset_user_password=lambda user_id: changed.append(user_id) or "temporary",
        set_user_active=lambda user_id, _active: changed.append(user_id),
    ), WRITING, NOTIFY)
    qtbot.addWidget(page)
    action(page)
    kind, question = questions[0]
    assert kind == "question"
    assert question.startswith(text.format(name=_label(changed[0] - 1000)))


@pytest.fixture
def center(tmp_path, qtbot, questions):
    """The list on the real service: 45 classes, each with one active student."""
    engine = create_engine(f"sqlite:///{tmp_path / 'center.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        seed_roles_and_permissions(db)
    with factory.begin() as db:
        student = Student(student_code="HS1", full_name="Student", status="ACTIVE")
        classes = [
            Class(name=f"ZZ {n:02d}", course="Python", status="ACTIVE", course_fee=1_000_000,
                  planned_sessions=10, start_date=date.today() - timedelta(days=9))
            for n in range(45)
        ]
        db.add_all([student, *classes])
        db.flush()
        db.add_all(Enrollment(
            student_id=student.id, class_id=item.id, class_name=item.name, course_name="Python",
            status="ACTIVE", start_date=date.today(), agreed_course_fee=Decimal("1000000"),
            planned_sessions=10, unit_fee=Decimal("100000"), enrolled_from_session=1,
            enrolled_until_session=10,
        ) for item in classes)
    permissions = PermissionService(factory)
    with CurrentUserContext(permissions.get_user_by_username("admin")):
        page = class_list_page.ClassListPage(ClassService(factory), None, None, WRITING, NOTIFY)
        qtbot.addWidget(page)

        def changed() -> tuple[set, set]:
            with factory() as db:
                return (
                    {row.name for row in db.query(Class) if row.deleted_at is not None},
                    {row.class_name for row in db.query(Enrollment) if row.status == "WITHDRAWN"},
                )

        yield SimpleNamespace(
            page=page, listing=_List(page, page.data_table), changed=changed, asked=questions,
        )
    engine.dispose()


def test_archive_on_page_two_archives_the_class_shown(center) -> None:
    center.listing.table.next_btn.click()
    center.listing.select(0)
    assert center.listing.table.table.item(0, 0).text() == "ZZ 20"
    center.page.bulk_archive_btn.click()
    # The class in the same place of page 1 is ZZ 00.
    assert center.changed() == ({"ZZ 20"}, {"ZZ 20"})
    assert [kind for kind, _text in center.asked] == ["question"]


def test_archive_from_the_menu_of_page_two(center, monkeypatch) -> None:
    class Menu(QMenu):
        def exec(self, *_args):
            next(item for item in self.actions() if item.text() == "Archive Class").trigger()

    monkeypatch.setattr(class_list_page, "QMenu", Menu)
    center.listing.table.next_btn.click()
    center.listing.table.context_menu_requested.emit(QPoint(), 3)
    assert center.changed() == ({"ZZ 23"}, {"ZZ 23"})


@pytest.mark.parametrize("count, others", ((2, None), (10, None), (11, 1), (14, 4)))
def test_question_before_archiving_names_the_classes(center, count, others) -> None:
    center.listing.table.next_btn.click()
    center.listing.select(*range(count))
    center.page.bulk_archive_btn.click()
    lines = center.asked[0][1].split("\n")
    names = [f"ZZ {n}" for n in range(20, 20 + count)]
    assert lines[0] == f"Archive {count} classes?"
    shown = [f"- {name}" for name in names[:10]] + ([f"và {others} lớp khác"] if others else [])
    assert lines[1:lines.index("")] == shown
    assert center.changed()[0] == set(names)
