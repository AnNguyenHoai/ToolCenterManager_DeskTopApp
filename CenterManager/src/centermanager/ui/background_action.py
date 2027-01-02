# -*- coding: utf-8 -*-
"""What a click leads to, without freezing the window while the server answers (D-030).

A handler stays one piece of code. It is a generator that yields every service call:

    @in_background("Đang lưu…")
    def _save(self):
        try:
            with based_on(self._student):
                student = yield lambda: self._service.update_student(self._student.id, ...)
        except Exception as exc:
            ...
            return
        self.accept()

In server mode each call is sent from another thread while the window goes on painting.
Until the answer is there the window takes no clicks and keys, so nothing is changed or
sent twice. After a moment the pressed button says what is going on. In the local app, and
where no main window has switched this on, the handler simply runs from start to end.

The yielded code runs on the GUI thread, perhaps several times, until all of its calls are
answered: it should be the calls alone. Opening a dialog that reads first is ``opening``.
Pages are read by ``page_loading``, also after an action.
"""
from __future__ import annotations

import functools
import inspect
import logging
import time
from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from PySide6.QtCore import QEvent, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton, QDialog, QDialogButtonBox, QToolButton, QWidget,
)
from shiboken6 import isValid

from centermanager.ui.find_widgets import widgets_in
from centermanager.client.read_ahead import Answer, Answers, PlannedCall, Read, Replay, using
from centermanager.core.based_on import set_aside, take_up
from centermanager.ui.background import run_in_background, set_waiting
from centermanager.ui.design_system.motion import RunningLine, Spinner, fade_in
from centermanager.ui.design_system.tokens import COLORS, RADIUS, SPACING, TYPOGRAPHY
from centermanager.ui.read_rounds import read_in_rounds

if TYPE_CHECKING:
    from centermanager.client import RemoteBackend

logger = logging.getLogger(__name__)

# What is done sooner than this shows no sign of waiting, which would flicker.
SHOW_WAITING_AFTER_MS = 120
# A new window is on the screen only so long after it was asked for.
_WINDOW_TAKES_MS = 20
READING_TEXT = "Đang tải…"

_backend: Optional[RemoteBackend] = None
# The actions whose answer is on its way.
_unanswered: set[_Action] = set()


def act_in_background(backend: Optional[RemoteBackend]) -> None:
    """From now on actions wait in the background for the server; None ends that."""
    global _backend
    _backend = backend
    for action in tuple(_unanswered):
        action.drop()  # of the session before


@dataclass(frozen=True)
class opening:  # noqa: N801 - reads as a verb where it is yielded
    """Yield it to get the dialog that ``build`` makes.

    ``reads`` names what the dialog reads while it is made, like ``page_reads`` of a page.
    Until that is here, an empty dialog with gray blocks stands for it; closing that one
    ends the action. Without a ``title`` nothing is opened, only waited for.
    """

    build: Callable[[], Any]
    reads: Callable[[], Iterator[list[Read]]]
    title: Optional[str] = ""
    size: tuple[int, int] = (640, 480)


def in_background(
    text: Optional[str] = None, *, done: Optional[str] = None, button: Optional[str] = None,
    locks: bool = True,
):
    """For a method of a widget, written as a generator.

    ``text`` is what the button says meanwhile; leave it out if nothing is saved.
    ``done`` is shown for a moment after the save, if the handler itself says nothing.
    ``button`` names the attribute with the button, if it is not the one that was clicked.
    Without ``locks`` the user can go on, and a second start replaces the first one.
    """

    def decorate(function):
        names = list(inspect.signature(function).parameters.values())[1:]
        takes_all = any(name.kind is name.VAR_POSITIONAL for name in names)
        positional = sum(
            name.kind in (name.POSITIONAL_ONLY, name.POSITIONAL_OR_KEYWORD) for name in names
        )

        @functools.wraps(function)
        def start(self, *args, **kwargs):
            if not takes_all:
                args = args[:positional]  # A clicked button says whether it is checked.
            if _backend is None:
                return run_at_once(function(self, *args, **kwargs))
            pressed = getattr(self, button) if button else _pressed_button(self)
            _start(
                self, function.__name__, lambda: function(self, *args, **kwargs),
                text, pressed, locks, done,
            )
            return None

        return start

    return decorate


def _start(
    owner: QWidget, name: str, steps: Callable[[], Generator], text: Optional[str],
    button: Optional[QAbstractButton], locks: bool, done: Optional[str] = None,
) -> None:
    running: dict = owner.__dict__.setdefault("_background_actions", {})
    before = running.get(name)
    if before is not None and before.is_waiting():
        if locks:
            return
        before.drop()
    running[name] = action = _Action(owner, _backend, text, button, locks, done)
    action.start(steps())


