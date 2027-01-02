"""FEAT-020: signing in does not freeze the app, and signing out leaves nothing behind."""

from __future__ import annotations

import threading
import time

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QMessageBox, QPushButton
from sqlalchemy import func, select, update

import centermanager.remote_app as remote_app
from centermanager.client import sign_outs
from centermanager.core import clock, config
from centermanager.core.current_user import get_current_user
from centermanager.models.user import User
from centermanager.ui.change_password_dialog import ChangePasswordDialog
from centermanager.ui.edit_access import server_mode
from centermanager.ui.find_widgets import widgets_in
from centermanager.ui.home.home_page import HomePage
from centermanager.ui.remote_login_dialog import (
    LOADING_TEXT,
    NO_SERVER_TEXT,
    SIGNING_IN_TEXT,
    WRONG_PASSWORD_TEXT,
    RemoteLoginDialog,
)
from centermanager.ui.remote_main_window import LockedWorkspacePage, RemoteMainWindow
from centermanager.ui.remote_server_dialog import RemoteServerDialog
from centermanager_server.auth.models import AuthSession
from desktop_app import DesktopApp, submit, until
from test_rpc_reads import PASSWORD

LOGIN, LOGOUT = "/api/v1/auth/login", "/api/v1/auth/logout"
OPENING = {LOGIN, "/api/v1/auth/me", "/api/v1/rpc/manifest"}
HOME = "HomeDashboardService.get_workspace_summaries"
BACKUP = "BackupStatusService.get_status"
SESSIONS_TO_DO = {
    "ClassService.list_classes", "SessionService.get_sessions_for_classes",
    "ClassService.get_contract_alerts",
}
DEBTS_TO_DO = {"OutstandingService.get_outstanding_page"}


def _fill(dialog, username: str = "admin", password: str = PASSWORD) -> None:
    dialog.username_edit.setText(username)
    dialog.password_edit.setText(password)


def _open_sessions(database) -> int:
    with database.factory() as db:
        return db.scalar(
            select(func.count()).select_from(AuthSession).where(AuthSession.revoked_at.is_(None))
        )


def _session_threads() -> list[str]:
    return [
        item.name for item in threading.enumerate()
        if item.name in {"ChangePoller", "sign-in", "sign-out", "file-transfer"}
    ]


@pytest.fixture(autouse=True)
def _no_threads_of_other_tests():
    until(lambda: not _session_threads())
    yield


def _nothing(_app) -> None:
    pass


# --- Signing in ------------------------------------------------------------------------


def test_the_window_stays_alive_while_the_server_thinks(link) -> None:
    slow = link(round_trip=0.15)
    slow.answer_late(LOGIN, 3)
    app = DesktopApp(slow.url)
    pauses, angles = [], set()

    def sign_in(dialog) -> None:
        last = time.perf_counter()

        def beat() -> None:
            nonlocal last
            now = time.perf_counter()
            pauses.append(now - last)
            last = now
            angles.add(dialog.spinner.angle)

        timer = QTimer(dialog)
        timer.timeout.connect(beat)
        timer.start(5)
        _fill(dialog)
        started = time.perf_counter()
        dialog.login_btn.click()
        assert dialog.spinner.isVisible() and dialog.login_btn.text() == SIGNING_IN_TEXT
        assert dialog.login_btn.isVisible()
        assert not dialog.username_edit.isEnabled() and not dialog.password_edit.isEnabled()
        assert not dialog.login_btn.isEnabled() and not dialog.change_server_button.isEnabled()
        assert dialog.cancel_btn.isEnabled()
        until(lambda: not dialog.is_waiting())
        timer.stop()
        assert time.perf_counter() - started >= 3
        until(lambda: not dialog.isVisible())

    app.answer(RemoteLoginDialog, sign_in)
    app.run(None, use=_nothing)
    assert max(pauses) < 0.3 and len(pauses) > 100
    assert len(angles) > 10, "the spinner stands still"


