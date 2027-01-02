# -*- coding: utf-8 -*-
"""What every page is built of: its head, its notices and its "Khác" menu."""
from __future__ import annotations

from collections.abc import Callable
from typing import Optional, Union

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QWidget,
)

from .desktop import ElidedLabel, set_role
from .foundation import Badge, BadgeTone, Button, ButtonVariant, ComponentSize
from .tokens import COLORS, COMPONENT_METRICS, CONTROL_SIZES, RADIUS, SPACING


class MoreButton(Button):
    """"Khác": the actions of a page that are seldom needed."""

    def __init__(self, text: str = "Khác", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, variant=ButtonVariant.SECONDARY, parent=parent)
        self.actions_menu = QMenu(self)
        self.setMenu(self.actions_menu)
        self.setToolTip("Các việc khác")

    def add(self, text: str, callback: Optional[Callable[[], None]] = None) -> QAction:
        action = self.actions_menu.addAction(text)
        if callback is not None:
            action.triggered.connect(lambda _checked=False: callback())
        return action

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(hint.width() + SPACING["lg"], hint.height())


_SHORTEST_TITLE = 110


class HeadBar(QWidget):
    """What a page puts into the line of its name: a short note, its buttons, "Khác".

    A page below the head of its workspace has one as ``head_bar``; the head shows it
    while the page is open (``WorkspaceHeader.follow``).
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(SPACING["md"])
        self.note_label = ElidedLabel("", parent=self)
        set_role(self.note_label, "quiet")
        self._row.addWidget(self.note_label)
        self._row.addStretch(1)
        self._more: Optional[MoreButton] = None

    def set_note(self, text: str) -> None:
        self.note_label.setText(text)

    def add(self, widget: QWidget) -> QWidget:
        """Put a button or a select at the right, before "Khác"."""
        at = self._row.indexOf(self._more) if self._more is not None else self._row.count()
        self._row.insertWidget(at, widget)
        return widget

    @property
    def more(self) -> MoreButton:
        """The "Khác" menu; it comes into being with its first entry."""
        if self._more is None:
            self._more = MoreButton(parent=self)
            self._row.addWidget(self._more)
        return self._more


class PageHead(QWidget):
    """One line: back, the name of the page, its state, and its buttons at the right."""

    back_clicked = Signal()

    def __init__(
        self, title: str, *, back: Optional[str] = None, parent: Optional[QWidget] = None
    ) -> None:
        """``back`` says where the back button leads; without it there is none."""
        super().__init__(parent)
        self.setObjectName("PageHead")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(SPACING["md"])
        self.setMinimumHeight(38)

        self.back_button: Optional[QPushButton] = None
        if back is not None:
            self.back_button = Button("‹", variant=ButtonVariant.SECONDARY, parent=self)
            self.back_button.setFixedWidth(38)
            self.back_button.setAccessibleName(back)
            self.back_button.setToolTip(back)
            self.back_button.clicked.connect(self.back_clicked)
            self._row.addWidget(self.back_button)
        self.title_label = ElidedLabel(title, parent=self)
        set_role(self.title_label, "pageTitle")
        self._keep_title()
        self._row.addWidget(self.title_label)
        self.status_badge = Badge("", parent=self)
        self.status_badge.hide()
        self._row.addWidget(self.status_badge)
        self.bar = HeadBar(self)
        self._row.addWidget(self.bar, 1)

    def add_beside_title(self, widget: QWidget) -> QWidget:
        """Something that says what the page is about, such as a period to choose."""
        self._row.insertWidget(self._row.indexOf(self.bar), widget)
        return widget

    def set_title(self, title: str) -> None:
        self.title_label.setText(title)
        self._keep_title()

    def _keep_title(self) -> None:
        """The line may cut a long name short, but not leave out a name such as "Chi"."""
        self.title_label.ensurePolished()
        self.title_label.setMinimumWidth(
            min(self.title_label.sizeHint().width(), _SHORTEST_TITLE))

    def set_status(self, text: str, tone: Union[BadgeTone, str] = BadgeTone.NEUTRAL) -> None:
        self.status_badge.set_tone(tone)
        self.status_badge.setText(text)
        self.status_badge.setVisible(bool(text))

    def set_note(self, text: str) -> None:
        self.bar.set_note(text)

    def add(self, widget: QWidget) -> QWidget:
        """Put a button or a select at the right, before "Khác"."""
        return self.bar.add(widget)

    @property
    def more(self) -> MoreButton:
        return self.bar.more


class NoticeStrip(QFrame):
    """Says what has happened and offers to deal with it."""

    action_clicked = Signal()

    _TONES = {
        "attention": ("state_warning_bg", "state_warning", "action_accent"),
        "danger": ("state_danger_bg", "state_danger", "state_danger"),
        "info": ("state_info_bg", "state_info", "action_primary"),
    }

    def __init__(
        self, text: str = "", action_text: str = "", *, tone: str = "attention",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("NoticeStrip")
        background, foreground, button = (COLORS[name] for name in self._TONES[tone])
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING["lg"], SPACING["sm"], SPACING["sm"], SPACING["sm"])
        row.setSpacing(SPACING["md"])
        self.label = QLabel(text, self)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        row.addWidget(self.label, 1)
        self.action_button = Button(action_text, size=ComponentSize.SMALL, parent=self)
        self.action_button.setObjectName("NoticeStripAction")
        self.action_button.clicked.connect(self.action_clicked)
        self.action_button.setVisible(bool(action_text))
        row.addWidget(self.action_button)
        self.setStyleSheet(f"""
            QFrame#NoticeStrip {{
                background: {background}; border: none; border-radius: {RADIUS['md']}px;
            }}
            QFrame#NoticeStrip QLabel {{ color: {foreground}; }}
        """)
        self.action_button.setStyleSheet(
            self.action_button.styleSheet()
            + f"QPushButton {{ background: {button}; border-color: {button}; }}"
            f"QPushButton:hover {{ background: {foreground}; border-color: {foreground}; }}"
        )

    def say(self, text: str, action_text: str = "") -> None:
        self.label.setText(text)
        self.action_button.setText(action_text)
        self.action_button.setAccessibleName(action_text)
        self.action_button.setVisible(bool(action_text))
        self.setVisible(bool(text))


class FactLine(QWidget):
    """The few facts of a record in one line: a quiet name, then the value."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(SPACING["sm"])
        self._row.addStretch(1)

    def add(self, name: str, *, share: int = 0) -> QLabel:
        """Returns the label of the value. ``share``: it may be long and gives way first."""
        if self._row.count() > 1:
            self._row.insertSpacing(self._row.count() - 1, SPACING["xl"])
        self._row.insertWidget(self._row.count() - 1, set_role(QLabel(name, self), "quiet"))
        value = ElidedLabel("", parent=self)
        self._row.insertWidget(self._row.count() - 1, value, share)
        return value

    def add_widget(self, widget: QWidget) -> QWidget:
        """Something small right behind the last value."""
        self._row.insertWidget(
            self._row.count() - 1, widget, 0, Qt.AlignmentFlag.AlignVCenter
        )
        return widget