def fill_when_read(
    widget: QWidget, fill: Callable[[], object],
    reads: Optional[Callable[[], Iterator[list[Read]]]] = None,
) -> None:
    """``fill`` a dialog, or a part of it, after its data has come.

    Without ``reads`` it starts again for each call it makes, so it must not mind that.
    """
    if _backend is None:
        fill()
        return

    def steps():
        yield fill if reads is None else opening(fill, reads, title=None)

    _start(widget, "fill", steps, None, None, locks=True)


def act(owner: QWidget, steps: Callable[[], Generator]) -> None:
    """``in_background`` for a function without a widget of its own, on behalf of ``owner``."""
    if _backend is None:
        run_at_once(steps())
    else:
        _start(owner, steps.__qualname__, steps, None, None, locks=True)


def run_at_once(steps: Generator) -> Any:
    """What the handler returns, after all its calls."""
    try:
        request = next(steps)
        while True:
            try:
                value = request.build() if isinstance(request, opening) else request()
            except Exception as exc:
                request = steps.throw(exc)
            else:
                request = steps.send(value)
    except StopIteration as end:
        return end.value


def _pressed_button(owner: QWidget) -> Optional[QAbstractButton]:
    pressed = owner.sender()
    if isinstance(pressed, QDialogButtonBox):
        pressed = next((
            button for button in pressed.buttons()
            if pressed.buttonRole(button) == QDialogButtonBox.ButtonRole.AcceptRole
        ), None)
    if not isinstance(pressed, QAbstractButton):
        # Connected through a lambda. The click has given the button the focus in its window.
        pressed = owner.window().focusWidget()
    return pressed if isinstance(pressed, QAbstractButton) and not pressed.isCheckable() else None


class _Action:
    """One run of a handler."""

    def __init__(
        self, owner: QWidget, backend: RemoteBackend, text: Optional[str],
        button: Optional[QAbstractButton], locks: bool, done: Optional[str],
    ) -> None:
        self._done = done
        self._has_saved = self._has_failed = False
        self._owner = owner
        self._backend = backend
        self._reader = backend.read_ahead()
        self._text = text
        self._locks = locks
        self._sign = _WaitingSign(owner.window(), text, button, locks)
        self._steps: Optional[Generator] = None
        self._rows = None  # of the ``based_on`` block that the handler is in
        self._waits_for: Optional[object] = None

    def start(self, steps: Generator) -> None:
        self._steps = steps
        self._go_on(lambda: next(steps))

    def is_waiting(self) -> bool:
        return self._waits_for is not None

    def drop(self) -> None:
        """Nobody waits for the rest any more."""
        self._wait_for(None)
        if self._steps is not None:
            self._steps.close()

    # ---- The handler ----

    def _go_on(self, step: Callable[[], Any]) -> None:
        outside = set_aside()
        take_up(self._rows)
        try:
            request = step()
        except StopIteration:
            if self._done and self._has_saved and not self._has_failed:
                _DoneNote.show_on(self._owner, self._done)
            return
        finally:
            self._rows = set_aside()
            take_up(outside)
        if isinstance(request, opening):
            self._open(request)
        else:
            self._call(request, [])

    def _wait_for(self, what: Optional[object]) -> None:
        self._waits_for = what
        if what is None:
            _unanswered.discard(self)
        else:
            _unanswered.add(self)
        if self._locks:
            set_waiting(self, what is not None)
        if what is None:
            self._sign.take_away()
        else:
            self._sign.put_up()

    def _is_current(self, what: object) -> bool:
        if self._waits_for is not what:
            return False
        if _backend is self._backend and isValid(self._owner):
            return True
        self.drop()  # The user has signed out or closed the window.
        return False

    # ---- Calls ----

    def _call(self, calls: Callable[[], Any], answers: list[Answer]) -> None:
        outside = set_aside()
        take_up(self._rows)
        try:
            with using(Replay(answers)):
                value = calls()
        except PlannedCall as planned:
            missing = planned.call
        except Exception as exc:
            error = exc
            self._has_failed = True
            take_up(outside)
            self._go_on(lambda: self._steps.throw(error))
            return
        else:
            if any(item.call.changes_data and item.error is None for item in answers):
                self._has_saved = True
            take_up(outside)
            self._go_on(lambda: self._steps.send(value))
            return
        finally:
            take_up(outside)
        waiting = object()
        self._wait_for(waiting)

        def arrived(answer: Answer) -> None:
            if self._is_current(waiting):
                self._wait_for(None)
                self._call(calls, [*answers, answer])

        def orphaned(_error, _answer) -> None:
            logger.warning("The screen of %s was gone before the answer", missing.method)
            self.drop()

        run_in_background(
            self._owner, lambda: self._reader.fetch([missing])[0], arrived,
            lambda error: arrived(Answer(missing, error=error)),
            started_by_user=self._text if missing.changes_data else None,
            orphaned=orphaned,
            name="action",
        )

    # ---- Dialogs ----

    def _open(self, request: opening) -> None:
        waiting = object()
        self._wait_for(waiting)
        answers = Answers()
        stand_in = None
        if request.title is not None:
            stand_in = _StandIn(self._owner.window(), request.title, request.size)
            stand_in.rejected.connect(
                lambda: self.drop() if self._waits_for is waiting else None
            )

        def build() -> None:
            if not self._is_current(waiting):
                return
            self._wait_for(None)
            try:
                with using(answers):
                    dialog = request.build()
            except Exception as exc:
                error, dialog = exc, None
                step = lambda: self._steps.throw(error)  # noqa: E731
            else:
                step = lambda: self._steps.send(dialog)  # noqa: E731
            if stand_in is not None:
                if stand_in.isVisible():
                    stand_in.hand_over_to(dialog)
                stand_in.leave_soon()
            self._go_on(step)

        read_in_rounds(
            self._owner, self._backend, self._reader, request.reads, answers,
            is_current=lambda: self._is_current(waiting), done=build, name="action",
        )


