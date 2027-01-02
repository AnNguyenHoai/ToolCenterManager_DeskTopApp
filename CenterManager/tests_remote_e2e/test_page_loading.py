"""Issue #142: a page opens at once, reads in the background and shows nothing wrong."""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from PySide6.QtCore import QEvent, QPoint
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QComboBox, QLabel, QLineEdit, QListWidget, QPlainTextEdit,
    QPushButton, QTableWidget, QTextEdit, QWidget,
)
from sqlalchemy import select, update

import centermanager.ui.page_loading as page_loading
from centermanager.client import RemoteBackend
from centermanager.models.parent import Parent
from centermanager.models.student import Student
from centermanager.ui.find_widgets import widgets_in
from centermanager.ui.remote_errors import CONNECTION_LOST_TEXT
from centermanager_server.auth.models import AuthSession
from desktop_app import DesktopApp, until
from test_outages import _expire_access_token
from test_rpc_reads import PASSWORD

AWAY = 0.15
SEARCH = "StudentOverviewService.list_student_page"


def _pages(app: DesktopApp, ids, role: str):
    """Every page of the application with the way to it."""
    window = app.window
    shells = {
        "student": (window.student_workspace, ("dashboard", "students", "overview", "analytics")),
        "class": (
            window.class_workspace, ("dashboard", "overview", "classes", "monthly_attendance")
        ),
        "teacher": (window.teacher_workspace, ("dashboard", "teachers")),
        "finance": (window.finance_workspace, (
            "dashboard", "income", "expense", "wallet_transfer", "outstanding", "settlement",
            "diagnostics",
        )),
        "employee": (window.employee_workspace, (
            ("employees", "registrations", "my_registration") if role == "admin"
            else ("profile", "attendance", "registration", "schedule")
        )),
        "admin": (window.admin_workspace, ("users", "roles", "audit", "settings")),
    }

    def go(workspace: str, page_id: str) -> None:
        window._on_workspace_selected(workspace)
        shells[workspace][0].navigate_to(page_id)

    def tab(name: str) -> None:
        detail = window.student_workspace.detail_page
        detail.tab_widget.setCurrentWidget(getattr(detail, name))

    def profile_tab(name: str) -> None:
        tabs = window.employee_workspace.profile_page.tabs
        tabs.setCurrentIndex(next(n for n in range(tabs.count()) if tabs.tabText(n) == name))

    wanted = ("employee",) if role == "teacher" else tuple(shells)
    for workspace in wanted:
        for page_id in shells[workspace][1]:
            yield f"{workspace}/{page_id}", lambda w=workspace, p=page_id: go(w, p)
        if role == "teacher":
            continue
        if workspace == "student":
            yield "student/profile", lambda: window.student_workspace.show_student(ids.student)
            for name in (
                "enrollment_tab", "finance_scroll_tab", "attendance_widget", "assessment_tab",
                "documents_tab",
            ):
                yield f"student/{name}", lambda n=name: tab(n)
        elif workspace == "class":
            yield "class/detail", lambda: window.class_workspace.show_class(ids.class_)
        elif workspace == "teacher":
            yield "teacher/detail", (
                lambda: window.teacher_workspace._on_teacher_selected(ids.teacher))
        elif workspace == "employee":
            yield "employee/detail", (
                lambda: window.employee_workspace.show_employee(ids.employee))
            for name in ("Lịch làm việc", "Chấm công"):
                yield f"employee/{name}", lambda n=name: profile_tab(n)


def _content(page) -> list[str]:
    """Every text the user can read on a page."""
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    found = []
    for kind, text in (
        (QLabel, lambda item: item.text()), (QPushButton, lambda item: item.text()),
        (QLineEdit, lambda item: item.text()), (QTextEdit, lambda item: item.toPlainText()),
        (QPlainTextEdit, lambda item: item.toPlainText()),
        (QComboBox, lambda item: f"{item.currentText()} of {item.count()}"),
        (QListWidget, lambda item: "\n".join(
            item.item(row).text() for row in range(item.count()))),
        (QTableWidget, lambda item: "\n".join(
            item.item(row, column).text()
            for row in range(item.rowCount()) for column in range(item.columnCount())
            if item.item(row, column) is not None
        )),
    ):
        found += [
            f"{kind.__name__}: {text(item)}" for item in widgets_in(page, kind)
            if not item.isHidden()
        ]
    return sorted(re.sub(r"Chạy lúc \(UTC\): \S+ \S+", "", text) for text in found)


