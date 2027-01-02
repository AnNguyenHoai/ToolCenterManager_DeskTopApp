"""Watches what the user sees from a click until everything is done (Issue #142)."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog
from shiboken6 import isValid

from centermanager.ui import background_action
from centermanager.ui.find_widgets import top_level_widgets
from desktop_app import DesktopApp, until

LATEST_SIGN = 150  # ms
LONGEST_FREEZE = 200  # ms


@dataclass
class Seen:
    """One action, as the user saw it."""

    name: str
    sign: str = ""  # what showed that it goes on
    signed_after: float = 0.0  # ms, until that sign or, without one, the result
    freeze: float = 0.0  # ms, the longest time in which the window did not answer
    total: float = 0.0  # ms
    calls: list[str] = field(default_factory=list)

    @property
    def is_quick(self) -> bool:
        return self.signed_after <= LATEST_SIGN and self.freeze <= LONGEST_FREEZE


class Watch:
    """``does`` and ``opens`` are the clicks; all of them go into ``seen``."""

    def __init__(self, app: DesktopApp) -> None:
        self.app = app
        self.seen: dict[str, Seen] = {}
        self._now: Seen | None = None
        self._started = self._beat = 0.0
        self._first_call = 0
        self._timer = QTimer()
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(2)
        self._timer.timeout.connect(self._look)
        app.waits_after_clicks = False

    # ----- The user -----

    def does(self, name: str, press: Callable[[], object]) -> None:
        """An action on a page or in an open dialog, until nothing is on its way."""
        self._begin(name)
        press()
        self._until_done()
        self._end()

    def opens(
        self, name: str, press: Callable[[], object], dialog_class: type[QDialog],
        act: Callable = QDialog.reject,
    ) -> None:
        """A dialog that opens, in which the user then does ``act``."""
        opened = []

        def work(dialog) -> None:
            opened.append(dialog)
            self._end()
            try:
                act(dialog)
            finally:
                self._go_on()  # the page behind is read again

        self.app.answer(dialog_class, work)
        self._begin(name)
        press()
        until(lambda: opened or self.app.errors)
        self._until_done()
        self._end()

    def confirms(self, dialog) -> None:
        """The user says yes; the time to read the question does not count."""
        self._now.sign = ""
        self._now.signed_after = 0.0
        self._started = self._beat = time.perf_counter()
        dialog.primary_button.click()

    # ----- The clock -----

    def _begin(self, name: str) -> None:
        assert name not in self.seen, name
        self.app.settle()
        self._first_call = len(self.app.transport.sent)
        self._now = self.seen[name] = Seen(name)
        self._started = self._beat = time.perf_counter()
        self._timer.start()

    def _until_done(self) -> None:
        sent = self.app.transport.sent
        until(lambda: self.app.errors or len(sent) > self._first_call)
        self.app.settle()

    def _look(self) -> None:
        now, before = time.perf_counter(), self._beat
        self._now.freeze = max(self._now.freeze, (now - before) * 1000)
        if not self._now.sign and not self._now.total:
            self._now.sign = self._sign()
            if self._now.sign:
                self._now.signed_after = (now - self._started) * 1000
        self._beat = time.perf_counter()

    def _end(self) -> None:
        if not self._timer.isActive():
            return
        self._look()
        self._timer.stop()
        now = self._now
        if not now.total:
            now.total = (time.perf_counter() - self._started) * 1000
            now.signed_after = now.signed_after or now.total
            now.calls = self.app.transport.sent[self._first_call:]

    def _go_on(self) -> None:
        self._beat = time.perf_counter()
        self._timer.start()

    def _sign(self) -> str:
        for window in top_level_widgets():
            if window.objectName() == "DialogStandIn" and window.isVisible():
                return "hộp thoại khung xám"
        for action in background_action._unanswered:
            sign = action._sign
            if sign._button_was is not None and sign._button.isVisible():
                return f"nút “{sign._button.text()}”"
            if sign._note is not None and sign._note.isVisible():
                return f"vạch chạy, “{sign._note.text}”" if sign._note.text else "vạch chạy"
        loader = self.app.window.page_loader
        if loader._line is not None and isValid(loader._line) and loader._line.isVisible():
            dims = loader._line.objectName() == "DimmedRows"
            return "bảng mờ, vạch chạy" if dims else "vạch chạy"
        if any(isValid(known[0]) and known[0].isVisible() for known in loader._covers.values()):
            return "khung xám"
        return ""
