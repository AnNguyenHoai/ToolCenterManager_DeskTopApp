# -*- coding: utf-8 -*-
"""Date and time boxes that can be empty (BUG-039).

A plain ``QDateEdit`` always holds a date. A form that opened a row without one showed
a made-up value and saved it. These boxes show nothing and return ``None`` until the
user enters a value.
"""
from __future__ import annotations

from datetime import date, time
from typing import Callable, Optional

from PySide6.QtCore import QDate, Qt, QTime
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDateEdit, QDateTimeEdit, QLineEdit, QStyle, QTimeEdit

from centermanager.core.clock import get_clock

# Qt shows this text instead of the lowest value; an empty text would switch that off.
_BLANK = " "
_STEP_KEYS = (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown)
_CLEAR_KEYS = (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)


class _OptionalEdit:
    """What both boxes share. The box is empty until something sets or enters a value."""

    _clear_action: Optional[QAction] = None

    def _start_empty(self, clearable: bool) -> None:
        self._empty = False
        self._changing = False
        self.dateTimeChanged.connect(self._on_value_changed)
        if clearable:
            icon = self.style().standardIcon(QStyle.StandardPixmap.SP_LineEditClearButton)
            self._clear_action = self.lineEdit().addAction(
                icon, QLineEdit.ActionPosition.TrailingPosition
            )
            self._clear_action.setToolTip("Để trống")
            self._clear_action.triggered.connect(lambda: self.set_value(None))
        self.set_value(None)

    def is_empty(self) -> bool:
        return self._empty

    def set_value(self, value) -> None:
        """Show ``value``; ``None`` empties the box."""
        self._changing = True
        try:
            if value is None:
                self.setDateTime(self.minimumDateTime())
            else:
                self._show_value(value)
        finally:
            self._changing = False
        self._set_empty(value is None)

    def _set_empty(self, empty: bool) -> None:
        self._empty = empty
        self.setSpecialValueText(_BLANK if empty else "")
        if self._clear_action is not None:
            self._clear_action.setVisible(not empty)

    def _on_value_changed(self, *_value) -> None:
        if self._empty and not self._changing:
            self._set_empty(False)

    def _begin(self) -> None:
        """Start from a usual value, so that typing changes one part of it at a time."""
        self.set_value(self._suggested())
        self.setSelectedSection(self.sectionAt(0))

    def keyPressEvent(self, event) -> None:
        if self._empty and not self.isReadOnly():
            if event.key() in _STEP_KEYS:
                self._begin()
                return
            if event.text().isdigit():
                self._begin()
        elif (
            self._clear_action is not None
            and event.key() in _CLEAR_KEYS
            and self.lineEdit().selectedText() == self.text()
        ):
            self.set_value(None)
            return
        super().keyPressEvent(event)

    def sizeHint(self):
        return self._with_clear_button(super().sizeHint())

    def minimumSizeHint(self):
        return self._with_clear_button(super().minimumSizeHint())

    def _with_clear_button(self, size):
        if self._clear_action is not None:
            size.setWidth(size.width() + size.height())
        return size

    def stepBy(self, steps: int) -> None:
        if self._empty:
            self._begin()
            return
        super().stepBy(steps)

    def stepEnabled(self):
        if self._empty and not self.isReadOnly():
            return QDateTimeEdit.StepEnabledFlag.StepUpEnabled
        return super().stepEnabled()

    def wheelEvent(self, event) -> None:
        # Scrolling past the box must not fill it in.
        if self._empty:
            event.ignore()
            return
        super().wheelEvent(event)


class OptionalDateEdit(_OptionalEdit, QDateEdit):
    """``suggest`` gives the date the calendar and the keyboard start from."""

    def __init__(
        self, parent=None, *, suggest: Optional[Callable[[], date]] = None, clearable: bool = True
    ) -> None:
        super().__init__(parent)
        self._suggest = suggest
        self.setCalendarPopup(True)
        self.setDisplayFormat("dd/MM/yyyy")
        self._start_empty(clearable)

    def value(self) -> Optional[date]:
        return None if self._empty else self.date().toPython()

    def setDate(self, value) -> None:  # noqa: N802 (Qt name)
        super().setDate(value)
        self._on_value_changed()

    def _show_value(self, value: date) -> None:
        super().setDate(QDate(value.year, value.month, value.day))

    def _suggested(self) -> date:
        return self._suggest() if self._suggest is not None else get_clock().today()

    def mousePressEvent(self, event) -> None:
        super().mousePressEvent(event)
        if self._empty and self.calendarWidget().isVisible():
            suggested = self._suggested()
            self.calendarWidget().setCurrentPage(suggested.year, suggested.month)


class OptionalTimeEdit(_OptionalEdit, QTimeEdit):
    """A time that may be missing. Once it is entered it cannot be emptied again."""

    def __init__(self, parent=None, *, suggest: time) -> None:
        super().__init__(parent)
        self._suggest = suggest
        self.setDisplayFormat("HH:mm")
        self._start_empty(clearable=False)

    def value(self) -> Optional[time]:
        return None if self._empty else self.time().toPython()

    def setTime(self, value) -> None:  # noqa: N802 (Qt name)
        super().setTime(value)
        self._on_value_changed()

    def _show_value(self, value: time) -> None:
        super().setTime(QTime(value.hour, value.minute, value.second))

    def _suggested(self) -> time:
        return self._suggest