@pytest.fixture
def asked_by_the_window(monkeypatch) -> list[str]:
    """The calls that the GUI thread itself has waited for."""
    import desktop_app

    asked: list[str] = []
    request = desktop_app.CountingTransport.request

    def note(transport, method, path, **kwargs):
        if threading.current_thread() is threading.main_thread():
            asked.append(f"{path} {(kwargs.get('json') or {}).get('method')}")
        return request(transport, method, path, **kwargs)

    monkeypatch.setattr(desktop_app.CountingTransport, "request", note)
    return asked


@pytest.mark.parametrize("batches", (True, False), ids=("batch", "old server"))
@pytest.mark.parametrize("role", ("admin", "teacher"))
def test_read_ahead_a_page_shows_the_same_as_read_directly(
    app, database, asked_by_the_window, monkeypatch, role, batches,
) -> None:
    if not batches:
        read_ahead = RemoteBackend.read_ahead

        def one_by_one(backend):
            reader = read_ahead(backend)
            reader._batch_limit = lambda: 0  # as from a manifest without it
            return reader

        monkeypatch.setattr(RemoteBackend, "read_ahead", one_by_one)

    def work(app) -> None:
        window = app.window
        seen = 0
        for name, open_page in _pages(app, database.ids, role):
            app.start_action()
            asked_by_the_window.clear()
            open_page()
            app.settle()
            assert asked_by_the_window == [], f"{name} does not declare all it reads"
            # get_current_employee travels alone, and what depends on it follows.
            assert app.trips <= (2 if batches else app.attempts), (name, app.transport.sent)
            page = window.visible_page()
            ahead = _content(page)

            with app.reading_directly():
                window.reload_current_page()
                app.settle()
            assert asked_by_the_window, f"{name} was not read directly"
            assert _content(page) == ahead, name
            seen += 1
        assert seen >= (30 if role == "admin" else 4)

    app.run(role, PASSWORD, work)
    assert app.boxes == []


def test_an_unchanged_page_opens_again_without_asking(link, start_other, database) -> None:
    app = DesktopApp(link(round_trip=AWAY).url)
    other = start_other("manager")
    other.wait()

    def work(app) -> None:
        window, ids = app.window, database.ids
        ways = {
            "list": lambda: app.students.navigate_to("students"),
            "dashboard": lambda: app.students.navigate_to("dashboard"),
            "student": lambda: app.students.show_student(ids.student),
            "class": lambda: window.class_workspace.show_class(ids.class_),
            "income": lambda: window.finance_workspace.navigate_to("income"),
        }

        def go(name: str) -> None:
            workspace = {"class": "class", "income": "finance"}.get(name, "student")
            if window.central_stack.currentWidget() is not getattr(
                window, f"{workspace}_workspace"
            ):
                window._on_workspace_selected(workspace)
                app.settle()
            ways[name]()

        for name in ways:
            go(name)
            app.settle()
        until(window._backend.hears_of_changes, 10)
        for name in ways:
            go(name)
            app.settle()
        for name in ("list", "dashboard", "student", "list"):
            app.start_action()
            started = time.perf_counter()
            go(name)
            app.settle()
            assert app.transport.sent == [], name
            assert time.perf_counter() - started < 0.15, name

        # The button asks in any case.
        app.students.list_page.refresh_action.trigger()
        app.settle()
        assert app.transport.sent == [SEARCH]

        # This computer saves something.
        app.students.navigate_to("dashboard")
        app.settle()
        with app.calls_of_the_test():
            window._student_note_service.create_note(
                student_id=ids.student, note_type="General", content="Written here"
            )
        app.start_action()
        app.students.navigate_to("students")
        app.settle()
        assert app.transport.sent == [SEARCH]

        # Another computer does, while this page is not in front.
        app.students.navigate_to("dashboard")
        app.settle()
        heard = dict(window.page_loader._changes)
        other.edits("student")
        until(lambda: window.page_loader._changes != heard, 15)
        app.settle()
        app.start_action()
        app.students.show_student(ids.student)
        app.settle()
        assert app.attempts > 1
        assert any("Renamed by somebody else" in text
                   for text in _content(app.students.detail_page))

    app.run("admin", PASSWORD, work)
    other.closes()
    assert app.boxes == []


