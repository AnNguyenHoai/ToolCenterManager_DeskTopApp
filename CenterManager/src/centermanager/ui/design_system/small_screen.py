# -*- coding: utf-8 -*-
"""Dialogs on a screen that is lower than they are: 1366 x 768 at 125 % leaves 535 px."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFrame, QLayoutItem, QScrollArea, QVBoxLayout, QWidget

_TITLE_BAR = 32


def room_for(dialog: QWidget) -> int:
    """How high a window may be and still show its last line."""
    return dialog.screen().availableGeometry().height() - _TITLE_BAR


def fit_to_screen(dialog: QDialog) -> None:
    """Make a dialog no higher than the screen; what does not fit scrolls.

    The buttons stay in sight below it, and so do the lines for messages, which are
    hidden when the dialog opens.
    """
    room = room_for(dialog)
    if max(dialog.height(), dialog.minimumSizeHint().height()) <= room:
        return
    if (
        dialog.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
        and dialog.minimumSizeHint().height() <= room
    ):
        return  # A window of its own, such as the sign-in page: the user sizes it.
    layout = dialog.layout()
    if dialog.minimumSizeHint().height() > room and isinstance(layout, QVBoxLayout):
        _let_scroll(dialog, layout)
    dialog.setMinimumHeight(min(dialog.minimumHeight(), room))
    dialog.resize(dialog.width(), room)
    top = dialog.screen().availableGeometry().top()
    dialog.move(dialog.x(), top)


def _is_hidden(item: QLayoutItem) -> bool:
    return item.widget() is not None and item.widget().isHidden()


def _let_scroll(dialog: QDialog, layout: QVBoxLayout) -> None:
    first, last = 0, layout.count() - 1  # the last one is the line of buttons
    while first < last and _is_hidden(layout.itemAt(first)):
        first += 1
    while last > first and _is_hidden(layout.itemAt(last - 1)):
        last -= 1
    if first == last:
        return
    focus, chain = dialog.focusWidget(), _tab_order(dialog)
    body = QWidget()
    inside = QVBoxLayout(body)
    inside.setContentsMargins(0, 0, 0, 0)
    inside.setSpacing(layout.spacing())
    for _ in range(last - first):
        stretch = layout.stretch(first)
        item = layout.takeAt(first)
        if item.widget() is not None:
            inside.addWidget(item.widget(), stretch)
        elif item.layout() is not None:
            inside.addLayout(item.layout(), stretch)
        else:
            inside.addItem(item)
    area = QScrollArea(dialog)
    area.setObjectName("SmallScreenArea")
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    area.setWidget(body)
    bar = area.verticalScrollBar().sizeHint().width()
    inside.setContentsMargins(0, 0, bar, 0)
    area.setMinimumWidth(body.minimumSizeHint().width() + bar)
    layout.insertWidget(first, area, 1)
    # Qt puts what moves to another parent behind the buttons.
    for before, after in zip(chain, chain[1:]):
        QWidget.setTabOrder(before, after)
    if focus is None or not body.isAncestorOf(focus):
        focus = next((item for item in chain if body.isAncestorOf(item) and not item.isHidden()), None)
    if focus is not None:
        focus.setFocus()
        area.ensureWidgetVisible(focus)


def _tab_order(dialog: QDialog) -> list[QWidget]:
    order, item = [], dialog.nextInFocusChain()
    while item is not None and item is not dialog:
        if item.focusPolicy() & Qt.FocusPolicy.TabFocus:
            order.append(item)
        item = item.nextInFocusChain()
    return order


__all__ = ["fit_to_screen", "room_for"]
