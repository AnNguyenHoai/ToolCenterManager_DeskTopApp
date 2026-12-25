"""Drives the real application: sign-in, main window, dialogs and sign-out.

Used in the test process and, for two computers at once, in processes of
their own (``second_computer.py``).
"""

from __future__ import annotations

import logging
import sys
from collections import deque
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox, QPushButton,
)
from sqlalchemy.orm.exc import DetachedInstanceError

import centermanager.remote_app as remote_app
from centermanager.client import HTTPTransport
from centermanager.core.config import Config
from centermanager.core.current_user import set_current_user
from centermanager.ui.remote_login_dialog import RemoteLoginDialog
from centermanager.ui.remote_main_window import RemoteMainWindow

RPC = "/api/v1/rpc"
CHANGES = "/api/v1/changes"
FILES = "/api/v1/files/"


class CountingTransport(HTTPTransport):
    """The real transport, which also notes what the application sends."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.sent: list[str] = []
        # Asked by a thread of its own at any moment, so not a part of a user action.
        self.asked_for_changes = 0
        # Files too: a photo is fetched while the user goes on.
        self.files: list[str] = []

    def request(self, method, path, **kwargs):
        if path.startswith(CHANGES):
            self.asked_for_changes += 1
            return super().request(method, path, **kwargs)
        if path.startswith(FILES):
            self.files.append(f"{method} {path.removeprefix(FILES)}")
            return super().request(method, path, **kwargs)
        body = kwargs.get("json")
        self.sent.append(f"{body['service']}.{body['method']}" if path == RPC else path)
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
        item for item in parent.findChildren(QPushButton)
        if item.text() == text and item.isEnabled()
    ]
    assert found, f"No enabled button {text!r}"
    return found[0]


class DesktopApp:
    """One run of the application on ``server_url``, from sign-in to sign-out.

    Dialogs open for real. ``answer`` says beforehand what the user does in the
    next dialog of a class; a dialog nobody expects fails the run.
    """

    def __init__(self, server_url: str) -> None:
        self.server_url = server_url
        self.transport: CountingTransport | None = None
        self.window: RemoteMainWindow | None = None
        self.boxes: list[tuple[str, str]] = []
        self.errors: list[BaseException] = []
        self.chosen: list[Path] = []  # what the user picks in every file dialog
        self.opened: list[Path] = []  # by the program that Windows has for it
        self._answers: dict[type, deque[Callable]] = {}
        self._log = _LogText()
        self._detached: list[str] = []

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
            dialog.login_btn.click()
            assert dialog.result() == QDialog.DialogCode.Accepted, dialog.error_label.text()
        self.answer(RemoteLoginDialog, act)

    def settle(self) -> None:
        """Let the application do what it queued for the event loop."""
        QApplication.processEvents()

    def start_action(self) -> None:
        """Count the requests of the next user action only."""
        self.settle()
        self.transport.sent.clear()

    @property
    def attempts(self) -> int:
        return len(self.transport.sent)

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
        if day is not None:
            combo = shell.period_combo
            combo.setCurrentIndex(next(
                index for index in range(combo.count()) if combo.itemData(index).contains(day)
            ))
        shell.navigate_to(page)
        self.settle()
        return shell.content_stack.currentWidget()

    def open_student(self, student_id: int):
        self.window._on_workspace_selected("student")
        self.students.show_student(student_id)
        self.settle()
        return self.students.detail_page

    def open_class(self, class_id: int):
        self.window._on_workspace_selected("class")
        self.classes.show_class(class_id)
        self.settle()
        return self.classes.detail_page

    # ----- The run -----

    def run(self, username: str, password: str, use: Callable[[DesktopApp], None]) -> None:
        """Start the application, let ``use`` work in it, close it and check it."""
        qapp = QApplication.instance() or QApplication([])
        failures: list[BaseException] = []

        def work(*_args) -> int:
            self.window = next(
                item for item in QApplication.topLevelWidgets()
                if isinstance(item, RemoteMainWindow) and item.isVisible()
            )
            self.settle()
            try:
                use(self)
            except BaseException as error:
                failures.append(error)
            self.window.close()
            return 0

        self.sign_in_with(username, password)
        config = Config({"backend": {"mode": "remote", "server_url": self.server_url}})
        root = logging.getLogger()
        root.addHandler(self._log)
        try:
            with self._patched(work):
                exit_code = remote_app.run_remote_app(qapp, config)
        finally:
            root.removeHandler(self._log)
            if self.window is not None:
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

        ok, yes = QMessageBox.StandardButton.Ok, QMessageBox.StandardButton.Yes
        patches = [
            patch.object(remote_app, "HTTPTransport", Transport),
            patch.object(QApplication, "exec", work),
            patch.object(QDialog, "exec", execute),
            patch.object(QMessageBox, "exec", execute),
            patch.object(QMessageBox, "information", box(ok)),
            patch.object(QMessageBox, "warning", box(ok)),
            patch.object(QMessageBox, "critical", box(ok)),
            patch.object(QMessageBox, "question", box(yes)),
            patch.object(QInputDialog, "getText", staticmethod(lambda *_a, **_k: ("Reason", True))),
            patch.object(QFileDialog, "getOpenFileName", staticmethod(choose_one)),
            patch.object(QFileDialog, "getOpenFileNames", staticmethod(choose_all)),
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