@pytest.mark.parametrize("workspace, page_id, name", [
    ("students", "students", "list_page"), ("classes", "classes", "list_page"),
    ("finance", "outstanding", "outstanding_page"),
])
def test_a_word_typed_while_the_page_loads_does_not_stop_the_window(
    link, workspace, page_id, name,
) -> None:
    """N2 of the review of PR #157: it used to ask for the filtered rows by itself."""
    app = DesktopApp(link(round_trip=AWAY).url, real_loop=True)

    def work(app) -> None:
        {"students": app.open_students, "classes": app.open_classes,
         "finance": app.open_finance}[workspace]()
        app.settle()
        shell = app.window.central_stack.currentWidget()
        shell.navigate_to(page_id)
        page = getattr(shell, name)
        assert page_loading.is_loading(page)
        QTest.qWait(int(AWAY * 500))
        words = getattr(page.search_bar, "search_input", page.search_bar)
        words.setText("nobody is called this")
        app.settle()
        assert page.data_table.table.rowCount() == 0
        words.clear()
        until(lambda: page.data_table.table.rowCount() > 0, 5)

    app.run("admin", PASSWORD, work)  # also fails if the window asked by itself
    assert app.boxes == []


def test_five_quick_clicks_end_on_the_last_page(link, database) -> None:
    app = DesktopApp(link(round_trip=AWAY).url)

    def work(app) -> None:
        app.window._on_workspace_selected("class")
        for page_id in ("overview", "classes", "monthly_attendance", "dashboard", "classes"):
            app.classes.navigate_to(page_id)
            QTest.qWait(40)
        page = app.window.visible_page()
        assert page is app.classes.list_page
        app.settle()
        assert page.data_table.table.rowCount() > 0
        assert not page_loading.is_loading(page)
        assert page.add_btn.isEnabled()
        until(lambda: not _readers(), 5)

    app.run("manager", PASSWORD, work)
    assert app.boxes == [] and "Traceback" not in app.log


def _readers() -> list[str]:
    return [item.name for item in threading.enumerate() if item.name.startswith("page-loading")]


def _another_student(database) -> int:
    with database.factory() as db:
        return db.scalar(select(Student.id).where(
            Student.id != database.ids.student, Student.deleted_at.is_(None)
        ).order_by(Student.id))


def _covers(page) -> list[QWidget]:
    return [
        item for item in widgets_in(page, QWidget, "PageLoadingCover")
        if item.isVisible()
    ]


def _on_screen(page) -> list[str]:
    """The labels that can be read at this very moment, those about to be deleted too."""
    if _covers(page):
        return []
    return [label.text() for label in widgets_in(page, QLabel) if label.isVisible()]


