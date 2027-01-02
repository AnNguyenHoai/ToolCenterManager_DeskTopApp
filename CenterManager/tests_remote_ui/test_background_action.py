"""The rules of an action that waits for the server, without a server (Issue #142)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton, QWidget

from shiboken6 import delete, isValid

from centermanager.client.read_ahead import Answer, prepared_answer
from centermanager.ui import background_action
from centermanager.ui.background_action import (
    SHOW_WAITING_AFTER_MS, act, act_in_background, fill_when_read, in_background, opening,
)
from centermanager.ui.page_loading import Read

WHILE_WAITING = SHOW_WAITING_AFTER_MS + 40


class _Backend:
    """Answers when the test lets it, and notes what was asked and in which thread."""

    def __init__(self) -> None:
        self.asked: list[tuple] = []
        self.on_gui_thread: list[str] = []
        self.may_answer = threading.Event()
        self.errors: dict[str, Exception] = {}

    def read_ahead(self):
        return self

    def report(self, _answers) -> None:
        pass

    def fetch(self, calls):
        self.asked += [(call.method, *call.args["$tuple"]) for call in calls]
        assert self.may_answer.wait(5)
        return [
            Answer(call, f"{call.method} {call.args['$tuple'][0]}",
                   error=self.errors.pop(call.method, None))
            for call in calls
        ]

    def call(self, method: str, value, *, writes: bool) -> str:
        found = prepared_answer("Service", method, (value,), {}, is_write=lambda: writes)
        if found is None:
            self.on_gui_thread.append(method)
            return f"direct {method} {value}"
        if found.error is not None:
            raise found.error
        return found.value


class _Service:
    def __init__(self, backend) -> None:
        self._backend = backend

    def find(self, value):
        return self._backend.call("find", value, writes=False)

    def save(self, value):
        return self._backend.call("save", value, writes=True)


class _Form(QWidget):
    def __init__(self, service, parent=None) -> None:
        super().__init__(parent)
        self.resize(400, 300)
        self.service = service
        self.edit = QLineEdit("typed", self)
        self.save_btn = QPushButton("Save", self)
        self.save_btn.move(0, 60)
        self.save_btn.clicked.connect(self.save)
        self.events: list = []

    @in_background("Đang lưu…", done="Đã lưu")
    def save(self):
        self.events.append("start")
        try:
            saved = yield lambda: self.service.save(self.service.find(self.edit.text()))
        except ValueError as exc:
            self.events.append(exc)
            return
        self.events.append(saved)

    @in_background(locks=False)
    def look(self, text):
        found = yield lambda: self.service.find(text)
        self.events.append(found)

    @in_background()
    def open(self):
        self.events.append((yield opening(
            lambda: self.service.find("row"), self.reads, title="Row")))

    def reads(self):
        yield [Read(self.service, "find", "row")]


@pytest.fixture
def it(qapp):
    backend = _Backend()
    form = _Form(_Service(backend))
    form.show()
    act_in_background(backend)
    yield SimpleNamespace(backend=backend, form=form)
    backend.may_answer.set()
    act_in_background(None)
    if isValid(form):
        form.close()
        form.deleteLater()


def _finish(it) -> None:
    it.backend.may_answer.set()
    deadline = time.monotonic() + 5
    while background_action._unanswered:
        assert time.monotonic() < deadline
        QApplication.processEvents()


def _signs(window: QWidget, name: str) -> list[QWidget]:
    return [item for item in window.findChildren(QWidget, name) if item.isVisible()]


def test_without_a_server_the_handler_runs_from_start_to_end(it) -> None:
    act_in_background(None)
    it.form.save()
    assert it.form.events == ["start", "direct save direct find typed"]
    assert it.backend.asked == [] and not _signs(it.form, "ActionDoneNote")


def test_each_call_is_sent_once_and_never_by_the_window(it) -> None:
    it.form.save_btn.click()
    assert it.form.events == ["start"]
    it.form.save()  # again while it runs
    _finish(it)
    assert it.backend.asked == [("find", "typed"), ("save", "find typed")]
    assert it.form.events == ["start", "save find typed"]
    assert it.backend.on_gui_thread == []


def test_what_the_button_says(it) -> None:
    button = it.form.save_btn
    button.click()
    assert button.text() == "Save", "nothing flickers if it is done at once"
    QTest.qWait(WHILE_WAITING)
    assert button.text() == "Đang lưu…" and not button.isEnabled()
    _finish(it)
    assert button.text() == "Save" and button.isEnabled()
    (note,) = _signs(it.form, "ActionDoneNote")
    assert note.text == "Đã lưu"


def test_an_action_without_a_button_is_told_at_the_top(it) -> None:
    it.form.save()
    QTest.qWait(WHILE_WAITING)
    (note,) = _signs(it.form, "ActionWaitingNote")
    assert note.text == "Đang lưu…" and it.form.save_btn.text() == "Save"
    _finish(it)
    assert _signs(it.form, "ActionWaitingNote") == []


def test_an_error_goes_to_the_handler_and_nothing_says_saved(it) -> None:
    it.backend.errors["save"] = ValueError("refused")
    it.form.save_btn.click()
    _finish(it)
    assert str(it.form.events[-1]) == "refused"
    assert _signs(it.form, "ActionDoneNote") == []
    it.form.save_btn.click()
    _finish(it)
    assert it.form.events[-1] == "save find typed"


def test_the_window_takes_no_clicks_and_keys_meanwhile(it) -> None:
    it.form.edit.setFocus()
    it.form.edit.setCursorPosition(5)
    it.form.save()
    QTest.keyClicks(QApplication.focusWidget(), "x")
    (shield,) = _signs(it.form, "ActionShield")
    assert it.form.childAt(it.form.save_btn.geometry().center()) is shield
    _finish(it)
    assert it.form.edit.text() == "typed" and it.form.edit.hasFocus()
    QTest.keyClicks(QApplication.focusWidget(), "x")
    assert it.form.edit.text() == "typedx"


def test_going_on_drops_the_older_answer(it) -> None:
    for text in ("a", "ab", "abc"):
        it.form.look(text)
    assert _signs(it.form, "ActionShield") == [], "the user can go on"
    _finish(it)
    QTest.qWait(20)
    assert it.form.events == ["find abc"]


def test_a_dialog_gets_its_data_before_it_opens(it) -> None:
    it.form.open()
    QTest.qWait(WHILE_WAITING)
    (stand_in,) = _signs(it.form, "DialogStandIn")
    assert stand_in.windowTitle() == "Row" and it.form.events == []
    _finish(it)
    assert it.form.events == ["find row"] and it.backend.on_gui_thread == []
    QTest.qWait(20)
    assert _signs(it.form, "DialogStandIn") == []


def test_closing_the_stand_in_ends_the_action(it) -> None:
    it.form.open()
    QTest.qWait(WHILE_WAITING)
    _signs(it.form, "DialogStandIn")[0].close()
    _finish(it)
    QTest.qWait(20)
    assert it.form.events == [] and _signs(it.form, "ActionShield") == []


def test_a_dialog_cannot_be_closed_while_it_saves(it) -> None:
    dialog = QDialog(it.form)
    form = _Form(it.form.service, dialog)
    dialog.show()
    form.save()
    dialog.close()
    QTest.keyClick(QApplication.focusWidget() or dialog, Qt.Key.Key_Escape)
    assert dialog.isVisible()
    _finish(it)
    dialog.close()
    assert not dialog.isVisible()


@pytest.mark.parametrize("leave", (
    lambda _form: act_in_background(None), delete,
), ids=("signed out", "widget gone"))
def test_nobody_goes_on_after_the_user_has_left(it, leave) -> None:
    form, events = it.form, it.form.events
    form.save()
    leave(form)
    _finish(it)
    QTest.qWait(20)
    assert events == ["start"] and not background_action._unanswered


def test_act_and_fill_when_read(it) -> None:
    filled = []

    def steps():
        filled.append((yield lambda: it.form.service.find("acted")))

    act(it.form, steps)
    _finish(it)
    fill_when_read(it.form, lambda: filled.append(it.form.service.find("row")), it.form.reads)
    _finish(it)
    assert filled == ["find acted", "find row"] and it.backend.on_gui_thread == []