class _StandIn(QDialog):
    """Stands for a dialog whose data is on its way."""

    def __init__(self, window: QWidget, title: str, size: tuple[int, int]) -> None:
        super().__init__(window)
        self.setObjectName("DialogStandIn")
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(*size)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self.show)
        self._timer.start(SHOW_WAITING_AFTER_MS - _WINDOW_TAKES_MS)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        fade_in(self)

    def hand_over_to(self, dialog: object) -> None:
        """The dialog takes this place at once; fading in again would flicker."""
        if isinstance(dialog, QWidget):
            dialog.setProperty("replacesStandIn", True)

    def leave_soon(self) -> None:
        """Queued, so the dialog is there before its stand-in goes."""
        self._timer.stop()
        QTimer.singleShot(0, self, self._leave)

    def _leave(self) -> None:
        self.blockSignals(True)
        self.close()
        self.deleteLater()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(COLORS["surface_card"]))
        paint_gray_form(painter, self.rect())
        painter.end()


def paint_gray_form(painter: QPainter, area: QRect) -> None:
    """Labels with fields, and a button at the lower right."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(COLORS["gray_200"]))
    edge, gap, line = SPACING["xl"], SPACING["lg"], 32
    label = min(140, area.width() // 4)
    top = edge
    while top + line <= area.height() - edge - line - gap:
        painter.drawRoundedRect(QRect(edge, top + 8, label, 16), RADIUS["sm"], RADIUS["sm"])
        painter.drawRoundedRect(
            QRect(edge + label + gap, top, area.width() - 2 * edge - label - gap, line),
            RADIUS["md"], RADIUS["md"],
        )
        top += line + gap
    painter.drawRoundedRect(
        QRect(area.width() - edge - 110, area.height() - edge - line, 110, line),
        RADIUS["md"], RADIUS["md"],
    )


class _Shield(QWidget):
    """Lies over a window, not to be seen, and takes the clicks and keys.

    Its fields keep what was entered and look as before. A dialog cannot be closed
    either: what became of the save would then be unknown.
    """

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self.setObjectName("ActionShield")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._window = window
        self._focus = window.focusWidget()
        window.installEventFilter(self)
        self.setGeometry(window.rect())
        self.show()
        self.raise_()
        self.setFocus()

    def leave(self) -> None:
        self._window.removeEventFilter(self)
        had_focus = self.hasFocus() or self._window.focusWidget() is self
        # Before hiding: that would move the focus on as the Tab key does, which selects
        # the whole text of a field, and the next key would replace it.
        if had_focus and self._focus is not None and isValid(self._focus):
            self._focus.setFocus()
        self.hide()
        self.deleteLater()

    def eventFilter(self, watched, event) -> bool:
        if watched is self._window:
            if event.type() == QEvent.Type.Resize:
                self.setGeometry(watched.rect())
            elif event.type() == QEvent.Type.Close and isinstance(watched, QDialog):
                event.ignore()
                return True
        return super().eventFilter(watched, event)

    def event(self, event) -> bool:
        if event.type() in (
            QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonDblClick, QEvent.Type.Wheel, QEvent.Type.KeyPress,
            QEvent.Type.KeyRelease, QEvent.Type.ShortcutOverride, QEvent.Type.ContextMenu,
        ):
            event.accept()
            return True
        return super().event(event)


class _WaitingNote(QWidget):
    """The running line of a window and, for an action without a button, what goes on."""

    def __init__(self, window: QWidget, text: Optional[str]) -> None:
        super().__init__(window)
        self.setObjectName("ActionWaitingNote")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.text = text
        line = RunningLine(self)
        line.setGeometry(0, 0, window.width(), RunningLine.HEIGHT)
        self.setGeometry(0, 0, window.width(), 44 if text else RunningLine.HEIGHT)
        self.show()
        self.raise_()

    def paintEvent(self, _event) -> None:
        if self.text:
            _paint_pill(self, self.text, "action_primary", "blue_100")


class _DoneNote(QWidget):
    """Says for a moment that something was saved."""

    STAYS_MS = 2500

    def __init__(self, window: QWidget, text: str) -> None:
        super().__init__(window)
        self.setObjectName("ActionDoneNote")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.text = text
        self.setGeometry(0, 0, window.width(), 44)
        self.show()
        self.raise_()
        QTimer.singleShot(self.STAYS_MS, self, self.deleteLater)

    @classmethod
    def show_on(cls, owner: QWidget, text: str) -> None:
        window = owner.window()
        while not window.isVisible() and window.parentWidget() is not None:
            window = window.parentWidget().window()  # The dialog has closed.
        if not window.isVisible():
            return
        for before in widgets_in(window, cls):
            before.hide()
            before.deleteLater()
        cls(window, text)

    def paintEvent(self, _event) -> None:
        _paint_pill(self, self.text, "state_success", "state_success_bg")


def _paint_pill(widget: QWidget, text: str, color: str, surface: str) -> None:
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    font = painter.font()
    font.setPixelSize(TYPOGRAPHY["body"])
    painter.setFont(font)
    width = painter.fontMetrics().horizontalAdvance(text) + 2 * SPACING["lg"]
    pill = QRect((widget.width() - width) // 2, 10, width, 30)
    painter.setPen(QColor(COLORS[color]))
    painter.setBrush(QColor(COLORS[surface]))
    painter.drawRoundedRect(pill, 15, 15)
    painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()


class _WaitingSign:
    """Everything that shows and protects the waiting of one action."""

    def __init__(
        self, window: QWidget, text: Optional[str], button: Optional[QAbstractButton],
        locks: bool,
    ) -> None:
        self._window, self._text, self._locks = window, text, locks
        self._button = button if text and button is not None else None
        self._button_was: Optional[tuple[str, int, bool]] = None
        self._spinner: Optional[Spinner] = None
        self._shield: Optional[_Shield] = None
        self._note: Optional[_WaitingNote] = None
        self._since: Optional[float] = None
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._show)

    def put_up(self) -> None:
        if self._shield is not None or not isValid(self._window):
            return
        if self._locks:
            self._shield = _Shield(self._window)
        if self._since is None:
            self._since = time.monotonic()
        # An action of several calls waits once for the user.
        left = SHOW_WAITING_AFTER_MS - (time.monotonic() - self._since) * 1000
        if left > 0:
            self._timer.start(round(left))
        else:
            self._show()

    def _show(self) -> None:
        if not isValid(self._window):
            return
        button = self._button
        if button is None or not isValid(button) or not button.isVisible():
            self._note = _WaitingNote(self._window, self._text)
            return
        self._button_was = (button.text(), button.minimumWidth(), button.isEnabled())
        button.setText(self._text)
        button.setMinimumWidth(max(button.width(), button.sizeHint().width() + 40))
        button.setEnabled(False)
        if not isinstance(button, QToolButton):
            self._spinner = Spinner(16, button)
            self._spinner.move(10, (button.height() - 16) // 2)
            self._spinner.show()

    def take_away(self) -> None:
        self._timer.stop()
        for item in (self._spinner, self._note):
            if item is not None and isValid(item):
                item.hide()
                item.deleteLater()
        self._spinner = self._note = None
        if self._button_was is not None and isValid(self._button):
            text, width, enabled = self._button_was
            self._button.setText(text)
            self._button.setMinimumWidth(width)
            self._button.setEnabled(enabled)
        self._button_was = None
        if self._shield is not None and isValid(self._shield):
            self._shield.leave()
        self._shield = None


__all__ = [
    "READING_TEXT", "SHOW_WAITING_AFTER_MS", "act", "act_in_background", "fill_when_read",
    "in_background", "opening", "run_at_once",
]