@pytest.mark.parametrize("username, extra, to_do", (
    ("admin", {BACKUP}, SESSIONS_TO_DO | DEBTS_TO_DO), ("manager", set(), SESSIONS_TO_DO | DEBTS_TO_DO),
    ("teacher", set(), SESSIONS_TO_DO), ("finance", set(), DEBTS_TO_DO),
))
def test_home_is_there_after_five_calls_at_most(app, monkeypatch, username, extra, to_do) -> None:
    sent_until_home: list[str] = []
    load = HomePage.load_to_do

    def load_to_do(home) -> None:
        assert home.isVisible() and home._cards, "what is to be done follows Home"
        sent_until_home.extend(app.transport.sent)
        load(home)

    monkeypatch.setattr(HomePage, "load_to_do", load_to_do)

    def work(app) -> None:
        sent = app.transport.sent
        assert len(sent) == len(set(sent)) and len(sent_until_home) <= 5
        assert OPENING | {HOME} <= set(sent_until_home) <= OPENING | {HOME} | extra
        assert set(sent) == OPENING | {HOME} | extra | to_do
        assert app.window.visible_page() is app.window.home_page and app.window.home_page._cards
        if username == "finance":
            return
        # The other pages read their data when they are opened.
        for open_workspace in (app.open_students, app.open_classes):
            app.start_action()
            page = open_workspace().list_page
            assert app.attempts and page.data_table.total_rows

    app.run(username, PASSWORD, work)


def test_one_request_however_often_the_user_presses(app) -> None:
    def sign_in(dialog) -> None:
        _fill(dialog)
        for _ in range(3):
            QTest.keyClick(dialog.password_edit, Qt.Key.Key_Return)
            QTest.keyClick(dialog, Qt.Key.Key_Return)
            dialog.login_btn.click()
            QTest.mouseDClick(dialog.login_btn, Qt.MouseButton.LeftButton)
        until(lambda: not dialog.isVisible())

    app.answer(RemoteLoginDialog, sign_in)
    app.run(None, use=_nothing)
    assert app.transport.sent.count(LOGIN) == 1


def test_there_is_always_a_window_until_home_is_shown(app, monkeypatch) -> None:
    seen = []
    build = remote_app.create_main_window

    def create(*args, **kwargs):
        dialog = next(w for w in QApplication.topLevelWidgets()
                      if isinstance(w, RemoteLoginDialog) and w.isVisible())
        screen = dialog.waiting_screen
        assert screen.isVisible() and screen.spinner.isVisible()
        seen.append([label.text() for label in widgets_in(screen, QLabel)
                     if label.isVisible() and label.text()])
        # The name of the center stays beside the card (test_new_frame.py shows it at 1366);
        # the screen of this test is too narrow for it.
        assert any(label.text().startswith("ANTECHKIDS")
                   for label in widgets_in(dialog.page.introduction, QLabel))
        window = build(*args, **kwargs)
        assert dialog.isVisible()
        return window

    close = RemoteLoginDialog.done

    def done(dialog, result) -> None:
        assert any(
            w.isVisible() for w in QApplication.topLevelWidgets() if isinstance(w, RemoteMainWindow)
        )
        close(dialog, result)

    monkeypatch.setattr(remote_app, "create_main_window", create)
    monkeypatch.setattr(RemoteLoginDialog, "done", done)
    app.run("teacher", PASSWORD, _nothing)
    (texts,) = seen
    assert texts[0].startswith("Xin chào, ")
    assert texts[1] == LOADING_TEXT


def test_an_error_while_the_window_is_built_is_not_swallowed(app, monkeypatch) -> None:
    def fail(*_args, **_kwargs):
        raise RuntimeError("broken")

    monkeypatch.setattr(remote_app, "create_main_window", fail)
    app.answer(RemoteLoginDialog, lambda dialog: (_fill(dialog), submit(dialog)))
    with pytest.raises(RuntimeError, match="broken"):
        app.run(None, use=_nothing)


