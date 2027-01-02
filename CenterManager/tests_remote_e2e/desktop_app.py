"""Drives the real application: sign-in, main window, dialogs and sign-out.

Used in the test process and, for two computers at once, in processes of
their own (``second_computer.py``).
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Optional
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox, QPushButton,
)
from shiboken6 import isValid
from sqlalchemy.orm.exc import DetachedInstanceError

import centermanager.remote_app as remote_app
from centermanager.client import HTTPTransport
from centermanager.core.config import Config
from centermanager.core.current_user import set_current_user
from centermanager.ui import background_action
from centermanager.ui.find_widgets import top_level_widgets, widgets_in
from centermanager.ui.remote_login_dialog import RemoteLoginDialog
from centermanager.ui.remote_main_window import RemoteMainWindow

RPC = "/api/v1/rpc"
BATCH = "/api/v1/rpc/batch"
CHANGES = "/api/v1/changes"
FILES = "/api/v1/files/"


class CountingTransport(HTTPTransport):
    """The real transport, which also notes what the application sends."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.sent: list[str] = []  # every call of a batch by itself
        self.trips = 0  # a batch is one
        # Asked by a thread of its own at any moment, so not a part of a user action.
        self.asked_for_changes = 0
        # Files too: a photo is fetched while the user goes on.
        self.files: list[str] = []
        # What the window itself waited for, standing still meanwhile (Issue #142).
        self.waited_for: list[str] = []

    def request(self, method, path, **kwargs):
        if threading.current_thread() is threading.main_thread():
            body = kwargs.get("json") or {}
            self.waited_for.append(f"{method} {path} {body.get('service')}.{body.get('method')}")
        if path.startswith(CHANGES):
            self.asked_for_changes += 1
            return super().request(method, path, **kwargs)
        if path.startswith(FILES):
            self.files.append(f"{method} {path.removeprefix(FILES)}")
            return super().request(method, path, **kwargs)
        body = kwargs.get("json")
        calls = {RPC: lambda: [body], BATCH: lambda: body["calls"]}.get(path)
        self.sent += [path] if calls is None else [
            f"{call['service']}.{call['method']}" for call in calls()
        ]
        self.trips += 1
        return super().request(method, path, **kwargs)


