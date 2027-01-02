# -*- coding: utf-8 -*-
"""The movements of the app: a spinner, a running line, and a picture that fades out.

All follow "Animation effects" of Windows. None makes the user wait: the new screen
is complete and takes clicks and keys from the first moment on.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QLabel, QWidget
from shiboken6 import isValid

from .tokens import COLORS

FADE_MS = 180
PAGE_FADE_MS = 140
DIALOG_FADE_MS = 120
_TURN_MS = 1000
_FRAME_MS = 40


def animations_enabled() -> bool:
    """Whether the user lets Windows show animations (Settings > Accessibility)."""
    if sys.platform != "win32":
        return True
    import ctypes

    enabled = ctypes.c_int(1)
    get_client_area_animation = 0x1042
    ctypes.windll.user32.SystemParametersInfoW(
        get_client_area_animation, 0, ctypes.byref(enabled), 0
    )
    return bool(enabled.value)


class Spinner(QWidget):
    """Turns while it is visible; without animations it is a ring that stands still."""

    def __init__(
        self, size: int = 20, parent: QWidget | None = None, *, on_dark: bool = False
    ) -> None:
        super().__init__(parent)
        self._ring, self._arc = (
            ("menu_item_active", "text_inverse") if on_dark else ("blue_100", "action_primary")
        )
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(_FRAME_MS)
        self._timer.timeout.connect(self._turn)

    def is_turning(self) -> bool:
        return self._timer.isActive()

    def _turn(self) -> None:
        self.angle = (self.angle + 360 * _FRAME_MS // _TURN_MS) % 360
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if animations_enabled():
            self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:
        width = max(2.0, self.width() / 9)
        ring = QRectF(self.rect()).adjusted(width, width, -width, -width)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(COLORS[self._ring]), width))
        painter.drawEllipse(ring)
        painter.setPen(QPen(
            QColor(COLORS[self._arc]), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap
        ))
        painter.drawArc(ring, -self.angle * 16, 100 * 16)
        painter.end()


class RunningLine(QWidget):
    """A thin line with a part that runs along it; without animations it stands still."""

    HEIGHT = 3

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.place = 0.35
        self._timer = QTimer(self)
        self._timer.setInterval(_FRAME_MS)
        self._timer.timeout.connect(self._run)

    def _run(self) -> None:
        self.place = (self.place + _FRAME_MS / _TURN_MS) % 1.0
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if animations_enabled():
            self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(COLORS["blue_100"]))
        part = self.width() * 0.3
        left = self.place * (self.width() + part) - part
        painter.fillRect(QRectF(left, 0, part, self.height()), QColor(COLORS["action_primary"]))
        painter.end()


class DimmedRows(QWidget):
    """Lies over a table whose new rows are on their way: paler, with a running line.

    The old rows can still be read and used; it lets every click through.
    """

    def __init__(self, table: QWidget) -> None:
        super().__init__(table)
        self.setObjectName("DimmedRows")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(table.rect())
        line = RunningLine(self)
        line.setGeometry(0, 0, self.width(), RunningLine.HEIGHT)
        self.show()
        self.raise_()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        paler = QColor(COLORS["surface_page"])
        paler.setAlpha(130)
        painter.fillRect(self.rect(), paler)
        painter.end()


class _FadingPicture(QLabel):
    """A picture above the window that lets every click and key through."""

    def __init__(self, shown: QWidget, window: QWidget, duration: int) -> None:
        super().__init__(
            window,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setPixmap(shown.grab())
        self.setGeometry(shown.mapToGlobal(shown.rect().topLeft()).x(),
                         shown.mapToGlobal(shown.rect().topLeft()).y(),
                         shown.width(), shown.height())
        # The system blends the whole window, so the one below is not painted again.
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(duration)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade.finished.connect(self.close)

    def start(self) -> None:
        self.show()
        self._fade.start()


def fade_out(shown: QWidget, *, over: QWidget) -> None:
    """Let what ``shown`` looks like now fade away over the window that replaces it.

    Call it when ``over`` is visible already; ``shown`` can be hidden right afterwards.
    """
    if animations_enabled():
        _FadingPicture(shown, over.window(), FADE_MS).start()


def fade_in(dialog: QWidget) -> None:
    """Let a window appear; it takes clicks and keys from the first moment on."""
    if not animations_enabled():
        return
    fade = QPropertyAnimation(dialog, b"windowOpacity", dialog)
    fade.setDuration(DIALOG_FADE_MS)
    fade.setStartValue(0.0)
    fade.setEndValue(1.0)
    fade.setEasingCurve(QEasingCurve.Type.OutCubic)
    fade.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)


class PageFade:
    """Keeps what a page looks like now, to let it fade away over its new content.

    Nothing happens without animations, or while the page is not to be seen.
    """

    def __init__(self, page: QWidget) -> None:
        self._picture = None
        if animations_enabled() and page.isVisible() and not page.window().isMinimized():
            self._picture = _FadingPicture(page, page.window(), PAGE_FADE_MS)

    def start(self) -> None:
        if self._picture is not None:
            self._picture.start()

    def cut_short(self) -> None:
        """The page is not in front any more, so its picture must not be either."""
        if self._picture is not None and isValid(self._picture):
            self._picture.close()
        self._picture = None


__all__ = [
    "DIALOG_FADE_MS", "DimmedRows", "FADE_MS", "PAGE_FADE_MS", "PageFade", "RunningLine",
    "Spinner", "animations_enabled", "fade_in", "fade_out",
]