def test_no_frame_shows_one_student_under_the_name_of_another(link, database) -> None:
    app = DesktopApp(link(round_trip=AWAY).url)
    with database.factory() as db:
        first = db.get(Student, database.ids.student).full_name
        second = db.get(Student, _another_student(database))
        second_id, second_name = second.id, second.full_name
        parent = db.scalar(select(Parent.name).where(Parent.student_id == database.ids.student))
    assert first != second_name

    def work(app) -> None:
        page = app.open_student(database.ids.student)
        for known in (first, parent):
            assert any(known in text for text in _on_screen(page)), known
        plain = page.grab().toImage()
        app.start_action()
        app.students.show_student(second_id)
        frames = []
        while page_loading.is_loading(page):
            image = page.grab().toImage()
            frames.append(len(_colors(image)))
            # Neither seen nor clicked.
            hit = page.childAt(QPoint(page.width() // 2, page.height() // 2))
            assert hit is not None and hit.objectName() == "PageLoadingCover"
            QApplication.processEvents()
        assert len(frames) > 3
        assert max(frames) < 40 < len(_colors(plain)), "only gray blocks"
        assert min(frames) == 1 and frames[-1] > 1, "the blocks come a little later"
        # Nor in the moments after that, when Qt has yet to remove the old labels.
        for _ in range(20):
            assert not [text for text in _on_screen(page) if first in text or parent in text]
            QApplication.processEvents()
            time.sleep(0.005)
        assert _covers(page) == []
        shown = _content(page)
        assert any(second_name in text for text in shown)
        assert not any(first in text for text in shown)

        # And back, left before it has come: still nothing of the wrong one.
        app.students.show_student(database.ids.student)
        QTest.qWait(50)
        app.open_classes()
        page = app.open_student(second_id)
        assert any(second_name in text for text in _content(page))

    app.run("manager", PASSWORD, work)
    assert app.boxes == []


def _uncovered(app, page) -> None:
    app.settle()
    until(lambda: _covers(page) == [], 3)


@pytest.mark.parametrize("pause_ms", (0, 90))
def test_a_student_tab_left_while_loading_is_there_afterwards(link, database, pause_ms) -> None:
    app = DesktopApp(link(round_trip=AWAY).url)
    student = database.ids.student

    def work(app) -> None:
        ways = (
            lambda: app.students.navigate_to("students"),
            app.open_classes,
            lambda: None,
        )
        page = app.open_student(student)
        for leave in ways:
            page.tab_widget.setCurrentWidget(page.enrollment_tab)
            app.settle()
            page = app.open_student(student)
            # Every tab but the one in front has to be read again.
            page.tab_widget.setCurrentWidget(page.finance_scroll_tab)
            QTest.qWait(pause_ms)
            leave()
            app.open_student(student)
            _uncovered(app, page)
            assert page.tab_widget.currentWidget() is page.finance_scroll_tab
            assert page.finance_scroll_tab not in page._stale_tabs

    app.run("manager", PASSWORD, work)
    assert app.boxes == []


@pytest.mark.parametrize("tab_text", ("Lịch làm việc", "Chấm công"))
def test_an_employee_tab_reloaded_while_loading_is_there_afterwards(
    link, database, tab_text,
) -> None:
    app = DesktopApp(link(round_trip=AWAY).url)

    def work(app) -> None:
        shell = app.window.employee_workspace
        app.window._on_workspace_selected("employee")
        app.settle()
        shell.show_employee(database.ids.employee)
        app.settle()
        page = shell.profile_page
        tabs = page.tabs
        tabs.setCurrentIndex(next(n for n in range(tabs.count()) if tabs.tabText(n) == tab_text))
        QTest.qWait(50)
        assert page_loading.is_loading(page)
        shell.reload_current_page()
        _uncovered(app, page)
        widget = page._schedule_widget if tab_text == "Lịch làm việc" else page._working_time_widget
        assert widget is not None and widget.isVisible()

    app.run("admin", PASSWORD, work)
    assert app.boxes == []


def test_a_tab_left_for_one_student_shows_only_the_next_one(link, database) -> None:
    app = DesktopApp(link(round_trip=AWAY).url)
    with database.factory() as db:
        parent = db.scalar(select(Parent.name).where(Parent.student_id == database.ids.student))
    second_id = _another_student(database)

    def work(app) -> None:
        page = app.open_student(second_id)
        page.tab_widget.setCurrentWidget(page.enrollment_tab)
        app.settle()
        of_second = _content(page.enrollment_tab)
        page = app.open_student(database.ids.student)
        of_first = _content(page.enrollment_tab)
        assert of_first != of_second

        # The assessments of the first student, left at once for the second one.
        page.tab_widget.setCurrentWidget(page.assessment_tab)
        QTest.qWait(50)
        assert page_loading.is_loading(page)
        app.students.show_student(second_id)
        deadline = time.monotonic() + 5
        while page_loading.is_loading(page) or _covers(page):
            assert time.monotonic() < deadline, (
                page_loading.is_loading(page), _covers(page), app.transport.waited_for,
                QApplication.activeModalWidget(), QApplication.activePopupWidget(),
            )
            assert not [text for text in _on_screen(page) if parent in text]
            QApplication.processEvents()
            time.sleep(0.001)  # The slow line to the server is another thread of this process.
        assert not [text for text in _content(page.aside) if parent in text]
        page.tab_widget.setCurrentWidget(page.enrollment_tab)
        _uncovered(app, page)
        assert _content(page.enrollment_tab) == of_second

    app.run("manager", PASSWORD, work)
    assert app.boxes == []


def _colors(image: QImage) -> set[int]:
    return {
        image.pixel(x, y) for x in range(0, image.width(), 3)
        for y in range(0, image.height(), 3)
    }


def test_what_the_user_sees_while_a_page_is_read_again(link) -> None:
    line = link(round_trip=0.4)
    app = DesktopApp(line.url)
    app.waits_after_clicks = False

    def work(app) -> None:
        page = app.open_classes().list_page
        rows = page.data_table.table.rowCount()
        page.data_table.table.selectRow(0)
        page.refresh_action.trigger()
        bars = lambda: widgets_in(page, page_loading.RunningLine)  # noqa: E731
        assert bars() == [] and not page.add_btn.isEnabled()
        QTest.qWait(page_loading.SHOW_WAITING_AFTER_MS + 60)
        assert page_loading.is_loading(page)
        assert [bar.isVisible() for bar in bars()] == [True]
        assert page.data_table.table.rowCount() == rows, "the content stays"
        app.settle()
        QTest.qWait(200)
        assert bars() == [] and page.add_btn.isEnabled()
        assert page.data_table.table.selectionModel().selectedRows()

    app.run("manager", PASSWORD, work)


def test_a_quick_answer_shows_no_sign_of_waiting(app) -> None:
    def work(app) -> None:
        page = app.open_classes().list_page
        signs = []
        show = page_loading.PageLoader._show_waiting
        page_loading.PageLoader._show_waiting = lambda loader: signs.append(1) or show(loader)
        try:
            for _ in range(3):
                page.refresh_action.trigger()
                app.settle()
        finally:
            page_loading.PageLoader._show_waiting = show
        assert len(signs) < 3

    app.run("manager", PASSWORD, work)


def test_reading_the_periods_again_keeps_the_chosen_one(app) -> None:
    def work(app) -> None:
        page = app.open_finance("income")
        shell = app.window.finance_workspace
        combo = shell.period_combo
        other = next(n for n in range(combo.count()) if n != combo.currentIndex())
        chosen = combo.itemData(other).period_start
        combo.setCurrentIndex(other)
        app.settle()
        app.start_action()
        shell.refresh()
        app.settle()
        assert "FinancePeriodService.list_resolved_periods" in app.transport.sent
        assert app.trips == 1
        assert combo.currentData().period_start == chosen == page._period_start

    app.run("finance", PASSWORD, work)


def test_connection_lost_while_loading(server, link, database) -> None:
    app = DesktopApp(link(round_trip=AWAY).url)

    def work(app) -> None:
        app.open_students()
        app.start_action()
        app.students.show_student(database.ids.student)
        server.stop()
        app.settle()
        assert app.trips == 1, app.transport.sent
        assert app.banner.isVisible() and app.banner.label.text() == CONNECTION_LOST_TEXT
        server.start()
        app.banner.retry_button.click()
        app.settle()
        assert not app.banner.isVisible()
        shown = "\n".join(_content(app.students.detail_page))
        assert app.students.detail_page._current_student.id == database.ids.student
        assert app.students.detail_page._current_student.full_name in shown

    app.run("manager", PASSWORD, work)
    assert app.boxes == [], "the banner was the only message"


def test_session_expired_while_loading(link, database) -> None:
    app = DesktopApp(link(round_trip=AWAY).url)

    def work(app) -> None:
        app.open_students()
        _expire_access_token(app)
        with database.factory.begin() as db:
            db.execute(update(AuthSession).values(
                expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
        app.sign_in_with("manager", PASSWORD)
        app.start_action()
        app.students.show_student(database.ids.student)
        app.settle()
        assert app.transport.sent.count("/api/v1/auth/login") == 1, "one dialog"
        assert not app.banner.isVisible()
        assert app.students.detail_page._current_student.id == database.ids.student

    app.run("manager", PASSWORD, work)
    assert app.boxes == []


@pytest.mark.parametrize("leave", ("sign out", "close"))
def test_leaving_while_a_page_is_loading(link, database, leave) -> None:
    app = DesktopApp(link(round_trip=0.5).url)

    def work(app) -> None:
        app.window._on_workspace_selected("student")
        QTest.qWait(30)
        assert app.window.page_loader.is_loading()
        if leave == "sign out":
            app.sign_out()
        else:
            app.window.close()
        QTest.qWait(700)  # the answer arrives when nobody waits for it

    if leave == "sign out":
        app.then_sign_in_as("teacher", PASSWORD, lambda _app: None)
    app.run("manager", PASSWORD, work)
    assert app.boxes == [] and "Traceback" not in app.log


def test_home_reads_again_in_one_trip_and_sees_a_new_class(app, database) -> None:
    """FEAT-023: what is to be done needs the classes, which are mostly those of before."""
    def work(app) -> None:
        home = app.window.home_page
        app.settle()

        def read_again() -> int:
            app.start_action()
            home._on_refresh_clicked()
            app.settle()
            return app.trips

        assert home.to_do._known_ids, "signing in has read them"
        assert read_again() == 1
        before = list(home.to_do._known_ids)
        with app.calls_of_the_test():
            added = app.window._class_service.create_class(name="Mới mở").id
        assert read_again() == 2, "the classes, then what belongs to them"
        assert sorted(home.to_do._known_ids) == sorted([*before, added])
        assert read_again() == 1

    app.run("manager", PASSWORD, work)