def test_a_wrong_password_and_a_locked_account(app) -> None:
    def sign_in(dialog) -> None:
        def attempt() -> str:
            _fill(dialog, "teacher", "wrong")
            dialog.error_label.hide()
            submit(dialog)
            assert dialog.username_edit.text() == "teacher" and dialog.login_btn.isEnabled()
            assert dialog.focusWidget() is dialog.password_edit
            assert not dialog.spinner.isVisible()
            return dialog.error_label.text()

        answers = [attempt() for _ in range(6)]
        assert answers[:4] == [WRONG_PASSWORD_TEXT] * 4
        assert "đã bị khóa" in answers[4] and "quá nhiều lần" in answers[5]
        _fill(dialog, "manager")
        submit(dialog)

    app.answer(RemoteLoginDialog, sign_in)
    app.run(None, use=_nothing)


def test_the_connection_breaks_while_waiting(link) -> None:
    line = link()
    line.lose_answer_to_path(LOGIN)
    app = DesktopApp(line.url)

    def sign_in(dialog) -> None:
        _fill(dialog)
        submit(dialog)
        assert dialog.error_label.text() == NO_SERVER_TEXT and line.lost_answers == 1
        assert dialog.username_edit.text() == "admin"
        dialog.error_label.hide()
        submit(dialog)

    app.answer(RemoteLoginDialog, sign_in)
    app.run(None, use=_nothing)


@pytest.mark.parametrize("give_up", (
    lambda dialog: dialog.cancel_btn.click(),
    lambda dialog: QTest.keyClick(dialog, Qt.Key.Key_Escape),
))
def test_cancelled_while_waiting(link, database, give_up) -> None:
    line = link()
    line.answer_late("/api/v1/rpc/manifest", 1)
    app = DesktopApp(line.url)
    before = _open_sessions(database)

    def sign_in(dialog) -> None:
        _fill(dialog, "admin")
        dialog.login_btn.click()
        until(lambda: _open_sessions(database) == before + 1)
        give_up(dialog)
        assert dialog.isVisible() and not dialog.is_waiting() and not dialog.spinner.isVisible()
        assert dialog.username_edit.text() == "admin" and dialog.username_edit.isEnabled()
        assert dialog.error_label.isHidden()
        # The answer comes while somebody else signs in already, and changes nothing.
        _fill(dialog, "teacher")
        submit(dialog)

    def work(app) -> None:
        assert app.window._current_user.username == "teacher"
        assert get_current_user().username == "teacher"
        until(lambda: app.transport.sent.count(LOGOUT) == 1)
        until(lambda: _open_sessions(database) == before + 1)  # only the teacher's

    app.answer(RemoteLoginDialog, sign_in)
    app.run(None, use=work)
    assert _open_sessions(database) == before


def test_closing_the_dialog_while_waiting_ends_the_app_and_the_session(link, database) -> None:
    line = link()
    line.answer_late("/api/v1/auth/me", 0.5)
    app = DesktopApp(line.url)
    before = _open_sessions(database)

    def sign_in(dialog) -> None:
        _fill(dialog)
        dialog.login_btn.click()
        until(lambda: _open_sessions(database) == before + 1)
        dialog.close()
        assert not dialog.isVisible()

    app.answer(RemoteLoginDialog, sign_in)
    app.run(None)
    assert app.window is None and _open_sessions(database) == before


