# -*- coding: utf-8 -*-
"""The movements of the app: a spinner, and one picture that fades out.

Both follow "Animation effects" of Windows. Neither makes the user wait: the new screen
is complete and takes clicks and keys from the first moment on.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QLabel, QWidget

from .tokens import COLORS

FADE_MS = 180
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

    def __init__(self, size: int = 20, parent: QWidget | None = None) -> None:
        super().__init__(parent)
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
        painter.setPen(QPen(QColor(COLORS["blue_100"]), width))
        painter.drawEllipse(ring)
        painter.setPen(QPen(
            QColor(COLORS["action_primary"]), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap
        ))
        painter.drawArc(ring, -self.angle * 16, 100 * 16)
        painter.end()


class _FadingPicture(QLabel):
    """A picture above the window that lets every click and key through."""

    def __init__(self, shown: QWidget, window: QWidget) -> None:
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
        self._fade.setDuration(FADE_MS)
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
        _FadingPicture(shown, over.window()).start()


__all__ = ["FADE_MS", "Spinner", "animations_enabled", "fade_out"]
