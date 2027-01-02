"""BUG-022: closing the window asks first while a file is still being sent or made."""

from __future__ import annotations

import threading
import time

import httpx
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QPushButton
from sqlalchemy import func, select

import centermanager.ui.auto_refresh as auto_refresh
from centermanager.core.data_areas import DataArea
from centermanager.events.server_events import ServerDataChanged
from centermanager.models.class_ import Class
from centermanager.models.document import Document
from centermanager.models.student import Student
from centermanager.ui import background
from centermanager.ui.background import run_in_background, unfinished_work
from centermanager.ui.remote_login_dialog import RemoteLoginDialog
from test_files import PDF

FILES = "/api/v1/files/"
STAY, CLOSE = "Ở lại", "Vẫn đóng"


def _until(condition, seconds: float = 15) -> None:
    for _ in range(int(seconds * 100)):
        if condition():
            return
        QTest.qWait(10)
    raise AssertionError("it did not happen")


@pytest.fixture
def opened(desktop, monkeypatch, tmp_path):
    """The window with an upload that waits for ``go_on``; ``answer`` handles the question."""
    window = desktop("admin")
    send = window.transport.request
    window.go_on = threading.Event()
    window.answered = []
    window.questions = []
    window.answer = lambda box: _press(box, STAY)

    def request(method, path, **kwargs):
        if path.startswith(FILES) and method == "POST":
            assert window.go_on.wait(30)
            response = send(method, path, **kwargs)
            window.answered.append(path)
            return response
        return send(method, path, **kwargs)

    open_box = QMessageBox.exec

    def execute(box) -> int:
        window.questions.append(box)
        QTimer.singleShot(0, box, lambda: window.answer(box))
        return open_box(box)

    path = tmp_path / "Đơn.pdf"
    path.write_bytes(PDF)
    monkeypatch.setattr(window.transport, "request", request)
    monkeypatch.setattr(QMessageBox, "exec", execute)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(
        lambda *_args, **_kwargs: (str(path), "")))
    # The dialog that asks for the type of a document.
    monkeypatch.setattr(QDialog, "exec", lambda _dialog: QDialog.DialogCode.Accepted)
    yield window
    window.go_on.set()
    _until(lambda: not [item for item in threading.enumerate() if item.name == "file-transfer"])
    QApplication.processEvents()


def _press(box: QMessageBox, text: str) -> None:
    next(item for item in box.findChildren(QPushButton) if item.text() == text).click()


def _upload(window):
    widget = window.open_student(window.ids.student, "documents_tab").documents_widget
    widget.upload_btn.click()
    assert widget.transfer.busy
    return widget


def _documents(window) -> int:
    with window.factory() as db:
        return db.scalar(select(func.count()).select_from(Document))


def test_staying_lets_the_upload_finish(opened, monkeypatch) -> None:
    monkeypatch.setattr(auto_refresh, "SECONDS_BETWEEN", 0.0)
    before, widget = _documents(opened), _upload(opened)
    assert opened.window.close() is False
    (box,) = opened.questions
    assert "Đang tải lên “Đơn.pdf”" in box.text() and "Nếu đóng bây giờ" in box.text()
    assert {item.text() for item in box.findChildren(QPushButton)} == {STAY, CLOSE}
    assert box.defaultButton().text() == box.escapeButton().text() == STAY
    assert opened.window.isVisible() and widget.transfer.busy

    opened.go_on.set()
    _until(lambda: not widget.transfer.busy)
    assert _documents(opened) == before + 1
    # The window goes on as before: it still follows the changes of others.
    page = opened.open_page("class", "classes")
    with opened.factory.begin() as db:
        db.add(Class(name="Added by somebody", course="Python", status="ACTIVE"))
    total = page.data_table.total_rows
    opened.window._event_bus.publish(ServerDataChanged(frozenset({DataArea.CLASSES})))
    _until(lambda: page.data_table.total_rows == total + 1)
    # Nothing is left to ask about.
    assert opened.window.close() is True and len(opened.questions) == 1


def test_escape_and_enter_stay(opened) -> None:
    _upload(opened)
    for act in (QMessageBox.reject, lambda box: box.defaultButton().click()):
        opened.answer = act
        assert opened.window.close() is False and opened.window.isVisible()


