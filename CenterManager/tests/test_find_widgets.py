# -*- coding: utf-8 -*-
"""Python must not delete closed dialogs while Qt goes through a page (the app then crashed)."""
from __future__ import annotations

import gc
from pathlib import Path

import centermanager.ui as ui_package
from PySide6.QtWidgets import QLabel, QWidget

from centermanager.ui.find_widgets import widgets_in


class _Page(QWidget):
    def findChildren(self, kind):  # noqa: N802 - Qt name
        self.tidying_up = gc.isenabled()
        return super().findChildren(kind)


def test_nothing_is_tidied_up_while_a_page_is_searched(qapp) -> None:
    page = _Page()
    label = QLabel("x", page)
    assert gc.isenabled()
    assert widgets_in(page, QLabel) == [label]
    assert not page.tidying_up and gc.isenabled()


def test_every_page_is_searched_that_way() -> None:
    root = Path(ui_package.__file__).parent
    found = {
        path.name for path in root.rglob("*.py")
        if "findChildren(" in path.read_text(encoding="utf-8")
    }
    assert found == {"find_widgets.py"}


def test_the_end_to_end_tests_search_that_way_too() -> None:
    """They run the whole app, so a closed dialog can go away during their search as well."""
    root = Path(__file__).parent.parent / "tests_remote_e2e"
    found = [
        path.name for path in root.glob("*.py")
        if "findChildren(" in path.read_text(encoding="utf-8")
    ]
    assert found == []
