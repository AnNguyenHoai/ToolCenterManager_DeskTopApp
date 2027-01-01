"""FEAT-020: the spinner and the fade never stand in the user's way."""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from centermanager.ui.design_system import motion


@pytest.fixture
def window():
    app = QApplication.instance() or QApplication([])
    button = QPushButton("Main window")
    button.resize(300, 200)
    button.show()
    yield button
    button.close()
    button.deleteLater()
    app.processEvents()


def _pictures(window) -> list[motion._FadingPicture]:
    return window.findChildren(motion._FadingPicture)


def _wait_until(condition) -> None:
    for _ in range(300):
        if condition():
            return
        QTest.qWait(10)
    raise AssertionError("it did not happen")


def test_the_setting_of_the_system_can_be_read() -> None:
    enabled = motion.animations_enabled()
    assert enabled is True or (enabled is False and sys.platform == "win32")


def test_the_spinner_turns_only_while_it_is_visible(window, monkeypatch) -> None:
    monkeypatch.setattr(motion, "animations_enabled", lambda: True)
    spinner = motion.Spinner(parent=window)
    assert not spinner.is_turning()
    spinner.show()
    _wait_until(lambda: spinner.angle > 0)
    spinner.hide()
    assert not spinner.is_turning()


def test_without_animations_nothing_moves(window, monkeypatch) -> None:
    monkeypatch.setattr(motion, "animations_enabled", lambda: False)
    spinner = motion.Spinner(parent=window)
    spinner.show()
    assert spinner.isVisible() and not spinner.is_turning()
    motion.fade_out(QLabel("before"), over=window)
    assert _pictures(window) == []


def test_the_fade_takes_no_click_or_key_and_goes_away(window, monkeypatch) -> None:
    monkeypatch.setattr(motion, "animations_enabled", lambda: True)
    before = QLabel("before")
    before.resize(200, 100)
    clicks = []
    window.clicked.connect(lambda: clicks.append(1))

    motion.fade_out(before, over=window)
    (picture,) = _pictures(window)
    assert 150 <= motion.FADE_MS <= 200
    flags = picture.windowFlags()
    assert flags & Qt.WindowType.WindowTransparentForInput
    assert flags & Qt.WindowType.WindowDoesNotAcceptFocus
    assert picture.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    QTest.mouseClick(window, Qt.MouseButton.LeftButton)
    assert clicks == [1]
    del picture
    _wait_until(lambda: not _pictures(window))
