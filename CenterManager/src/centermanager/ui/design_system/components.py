# -*- coding: utf-8 -*-
"""Named shorthands for the components of ``foundation``."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QLocale, Signal
from PySide6.QtWidgets import QDoubleSpinBox, QWidget

from .foundation import Button, ButtonVariant, Input


class PrimaryButton(Button):
    """The one dark-blue button of a page or dialog."""

    def __init__(self, text: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(text, variant=ButtonVariant.PRIMARY, parent=parent)


class SecondaryButton(Button):
    def __init__(self, text: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(text, variant=ButtonVariant.SECONDARY, parent=parent)


class DangerButton(Button):
    def __init__(self, text: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(text, variant=ButtonVariant.DANGER, parent=parent)


class SearchBar(Input):
    """A search box that can be emptied with one click."""

    text_changed = Signal(str)

    def __init__(self, placeholder: str = "Tìm…", parent: Optional[QWidget] = None) -> None:
        super().__init__(placeholder, clearable=True, parent=parent)
        self.textChanged.connect(self.text_changed.emit)


class AutoClearDoubleSpinBox(QDoubleSpinBox):
    """Double spin box that auto-clears zero on focus and restores on blur."""
    
    def __init__(self, prefix: str = "", suffix: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        if prefix:
            self.setPrefix(prefix)
        if suffix:
            self.setSuffix(suffix)
        self.setRange(0.01, 999999999.99)
        self.setDecimals(0)
        self.setLocale(QLocale(QLocale.Language.Vietnamese, QLocale.Country.Vietnam))
        self.setGroupSeparatorShown(True)
        self.setValue(0.00)
        self.lineEdit().setPlaceholderText("0")
    
    def focusInEvent(self, event):
        if self.value() == 0:
            self.lineEdit().clear()
        else:
            self.lineEdit().selectAll()
        super().focusInEvent(event)
    
    def focusOutEvent(self, event):
        if self.lineEdit().text().strip() == "":
            self.setValue(0)
        super().focusOutEvent(event)