class _LogText(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.setFormatter(logging.Formatter("%(name)s %(message)s"))
        self.lines: list[str] = []

    def emit(self, record) -> None:
        self.lines.append(self.format(record))


def button(parent, text: str) -> QPushButton:
    """The working button with this text."""
    found = [
        item for item in widgets_in(parent, QPushButton)
        if item.text() == text and item.isEnabled()
    ]
    assert found, f"No enabled button {text!r}"
    return found[0]


def until(condition: Callable[[], bool], seconds: float = 30) -> None:
    """Let the application work until ``condition`` holds."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "it did not happen"
        QApplication.processEvents()
        time.sleep(0.002)


def finish_actions() -> None:
    """Wait for everything that the user has started, in a dialog too."""
    until(lambda: not background_action._unanswered)


def submit(dialog: RemoteLoginDialog) -> None:
    """Press the sign-in button and wait until the dialog has closed or says why not."""
    dialog.login_btn.click()
    until(lambda: not dialog.isVisible() or dialog.error_label.isVisible())


class DesktopApp:
    """One run of the application on ``server_url``, from sign-in to sign-out.

    Dialogs open for real. ``answer`` says beforehand what the user does in the
    next dialog of a class; a dialog nobody expects fails the run.
    """

    def __init__(self, server_url: str, *, real_loop: bool = False) -> None:
        """With ``real_loop`` the user works inside Qt's own event loop, and only the
        application can end it; otherwise the run goes on when ``use`` returns."""
        self._real_loop = real_loop
        self.server_url = server_url
        self.transport: CountingTransport | None = None
        self.window: RemoteMainWindow | None = None
        self.boxes: list[tuple[str, str]] = []
        self.errors: list[BaseException] = []
        self.number_of: Callable[..., int] = lambda proposed, *_limits: proposed
        self.chosen: list[Path] = []  # what the user picks in every file dialog
        self.opened: list[Path] = []  # by the program that Windows has for it
        # Each click through ``click()`` waits for what it has started, the page too.
        # A test that looks at the meantime turns this off.
        self.waits_after_clicks = True
        self.stood_still_for: list[str] = []
        self._answers: dict[type, deque[Callable]] = {}
        self._log = _LogText()
        self._detached: list[str] = []
        self._uses: deque[Callable[[DesktopApp], None]] = deque()

    # ----- The user -----

    def answer(self, dialog_class: type[QDialog], act: Callable) -> None:
        self._answers.setdefault(dialog_class, deque()).append(act)

    def sign_in_with(self, username: str, password: str) -> None:
        def act(dialog) -> None:
            if dialog.username_edit.isReadOnly():
                assert dialog.username_edit.text() == username
            else:
                dialog.username_edit.setText(username)
            dialog.password_edit.setText(password)
            submit(dialog)
            assert dialog.result() == QDialog.DialogCode.Accepted, dialog.error_label.text()
        self.answer(RemoteLoginDialog, act)

    def then_sign_in_as(
        self, username: str, password: str, use: Callable[[DesktopApp], None]
    ) -> None:
        """Who works in the same run after the present user has signed out."""
        self.sign_in_with(username, password)
        self._uses.append(use)

    def sign_out(self) -> None:
        self.window.global_sidebar.foot.sign_out_button.click()
        until(lambda: not self.window.isVisible())

    def settle(self) -> None:
        """Let the application do what it queued for the event loop, finish what the user
        has started, and load its page."""
        QApplication.processEvents()
        finish_actions()
        loader = self.window.page_loader if isValid(self.window) else None
        # Under a dialog the page waits until that is closed.
        while (
            loader is not None and loader.is_loading()
            and QApplication.activeModalWidget() is None
        ):
            until(lambda: not loader.is_loading())
            QApplication.processEvents()

    @contextmanager
    def calls_of_the_test(self):
        """The test calls a service itself here: that is not the window standing still."""
        before = len(self.transport.waited_for)
        yield
        del self.transport.waited_for[before:]

    @contextmanager
    def reading_directly(self):
        """Pages load on the GUI thread here, without anything read ahead."""
        loader, self.window.page_loader = self.window.page_loader, None
        background_action.act_in_background(None)
        try:
            with self.calls_of_the_test():
                yield
        finally:
            self.window.page_loader = loader
            background_action.act_in_background(self.window._backend)

    def start_action(self) -> None:
        """Count the requests of the next user action only."""
        self.settle()
        self.transport.sent.clear()
        self.transport.trips = 0

    @property
    def attempts(self) -> int:
        return len(self.transport.sent)

    @property
    def trips(self) -> int:
        """How often the server was asked; several calls can go together."""
        return self.transport.trips

    @property
    def refresh_token(self) -> str | None:
        stored = self.window._backend.auth.token_store.load()
        return stored and stored[0]

    @property
    def log(self) -> str:
        """Everything the application logged in this run, at every level."""
        return "\n".join(self._log.lines)

    @property
    def banner(self):
        return self.window.connection_banner

    @property
    def students(self):
        return self.window.student_workspace

    @property
    def classes(self):
        return self.window.class_workspace

    def open_students(self, page: str = "students"):
        self.window._on_workspace_selected("student")
        self.students.navigate_to(page)
        self.settle()
        return self.students

    def open_classes(self, page: str = "classes"):
        self.window._on_workspace_selected("class")
        self.classes.navigate_to(page)
        self.settle()
        return self.classes

    def open_finance(self, page: str = "dashboard", day=None):
        """The finance page, in the shown period or in the period of ``day``."""
        shell = self.window.finance_workspace
        if self.window.central_stack.currentWidget() is not shell:
            self.window._on_workspace_selected("finance")
            self.settle()
        if day is not None:
            combo = shell.period_combo
            combo.setCurrentIndex(next(
                index for index in range(combo.count()) if combo.itemData(index).contains(day)
            ))
        shell.navigate_to(page)
        self.settle()
        return shell.content_stack.currentWidget()

    def open_student(self, student_id: int, tab: str = ""):
        """The profile of a student, with the tab of this name in front (``documents_tab``)."""
        self.window._on_workspace_selected("student")
        self.students.show_student(student_id)
        self.settle()
        if tab:
            detail = self.students.detail_page
            detail.tab_widget.setCurrentWidget(getattr(detail, tab))
            self.settle()
        return self.students.detail_page

    def open_class(self, class_id: int):
        self.window._on_workspace_selected("class")
        self.classes.show_class(class_id)
        self.settle()
        return self.classes.detail_page

    # ----- The run -----

    def run(
        self, username: Optional[str], password: str = "",
        use: Optional[Callable[[DesktopApp], None]] = None,
    ) -> None:
        """Start the application, let ``use`` work in it, close it and check it.

        Without ``username`` the test has said itself what happens in the sign-in dialog;
        without ``use`` no window is expected.
        """
        qapp = QApplication.instance() or QApplication([])
        failures: list[BaseException] = []
        run_loop = QApplication.exec
        if use is not None:
            self._uses.appendleft(use)

        def start_loop(*_args) -> int:
            if not self._real_loop:
                return work()
            QTimer.singleShot(0, work)
            return run_loop()

        def work() -> int:
            self.window = next(
                item for item in top_level_widgets()
                if isinstance(item, RemoteMainWindow) and item.isVisible()
            )
            # Until here the waiting screen of the sign-in was in front.
            self.transport.waited_for.clear()
            self.settle()
            try:
                self._uses.popleft()(self)
                self.stood_still_for += self.transport.waited_for
            except BaseException as error:
                failures.append(error)
            self.window.close()
            return 0

        if username is not None:
            # Before those who sign in after this user.
            self.sign_in_with(username, password)
            self._answers[RemoteLoginDialog].rotate(1)
        config = Config({"backend": {"mode": "remote", "server_url": self.server_url}})
        root = logging.getLogger()
        root.addHandler(self._log)
        try:
            with self._patched(start_loop):
                exit_code = remote_app.run_remote_app(qapp, config)
        finally:
            root.removeHandler(self._log)
            if self.window is not None and isValid(self.window):
                self.window.deleteLater()
                qapp.processEvents()
            set_current_user(None)
        if failures:
            raise failures[0]
        assert exit_code == 0
        self._check()

    def _check(self) -> None:
        if self.errors:
            raise self.errors[0]
        left = {name.__name__: len(acts) for name, acts in self._answers.items() if acts}
        assert not left, f"Dialogs that never opened: {left}"
        assert not self._uses, "a user who never signed in"
        assert not self.stood_still_for, f"The window stood still for {self.stood_still_for}"
        assert self._detached == [], "a screen read data that the server did not send"
        assert not [line for line in self._log.lines if "DetachedInstanceError" in line]

    def _patched(self, work):
        app = self
        open_dialog = QDialog.exec

        def execute(dialog) -> int:
            waiting = next(
                (acts for kind, acts in app._answers.items() if isinstance(dialog, kind) and acts),
                None,
            )
            if waiting is None:
                error = AssertionError(f"Unexpected dialog {type(dialog).__name__}")
                app.errors.append(error)
                return QDialog.DialogCode.Rejected
            act = waiting.popleft()

            def do() -> None:
                try:
                    act(dialog)
                except BaseException as error:
                    app.errors.append(error)
                    # Without the checks a screen makes before it closes.
                    QDialog.done(dialog, QDialog.DialogCode.Rejected)

            QTimer.singleShot(0, do)
            return open_dialog(dialog)

        def box(answer):
            def show(_parent, title, text, *_args, **_kwargs):
                app.boxes.append((title, text))
                return answer
            return staticmethod(show)

        class Transport(CountingTransport):
            def __init__(self, *args, **kwargs) -> None:
                super().__init__(*args, **kwargs)
                app.transport = self

        def choose_one(*_args, **_kwargs):
            return (str(app.chosen[0]) if app.chosen else "", "")

        def choose_all(*_args, **_kwargs):
            return ([str(path) for path in app.chosen], "")

        def open_url(url: QUrl) -> bool:
            app.opened.append(Path(url.toLocalFile()))
            return True

        create_detached = DetachedInstanceError.__init__

        def note_detached(error, *args, **kwargs) -> None:
            app._detached.append(str(args))
            create_detached(error, *args, **kwargs)

        click = QAbstractButton.click

        def click_and_wait(pressed) -> None:
            if pressed.focusPolicy() & Qt.FocusPolicy.ClickFocus:
                pressed.setFocus(Qt.FocusReason.MouseFocusReason)
            click(pressed)
            if app.waits_after_clicks:
                finish_actions()
                if app.window is not None and isValid(app.window) and app.window.isVisible():
                    app.settle()

        ok, yes = QMessageBox.StandardButton.Ok, QMessageBox.StandardButton.Yes
        patches = [
            patch.object(remote_app, "HTTPTransport", Transport),
            patch.object(QApplication, "exec", work),
            patch.object(QAbstractButton, "click", click_and_wait),
            patch.object(QDialog, "exec", execute),
            patch.object(QMessageBox, "exec", execute),
            patch.object(QMessageBox, "information", box(ok)),
            patch.object(QMessageBox, "warning", box(ok)),
            patch.object(QMessageBox, "critical", box(ok)),
            patch.object(QMessageBox, "question", box(yes)),
            patch.object(QInputDialog, "getText", staticmethod(lambda *_a, **_k: ("Reason", True))),
            patch.object(
                QInputDialog, "getMultiLineText", staticmethod(lambda *_a, **_k: ("Reason", True))),
            patch.object(QInputDialog, "getInt", staticmethod(
                lambda _parent, _title, _label, *numbers, **_k: (app.number_of(*numbers), True))),
            patch.object(QFileDialog, "getOpenFileName", staticmethod(choose_one)),
            patch.object(QFileDialog, "getOpenFileNames", staticmethod(choose_all)),
            patch.object(QFileDialog, "getSaveFileName", staticmethod(choose_one)),
            patch.object(QDesktopServices, "openUrl", staticmethod(open_url)),
            patch.object(DetachedInstanceError, "__init__", note_detached),
            # Qt prints an exception of a slot and goes on.
            patch.object(sys, "excepthook", lambda _type, error, _trace: app.errors.append(error)),
        ]
        return _All(patches)


class _All:
    def __init__(self, patches) -> None:
        self._patches = patches

    def __enter__(self) -> None:
        for item in self._patches:
            item.start()

    def __exit__(self, *_exc) -> None:
        for item in reversed(self._patches):
            item.stop()
