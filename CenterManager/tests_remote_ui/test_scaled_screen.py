"""FEAT-023: 1366 x 768 at 125 %, which leaves 1093 x 580 for the window."""
from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QApplication, QComboBox, QDialog, QLineEdit, QScrollArea,
    QTabBar, QWidget,
)

from centermanager.ui.design_system import small_screen
from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from test_new_frame import SCALED, _every_page

ROOM = 535  # of 614 px without the task bar and the title bar


def _in_a_table(item: QWidget) -> bool:
    while item is not None and not isinstance(item, QAbstractItemView):
        item = item.parentWidget()
    return item is not None


def _cut_at_the_right(page: QWidget) -> list[str]:
    """What a user cannot see and cannot scroll to. A table scrolls in its own frame."""
    wrong = []
    for kind in (QAbstractButton, QComboBox, QLineEdit, QTabBar):
        for item in page.findChildren(kind):
            if not item.isVisible() or _in_a_table(item):
                continue
            outer, edge = item.parentWidget(), item.mapTo(page, QPoint(item.width(), 0)).x()
            while outer is not None:
                if isinstance(outer, QTabBar):
                    break  # its own arrows
                if edge > outer.mapTo(page, QPoint(outer.width(), 0)).x() + 1:
                    text = item.text() if hasattr(item, "text") else ""
                    wrong.append(f"{type(item).__name__} {text}")
                    break
                outer = None if outer is page else outer.parentWidget()
    wrong += [
        "scrolls sideways" for area in page.findChildren(QScrollArea)
        if area.isVisible() and area.horizontalScrollBar().maximum() > 0
    ]
    return wrong


def test_nothing_is_cut_on_the_pages_of_the_menu(desktop) -> None:
    window = desktop("admin").window
    window.resize(*SCALED)
    wrong = {
        page: cut for page in _every_page(window)
        if (cut := _cut_at_the_right(window.central_stack))
    }
    assert wrong == {}
    window.global_sidebar._items["finance"].click()
    window.finance_workspace.navigate_to("expense")
    QApplication.processEvents()
    title = window.finance_workspace.header.title_label
    assert title.displayed_text() == title.text() == "Chi"


def test_nothing_is_cut_on_the_pages_of_a_record(desktop) -> None:
    opened = desktop("admin")
    window, ids, wrong = opened.window, opened.ids, {}
    window.resize(*SCALED)

    def look(name: str) -> None:
        QApplication.processEvents()
        if cut := _cut_at_the_right(window.central_stack):
            wrong[name] = cut

    for name, open_record, record in (
        ("student", opened.open_student, ids.student), ("class", opened.open_class, ids.class_),
        ("employee", opened.open_employee, ids.employee),
    ):
        page = open_record(record)
        tabs = getattr(page, "tab_widget", None) or page.tabs
        for index in range(tabs.count()):
            tabs.setCurrentIndex(index)
            look(f"{name}, {tabs.tabText(index)}")
    opened.open_teacher(ids.teacher)
    look("teacher")
    assert wrong == {}


@pytest.mark.parametrize("kind", (StudentFormDialog, IncomeFormDialog))
def test_a_form_higher_than_the_screen_scrolls(desktop, monkeypatch, kind) -> None:
    monkeypatch.setattr(small_screen, "room_for", lambda _dialog: ROOM)
    opened, seen = desktop("admin"), []

    def look(dialog) -> int:
        dialog.show()
        QApplication.processEvents()
        area = dialog.findChild(QScrollArea, "SmallScreenArea")
        assert dialog.height() <= ROOM and area.verticalScrollBar().maximum() > 0
        assert area.horizontalScrollBar().maximum() == 0
        for button in (dialog.save_btn, dialog.cancel_btn):
            assert button.isVisible() and not area.isAncestorOf(button)
            assert button.mapTo(dialog, QPoint(0, button.height())).y() <= ROOM
        # Tab goes through the form first and ends at the buttons.
        assert area.isAncestorOf(dialog.focusWidget())
        order, item = [], dialog.nextInFocusChain()
        while item is not dialog:
            if item.focusPolicy() & Qt.FocusPolicy.TabFocus:
                order.append(item)
            item = item.nextInFocusChain()
        in_form = [area.isAncestorOf(item) for item in order]
        # The chain is a ring: one way into the form, one way out to the buttons.
        assert sum(a != b for a, b in zip(in_form, in_form[1:] + in_form[:1])) == 2
        seen.append(kind)
        dialog.hide()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(kind, "exec", look)
    if kind is StudentFormDialog:
        opened.open_page("student", "students").show_add_dialog()
    else:
        opened.open_finance("income", opened.ids.lesson_day).add_btn.click()
    assert seen == [kind]


def test_a_dialog_that_fits_stays_as_it_is(desktop, monkeypatch) -> None:
    monkeypatch.setattr(small_screen, "room_for", lambda _dialog: 2000)
    opened, seen = desktop("admin"), []

    def look(dialog) -> int:
        dialog.show()
        seen.append(dialog.findChild(QScrollArea, "SmallScreenArea"))
        dialog.hide()
        return 0

    monkeypatch.setattr(StudentFormDialog, "exec", look)
    opened.open_page("student", "students").show_add_dialog()
    assert seen == [None]