def test_another_server_after_a_cancelled_sign_in(link, server, monkeypatch) -> None:
    saved = []
    monkeypatch.setattr(config, "save_config", saved.append)  # not the config.json of this clone
    line = link()
    line.never_answer(LOGIN)
    app = DesktopApp(line.url)

    def change(dialog) -> None:
        _fill(dialog)
        dialog.login_btn.click()
        assert line.kept_back.wait(10)
        dialog.cancel_btn.click()
        dialog.change_server_button.click()

    def choose(dialog) -> None:
        dialog.address_edit.setText(server.url)
        dialog.check_button.click()
        until(dialog.continue_button.isEnabled)
        dialog.continue_button.click()

    app.answer(RemoteLoginDialog, change)
    app.answer(RemoteServerDialog, choose)
    app.sign_in_with("teacher", PASSWORD)
    app.run(None, use=_nothing)
    assert app.transport.server_url == server.url
    assert [item["backend"]["server_url"] for item in saved] == [server.url]


def test_a_refused_password_change_leads_back_to_the_form(app, database) -> None:
    before = _open_sessions(database)
    with database.factory.begin() as db:
        db.execute(update(User).where(User.username == "teacher").values(force_password_change=True))

    def sign_in(dialog) -> None:
        _fill(dialog, "teacher")
        dialog.login_btn.click()
        until(lambda: not dialog.is_waiting())
        assert dialog.isVisible() and dialog.username_edit.isEnabled()
        until(lambda: _open_sessions(database) == before)
        _fill(dialog, "manager")
        submit(dialog)

    app.answer(ChangePasswordDialog, lambda dialog: dialog.reject())
    app.answer(RemoteLoginDialog, sign_in)
    app.run(None, use=_nothing)


# --- Signing out -----------------------------------------------------------------------


def _what_is_shown(app) -> dict:
    """What the signed-in user can see and press."""
    window = app.window
    shown = {
        "user": window.global_sidebar.foot.user_label.text(),
        "role": window.global_sidebar.foot.role_name,
        "menu": [n for n, item in window.global_sidebar._items.items() if not item.isHidden()],
        "home": [card.workspace_id for card in window.home_page._cards],
        "locked": [
            name for name in ("student", "teacher", "class", "finance", "employee", "admin")
            if isinstance(getattr(window, f"{name}_workspace"), LockedWorkspacePage)
        ],
    }
    for name, shell in (("students", app.open_students()), ("classes", app.open_classes())):
        page = shell.list_page
        shown[name] = (
            page.data_table.total_rows,
            [(b.text(), b.isEnabled()) for b in widgets_in(page, QPushButton) if b.text()],
        )
    return shown


def test_the_next_user_sees_nothing_of_the_one_before(server, database) -> None:
    alone, after = {}, {}
    fresh = DesktopApp(server.url)
    fresh.run("teacher", PASSWORD, lambda app: alone.update(_what_is_shown(app)))
    before = _open_sessions(database)

    app = DesktopApp(server.url, real_loop=True)
    first = {}

    def manage(app) -> None:
        first.update(_what_is_shown(app), window=app.window, transport=app.transport)
        first["file"] = app.window._backend.files._folder.save("Đơn.pdf", b"private")
        first["bus"] = app.window._event_bus
        stray = QDialog(app.window)
        stray.setWindowTitle("open beside the window")
        stray.show()
        assert _session_threads() == ["ChangePoller"]
        app.sign_out()
        assert _session_threads() == []
        assert get_current_user() is None
        assert _open_sessions(database) == before

    def teach(app) -> None:
        assert app.window is not first["window"] and app.transport is not first["transport"]
        assert app.window._event_bus is not first["bus"]
        assert app.window.visible_page() is app.window.home_page
        after.update(_what_is_shown(app))
        assert _session_threads() == ["ChangePoller"]
        assert not first["file"].exists()
        assert get_current_user().username == "teacher"
        assert [
            type(w).__name__ for w in QApplication.topLevelWidgets()
            if isinstance(w, (RemoteMainWindow, QDialog)) and w.isVisible()
        ] == ["RemoteMainWindow"]
        sent = len(first["transport"].sent), first["transport"].asked_for_changes
        QTest.qWait(200)
        assert sent == (len(first["transport"].sent), first["transport"].asked_for_changes)

    app.then_sign_in_as("teacher", PASSWORD, teach)
    app.run("manager", PASSWORD, manage)
    assert after == alone and after["menu"] != first["menu"]
    assert _open_sessions(database) == before
    assert not server_mode() and clock.get_clock()._zone is None