class Segments(QFrame):
    """A few views of the same list side by side, one of them chosen."""

    changed = Signal()

    def __init__(self, name: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("Segments")
        self.setAccessibleName(name)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(1, 1, 1, 1)
        self._row.setSpacing(0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._data: list[object] = []
        self._group.idClicked.connect(lambda _index: self.changed.emit())
        height = CONTROL_SIZES["md"]["height"] - 4
        self.setStyleSheet(f"""
            QFrame#Segments {{
                border: 1px solid {COLORS['border_strong']}; border-radius: {RADIUS['md']}px;
            }}
            QFrame#Segments QPushButton {{
                background: {COLORS['surface_page']}; color: {COLORS['text_primary']};
                border: 2px solid transparent; border-radius: {RADIUS['sm']}px;
                padding: 0 {SPACING['md']}px; min-height: {height - 4}px; max-height: {height - 4}px;
            }}
            QFrame#Segments QPushButton:hover {{ background: {COLORS['surface_hover']}; }}
            QFrame#Segments QPushButton:checked {{
                background: {COLORS['brand_blue_900']}; color: {COLORS['text_inverse']};
                font-weight: 600;
            }}
            QFrame#Segments QPushButton:focus {{ border-color: {COLORS['focus_ring']}; }}
        """)

    def add(self, text: str, data: object, *, hidden: bool = False) -> QPushButton:
        """``hidden``: only shown while it is chosen, from somewhere else."""
        button = QPushButton(text, self)
        button.setCheckable(True)
        button.setProperty("onlyWhileChosen", hidden)
        button.setVisible(not hidden)
        self._group.addButton(button, len(self._data))
        self._data.append(data)
        self._row.addWidget(button)
        if len(self._data) == 1:
            button.setChecked(True)
        button.toggled.connect(
            lambda chosen: button.setVisible(chosen or not button.property("onlyWhileChosen"))
        )
        return button

    def button(self, data: object) -> QPushButton:
        return self._group.button(self._data.index(data))

    def current(self) -> object:
        return self._data[self._group.checkedId()]

    def choose(self, data: object) -> None:
        """As a click would, but without telling anybody."""
        self.button(data).setChecked(True)


def page_margins() -> tuple[int, int, int, int]:
    """Left, top, right and bottom of a page below the head of the window."""
    side = COMPONENT_METRICS["page_margin"]
    return side, SPACING["sm"], side, SPACING["md"]


__all__ = [
    "FactLine", "HeadBar", "MoreButton", "NoticeStrip", "PageHead", "Segments", "page_margins",
]
