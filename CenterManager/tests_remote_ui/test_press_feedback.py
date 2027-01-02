"""FEAT-023: what a click shows, one kind of action after the other.

Each runs twice: with the animations of Windows, and with them switched off. Then nothing
fades or runs, and what says that the app is at work stays. The times over a real server,
action by action: tests_remote_e2e/test_actions.py.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPropertyAnimation
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QTableWidget, QWidget

import test_background_action as actions
import test_page_loader as pages
from centermanager.client.progress import report_progress
from centermanager.ui import file_transfer, page_loading
from centermanager.ui.design_system import motion
from centermanager.ui.design_system.foundation import AppDialog, Tabs
from centermanager.ui.page_loading import load_page, load_rows

setting, it = pages.setting, actions.it  # noqa: F811  (fixtures)
WAITING = actions.WHILE_WAITING
LONGEST_MS = 200


@pytest.fixture(params=(True, False), ids=("animations", "no animations"), autouse=True)
def animated(request, monkeypatch) -> bool:
    monkeypatch.setattr(motion, "animations_enabled", lambda: request.param)
    return request.param


def _running_line(widget: QWidget) -> motion.RunningLine:
    (line,) = [item for item in widget.findChildren(motion.RunningLine) if item.isVisible()]
    return line


def _pictures(window: QWidget) -> list:
    return [item for item in window.findChildren(motion._FadingPicture) if item.isVisible()]


def _gone(window: QWidget) -> None:
    pages._until(lambda: not _pictures(window))


def test_no_movement_is_longer_than_allowed() -> None:
    assert 120 <= motion.PAGE_FADE_MS <= 150 and motion.DIALOG_FADE_MS == 120
    assert motion.FADE_MS <= LONGEST_MS


def test_another_page(setting, animated) -> None:
    pages._open(setting)
    _gone(setting.window)
    setting.backend.may_answer.clear()
    setting.page.key = "next"
    load_page(setting.page, always=True)
    QTest.qWait(WAITING)
    line = _running_line(setting.page)
    assert line._timer.isActive() is animated
    assert setting.page.label.text() == "read list", "the old content stays until then"

    setting.backend.may_answer.set()
    pages._loaded(setting)
    assert setting.page.label.text() == "read next"
    assert bool(_pictures(setting.window)) is animated
    for picture in _pictures(setting.window):
        assert picture._fade.duration() <= LONGEST_MS
    _gone(setting.window)


def test_another_tab(qapp, animated) -> None:
    tabs = Tabs()
    tabs.add_page(QLabel("first"), "Hồ sơ")
    tabs.add_page(QLabel("second"), "Ghi danh")
    tabs.resize(400, 300)
    tabs.show()
    bar = tabs.tabBar()
    QTest.mouseClick(bar, actions.Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())
    assert tabs.currentIndex() == 1 and tabs.widget(1).isVisible(), "at once"
    assert bool(_pictures(tabs)) is animated
    _gone(tabs)
    tabs.close()
    tabs.deleteLater()


def test_a_search_or_a_filter(setting, animated) -> None:
    pages._open(setting)
    table = QTableWidget(2, 1, setting.page)
    table.setGeometry(0, 40, 300, 200)
    table.show()
    setting.backend.may_answer.clear()
    setting.page.key = "found"
    load_rows(setting.page, setting.page.refresh, table)
    QTest.qWait(WAITING)
    (paler,) = [item for item in table.findChildren(motion.DimmedRows) if item.isVisible()]
    assert paler.size() == table.size()
    assert _running_line(paler)._timer.isActive() is animated

    setting.backend.may_answer.set()
    pages._loaded(setting)
    QApplication.sendPostedEvents(None, 0)
    assert setting.page.label.text() == "read found"
    assert not [item for item in table.findChildren(motion.DimmedRows) if item.isVisible()]


def test_a_dialog(qapp, animated) -> None:
    dialog = AppDialog()
    dialog.resize(300, 200)
    dialog.show()
    assert dialog.isVisible()
    fades = dialog.findChildren(QPropertyAnimation)
    assert [fade.duration() for fade in fades] == ([motion.DIALOG_FADE_MS] if animated else [])
    pages._until(lambda: dialog.windowOpacity() == 1.0)
    dialog.close()
    dialog.deleteLater()


def test_a_dialog_whose_data_is_on_its_way(it, animated) -> None:
    it.form.open()
    QTest.qWait(WAITING)
    (frame,) = actions._signs(it.form, "DialogStandIn")
    assert bool(frame.findChildren(QPropertyAnimation)) is animated
    actions._finish(it)
    assert it.form.events == ["read row"] or len(it.form.events) == 1


def test_saving(it, animated) -> None:
    button = it.form.save_btn
    button.click()
    QTest.qWait(WAITING)
    assert button.text() == "Đang lưu…" and not button.isEnabled()
    (spinner,) = [item for item in button.findChildren(motion.Spinner) if item.isVisible()]
    assert spinner.is_turning() is animated
    actions._finish(it)
    assert button.text() == "Save" and button.isEnabled()
    (note,) = actions._signs(it.form, "ActionDoneNote")
    assert note.text == "Đã lưu"


def test_moving_a_file(qapp, monkeypatch, animated) -> None:
    monkeypatch.setattr(file_transfer, "server_mode", lambda: True)
    window = QWidget()
    line = file_transfer.FileTransfer(window)
    line.resize(500, 60)
    window.resize(500, 100)
    window.show()
    steps = {name: threading.Event() for name in ("half", "all", "answer")}

    def send() -> str:
        for name, moved in (("half", 50), ("all", 100)):
            assert steps[name].wait(5)
            report_progress(moved, 100)
        assert steps["answer"].wait(5)
        return "row"

    done: list = []
    line.run("Đang tải lên “a.pdf”…", send, done.append, done.append)
    assert line.isVisible() and line.text() == "Đang tải lên “a.pdf”…"
    bar = line._progress
    assert bar.isVisible() and bar.maximum() == 0, "nobody knows yet how far it is"
    steps["half"].set()
    pages._until(lambda: bar.maximum() == 100)
    assert bar.value() == 50 and line._percent.text() == "50%"
    steps["all"].set()
    pages._until(lambda: bar.maximum() == 0)  # the server is at work now
    assert line._percent.text() == ""
    steps["answer"].set()
    pages._until(lambda: done)
    assert done == ["row"] and not line.isVisible()
    window.close()
    window.deleteLater()