def test_signing_out_twice_and_as_the_same_user(app) -> None:
    def leave(app) -> None:
        app.window.global_sidebar.foot.sign_out_button.click()
        app.sign_out()

    app.then_sign_in_as("manager", PASSWORD, leave)
    app.then_sign_in_as("manager", PASSWORD, _nothing)
    app.run("manager", PASSWORD, leave)
    assert app.boxes == []


def test_the_server_does_not_hear_the_sign_out(link) -> None:
    line = link()
    app = DesktopApp(line.url)
    took = []

    def leave(app) -> None:
        line.never_answer(LOGOUT)
        started = time.monotonic()
        app.window.global_sidebar.foot.sign_out_button.click()
        screen = app.window.waiting_screen
        assert screen.isVisible() and screen.step_label.text() == "Đang đăng xuất…"
        assert screen.geometry() == app.window.rect()
        angle = screen.spinner.angle
        QTest.qWait(300)
        assert screen.spinner.angle != angle
        until(lambda: not app.window.isVisible())
        took.append(time.monotonic() - started)
        line.never_answer("nothing")

    app.then_sign_in_as("teacher", PASSWORD, lambda app: app.open_students())
    app.run("manager", PASSWORD, leave)
    assert sign_outs.LONGEST_WAIT - 0.1 <= took[0] < sign_outs.LONGEST_WAIT + 1


def test_closing_hides_the_window_at_once(link) -> None:
    line = link()
    app = DesktopApp(line.url, real_loop=True)
    hidden = []

    def close(app) -> None:
        line.never_answer(LOGOUT)
        started = time.monotonic()
        app.window.close()
        assert not app.window.isVisible()
        hidden.extend([started, time.monotonic() - started])

    app.run("manager", PASSWORD, close)
    started, took = hidden
    assert took < 0.5 and time.monotonic() - started < sign_outs.LONGEST_WAIT + 1.5


def test_closing_during_the_sign_out_ends_the_app(link) -> None:
    line = link()
    app = DesktopApp(line.url, real_loop=True)

    def leave_and_close(app) -> None:
        line.never_answer(LOGOUT)
        app.window.global_sidebar.foot.sign_out_button.click()
        app.window.close()

    app.run("manager", PASSWORD, leave_and_close)  # No second sign-in dialog opens.


@pytest.mark.parametrize("leave, button", (
    (lambda window: window.sign_out(), "Vẫn đăng xuất"), (lambda window: window.close(), "Vẫn đóng"),
))
def test_unsaved_input_is_asked_about(app, leave, button) -> None:
    def press(text):
        def act(box) -> None:
            assert "Cài đặt trung tâm đã nhập nhưng chưa lưu" in box.text()
            assert "nội dung chưa lưu sẽ mất" in box.text()
            assert {b.text() for b in box.buttons()} == {"Ở lại", button}
            assert box.defaultButton().text() == "Ở lại"
            next(b for b in box.buttons() if b.text() == text).click()
        return act

    def work(app) -> None:
        window = app.window
        window._on_workspace_selected("admin")
        window.admin_workspace.navigate_to("settings")
        app.settle()
        edit = widgets_in(window.admin_workspace.settings_page, QLineEdit)[0]
        edit.setText("Typed but not saved")
        app.answer(QMessageBox, press("Ở lại"))
        leave(window)
        app.settle()
        assert window.isVisible() and edit.text() == "Typed but not saved"
        assert window._backend.user is not None
        app.answer(QMessageBox, press(button))
        leave(window)
        until(lambda: not window.isVisible())

    if button == "Vẫn đăng xuất":
        app.then_sign_in_as("teacher", PASSWORD, _nothing)
    app.run("admin", PASSWORD, work)
