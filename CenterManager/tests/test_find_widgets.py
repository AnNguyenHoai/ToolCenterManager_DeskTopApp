# -*- coding: utf-8 -*-
"""Python must not delete closed dialogs while Qt goes through widgets (the app then crashed)."""
from __future__ import annotations

import gc
from pathlib import Path

import centermanager
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QWidget

from centermanager.ui import find_widgets
from centermanager.ui.find_widgets import top_level_widgets, widgets_in

_TESTS = Path(__file__).parent


class _Page(QWidget):
    def findChildren(self, *wanted):  # noqa: N802 - Qt name
        self.tidying_up = gc.isenabled()
        return super().findChildren(*wanted)


def test_nothing_is_tidied_up_while_a_page_is_searched(qapp) -> None:
    page = _Page()
    label = QLabel("x", page)
    label.setObjectName("one")
    other = QLabel("y", page)
    assert gc.isenabled()
    assert widgets_in(page, QLabel) == [label, other]
    assert not page.tidying_up and gc.isenabled()
    assert widgets_in(page, QLabel, "one") == [label]


def test_nothing_is_tidied_up_while_the_windows_are_listed(qapp, monkeypatch) -> None:
    window, tidying_up = QWidget(), []

    class Application:
        @staticmethod
        def topLevelWidgets():  # noqa: N802 - Qt name
            tidying_up.append(gc.isenabled())
            return QApplication.topLevelWidgets()

    monkeypatch.setattr(find_widgets, "QApplication", Application)
    assert window in top_level_widgets()
    assert tidying_up == [False] and gc.isenabled()


def test_a_closed_dialog_stays_until_its_widgets_were_gone_through(qapp) -> None:
    class Dialog(QDialog):
        """As the dialogs of the app, which their own handlers refer to."""

    page = QWidget()
    dialog = Dialog(page)
    dialog.itself = dialog
    QLabel("in the dialog", dialog)
    QTimer.singleShot(0, dialog.reject)
    dialog.exec()  # From now on it is Python that deletes the dialog.
    del dialog
    found = widgets_in(page, QLabel)
    gc.collect()
    assert [label.text() for label in found] == ["in the dialog"]
    del found
    gc.collect()
    assert page.children() == []


@pytest.mark.parametrize("folder", (
    Path(centermanager.__file__).parent, _TESTS.parent / "tests_remote_e2e",
), ids=("app", "end-to-end tests"))
def test_widgets_are_searched_only_that_way(folder) -> None:
    found = {
        path.name for path in folder.rglob("*.py")
        if any(name in path.read_text(encoding="utf-8")
               for name in ("findChildren(", "topLevelWidgets(", "allWidgets("))
    }
    assert found <= {"find_widgets.py"}