def test_closing_anyway_does_not_wait_for_the_file(opened) -> None:
    _upload(opened)
    opened.answer = lambda box: _press(box, CLOSE)
    started = time.monotonic()
    assert opened.window.close() is True and not opened.window.isVisible()
    assert time.monotonic() - started < 5 and opened.answered == []


def test_signing_out_asks_the_same_question(opened) -> None:
    widget, window = _upload(opened), opened.window
    window.sign_out()
    (box,) = opened.questions
    assert "Đang tải lên “Đơn.pdf”" in box.text() and "Nếu đăng xuất bây giờ" in box.text()
    assert window.isVisible() and widget.transfer.busy and not window.signed_out
    assert window._backend.user is not None

    opened.answer = lambda box: _press(box, "Vẫn đăng xuất")
    window.sign_out()
    assert window._backend.user is None
    # The upload does not hold the window, nor is there a second question when it closes.
    _until(lambda: not window.isVisible())
    assert window.signed_out and len(opened.questions) == 2 and opened.answered == []


def test_a_failure_after_closing_opens_no_box(opened, monkeypatch) -> None:
    """The user knows already that the file may be missing; a box would keep the app open."""
    failed = []

    def fail(*_args, **_kwargs):
        assert opened.go_on.wait(30)
        failed.append(1)
        raise httpx.ConnectError("refused")

    page = opened.open_student(opened.ids.student, "documents_tab")
    monkeypatch.setattr(opened.transport, "request", fail)
    page.documents_widget.upload_btn.click()
    opened.answer = lambda box: _press(box, CLOSE)
    assert opened.window.close() is True
    opened.go_on.set()
    _until(lambda: failed)
    QTest.qWait(100)
    assert opened.messages == []


@pytest.mark.parametrize("choice, closes", [(STAY, False), (CLOSE, True)])
def test_the_upload_ends_while_the_question_is_open(opened, choice, closes) -> None:
    before = _documents(opened)
    _upload(opened)

    def answer(box) -> None:
        opened.go_on.set()
        _until(lambda: not unfinished_work())
        QTest.qWait(50)
        assert box.isVisible()
        _press(box, choice)

    opened.answer = answer
    assert opened.window.close() is closes
    assert opened.window.isVisible() is not closes
    assert _documents(opened) == before + 1


def test_an_export_is_named_in_the_question(opened, monkeypatch, tmp_path) -> None:
    target = tmp_path / "Học sinh.xlsx"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
        lambda *_args, **_kwargs: (str(target), "")))
    line = opened.open_student(opened.ids.student, "documents_tab").documents_widget.transfer

    def write(path) -> None:
        assert opened.go_on.wait(30)
        path.write_bytes(b"content")

    line.export("Xuất", target.name, write)
    assert opened.window.close() is False
    assert "Đang tạo “Học sinh.xlsx”" in opened.questions[0].text()
    opened.go_on.set()
    _until(lambda: not line.busy)
    assert target.read_bytes() == b"content"


def test_nothing_is_asked_without_work_of_the_user(opened) -> None:
    waiting = threading.Event()
    loaded = []
    # A page loads a photo like this.
    run_in_background(opened.window, lambda: waiting.wait(30), loaded.append, loaded.append)
    assert opened.window.close() is True and opened.questions == []
    waiting.set()
    _until(lambda: loaded == [True])


def test_failed_work_is_not_asked_about(opened) -> None:
    errors = []

    def fail() -> None:
        raise OSError("disk")

    run_in_background(
        opened.window, fail, errors.append, errors.append, started_by_user="Đang tạo “x”…")
    assert unfinished_work() == ["Đang tạo “x”…"]
    _until(lambda: errors)
    assert unfinished_work() == [] and background._unfinished == {}
    assert opened.window.close() is True and opened.questions == []


def test_an_expired_session_is_handled_as_without_work(opened, monkeypatch) -> None:
    _upload(opened)
    signed_in = []
    monkeypatch.setattr(
        RemoteLoginDialog, "exec",
        lambda _dialog: signed_in.append(1) or RemoteLoginDialog.DialogCode.Accepted)
    opened.window.ask_to_sign_in_again()
    QApplication.processEvents()
    assert signed_in == [1] and opened.questions == [] and opened.window.isVisible()
