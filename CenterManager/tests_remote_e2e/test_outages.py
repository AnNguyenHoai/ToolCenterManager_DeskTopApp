"""The server or the session goes away in the middle of the work."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
from PySide6.QtWidgets import QMessageBox
from sqlalchemy import func, select, update

from centermanager.client import AuthClient, HTTPTransport, RemoteBackend
from centermanager.models.student import Student
from centermanager.models.user import User
from centermanager.ui.remote_errors import CONNECTION_LOST_TEXT, SESSION_EXPIRED_TEXT
from centermanager.ui.remote_login_dialog import RemoteLoginDialog
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from centermanager_server.auth.models import AuthSession
from desktop_app import DesktopApp, MemoryTokenStore
from real_server import JWT_SECRET
from test_rpc_reads import PASSWORD

REFRESH = "/api/v1/auth/refresh"
CREATE = "StudentService.create_student"


def _count(database, name: str) -> int:
    with database.factory() as db:
        return db.scalar(
            select(func.count()).select_from(Student).where(Student.full_name == name)
        )


def _expire_access_token(app: DesktopApp) -> None:
    """Replace the token in memory by the same one, issued an hour ago."""
    auth = app.window._backend.auth
    claims = jwt.decode(auth.access_token, JWT_SECRET, algorithms=["HS256"])
    claims["iat"] -= 3600
    claims["exp"] -= 3600
    auth._access_token = jwt.encode(claims, JWT_SECRET, algorithm="HS256")


def test_server_stops_and_comes_back(app, server, database) -> None:
    def work(app) -> None:
        listing = app.open_students().list_page
        app.open_classes("dashboard")
        app.start_action()
        server.stop()

        for page in ("classes", "overview", "monthly_attendance"):
            app.start_action()
            app.open_classes(page)
            assert app.attempts == 1, (page, app.transport.sent)
            assert app.banner.isVisible() and app.banner.label.text() == CONNECTION_LOST_TEXT
        app.start_action()
        app.banner.retry_button.click()
        app.settle()
        assert app.attempts == 1 and app.banner.isVisible()

        # A save that was never sent keeps the form, and can be repeated later.
        def save_twice(dialog) -> None:
            dialog.full_name_edit.setText("Saved Later")
            app.start_action()
            dialog.save_btn.click()
            assert app.transport.sent == [CREATE]
            assert dialog.isVisible() and _count(database, "Saved Later") == 0
            assert dialog.unsaved_line.isVisible()
            assert dialog.unsaved_line.text().startswith("Chưa lưu: mất kết nối tới máy chủ.")
            assert dialog.full_name_edit.text() == "Saved Later"
            server.start()
            app.start_action()
            dialog.save_btn.click()
            assert app.transport.sent[0] == CREATE and app.transport.sent.count(CREATE) == 1
            assert not dialog.isVisible()

        app.window._on_workspace_selected("student")
        app.students.content_stack.setCurrentWidget(listing)
        app.settle()
        app.answer(StudentFormDialog, save_twice)
        listing.add_btn.click()
        app.settle()
        assert _count(database, "Saved Later") == 1

        app.open_classes()
        assert not app.banner.isVisible()
        assert app.classes.list_page.data_table.table.rowCount() > 0

    app.run("teacher", PASSWORD, work)
    assert app.boxes == [], "the banner was the only message"


def test_lost_answer_to_a_save_is_not_sent_again(server, database, link) -> None:
    network = link()
    app = DesktopApp(network.url)
    shown: list[tuple[str, str]] = []

    def reload(box) -> None:
        shown.append((box.windowTitle(), box.text()))
        next(item for item in box.buttons() if item.text() == "Tải lại").click()

    def save(dialog) -> None:
        dialog.full_name_edit.setText("Answer Lost")
        network.lose_answer_to("create_student")
        app.start_action()
        dialog.save_btn.click()
        assert app.transport.sent == [CREATE]
        assert dialog.unsaved_line.text() == OUTCOME_UNKNOWN_TEXT
        app.answer(QMessageBox, reload)
        app.settle()
        dialog.reject()

    def work(app) -> None:
        listing = app.open_students().list_page
        app.answer(StudentFormDialog, save)
        listing.add_btn.click()
        app.settle()
        assert app.transport.sent.count(CREATE) == 1
        assert "StudentService.search_students_page" in app.transport.sent, "reloaded"
        assert not app.banner.isVisible()

    app.run("teacher", PASSWORD, work)
    assert network.lost_answers == 1
    assert shown == [("Chưa chắc đã lưu", OUTCOME_UNKNOWN_TEXT)]
    assert app.boxes == []
    assert _count(database, "Answer Lost") == 1, "saved once, although never confirmed"


def test_expired_access_token_is_renewed_unseen(app) -> None:
    def work(app) -> None:
        app.open_students()
        app.start_action()
        _expire_access_token(app)
        app.open_classes()
        assert app.transport.sent.count(REFRESH) == 1
        assert app.classes.list_page.data_table.table.rowCount() > 0
        assert not app.banner.isVisible()

    app.run("teacher", PASSWORD, work)
    assert app.boxes == []


def test_expired_session_signs_in_again_on_the_same_screen(app, database) -> None:
    def work(app) -> None:
        page = app.open_class(database.ids.class_)
        _expire_access_token(app)
        past = datetime.now(timezone.utc) - timedelta(minutes=1)
        with database.factory.begin() as db:
            db.execute(update(AuthSession).values(expires_at=past))
        app.sign_in_with("teacher", PASSWORD)
        app.start_action()
        app.classes.reload_current_page()
        app.settle()

        assert app.transport.sent.count("/api/v1/auth/login") == 1
        assert app.classes.content_stack.currentWidget() is page
        assert page.schedule_widget.table.rowCount() > 1
        assert not app.banner.isVisible()

    app.run("teacher", PASSWORD, work)
    assert app.boxes == []


def test_admin_disables_a_user_who_is_working(app, server, database) -> None:
    messages: list[str] = []

    def refused(dialog) -> None:
        dialog.password_edit.setText(PASSWORD)
        dialog.login_btn.click()
        messages.append(dialog.error_label.text())
        assert dialog.isVisible()
        dialog.reject()

    def save(dialog) -> None:
        dialog.full_name_edit.setText("Too Late")
        app.answer(RemoteLoginDialog, refused)
        dialog.save_btn.click()
        app.settle()
        assert dialog.isVisible()
        dialog.reject()

    def work(app) -> None:
        listing = app.open_students().list_page
        with database.factory() as db:
            teacher = db.scalars(select(User.id).where(User.username == "teacher")).one()
        # The administrator's computer; Administration is still locked in the window.
        admin = RemoteBackend(
            AuthClient(HTTPTransport(server.url, "1.2.0"), MemoryTokenStore()), "1.2.0"
        )
        working_user = app.window._current_user
        admin.login("admin", PASSWORD)
        admin.service("PermissionService").set_user_active(teacher, False)
        admin.logout()
        assert app.window._current_user is working_user

        app.answer(StudentFormDialog, save)
        listing.add_btn.click()
        app.settle()
        assert app.banner.isVisible() and app.banner.label.text() == SESSION_EXPIRED_TEXT
        assert app.banner.sign_in_button.isVisible()

    app.run("teacher", PASSWORD, work)
    assert messages == ["Invalid username or password."]
    assert app.boxes == []
    assert _count(database, "Too Late") == 0
