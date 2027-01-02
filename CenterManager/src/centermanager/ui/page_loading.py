# -*- coding: utf-8 -*-
"""Open a page without freezing the window (D-030, client-server mode).

The shells open every page with ``load_page``. A page names what it is going to read in
``page_reads``. The loader fetches that in a background thread, and only then lets the
page fill itself with its own code, on the GUI thread as ever: the calls it makes find
their answers waiting. Without a loader, as in the local app, the page loads at once.

``page_reads`` is a generator. It yields a list of ``Read`` and gets back their values,
None for one that failed, so that it can name reads which depend on the first ones. The
page's own code must not rely on it: a read it does not name goes to the server directly.

A page that is opened again and for which nothing can have changed is left as it is.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Optional

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from centermanager.client.read_ahead import Answer, Answers, Read, plan, using
from centermanager.core.clock import get_clock
from centermanager.events.server_events import ServerDataChanged
from centermanager.ui.background import run_in_background
from centermanager.ui.design_system.motion import PageFade, RunningLine
from centermanager.ui.design_system.tokens import COLORS, RADIUS, SPACING
from centermanager.ui.view_state import ViewState

if TYPE_CHECKING:
    from centermanager.client import RemoteBackend
    from centermanager.ui.remote_main_window import RemoteMainWindow

logger = logging.getLogger(__name__)

# What is ready sooner than this comes without a line or gray blocks, which would flicker.
SHOW_WAITING_AFTER_MS = 120
# However quiet the server is, older content is read again.
LONGEST_FRESH_SECONDS = 5 * 60
_LOOK_AGAIN_MS = 50

PageReads = Callable[[], Iterator[list[Read]]]


class _Same:
    """The subject of a page that is only read again."""

    def __repr__(self) -> str:
        return "SAME_SUBJECT"


SAME_SUBJECT = _Same()


@dataclass(frozen=True)
class _Marks:
    """Everything that, when it has moved on, makes the content of a page doubtful."""

    writes: int
    failures: int
    day: object
    changes: dict  # by area

    def still_hold(self, now: _Marks, areas) -> bool:
        return (
            (self.writes, self.failures, self.day) == (now.writes, now.failures, now.day)
            and all(self.changes.get(area, 0) == now.changes.get(area, 0) for area in areas)
        )


@dataclass(frozen=True)
class _Content:
    """What a page shows; without ``marks`` it has to be read again in any case."""

    subject: Hashable
    marks: Optional[_Marks] = None
    read_at: float = 0.0


@dataclass
class Quietly:
    """For a loading that the user has not asked for."""

    may_fill: Callable[[], bool]  # asked at the end, when the answers are here
    given_up: Callable[[], None]


@dataclass(eq=False)
class _Loading:
    page: QWidget
    fill: Callable[[], None]
    reads: Optional[PageReads]
    subject: Any  # or a function that tells it, for a page that decides while it is filled
    keeps_content: bool
    quietly: Optional[Quietly]
    part: Optional[QWidget] = None  # if only this much of the page is read
    before: Optional[_Content] = None
    marks: Optional[_Marks] = None
    answers: Answers = field(default_factory=Answers)
    afterwards: list[Callable[[], None]] = field(default_factory=list)

    @property
    def area(self) -> QWidget:
        return self.part or self.page

    def subject_now(self) -> Hashable:
        return self.subject() if callable(self.subject) else self.subject


class _Cover(QWidget):
    """Lies over a page whose content is another student, or nothing yet.

    It is opaque and takes the clicks and keys, so nothing of the old content is to be
    seen or changed under the new name. The gray blocks come a little later.
    """

    def __init__(self, page: QWidget, shown_again: Callable[[QWidget], None]) -> None:
        super().__init__(page)
        self.setObjectName("PageLoadingCover")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._page = page
        self._shown_again = shown_again
        self.has_blocks = False
        page.installEventFilter(self)
        self.setGeometry(page.rect())
        self.show()
        self.cover()

    def cover(self) -> None:
        self.raise_()
        focus = QApplication.focusWidget()
        if focus is not None and self._page.isAncestorOf(focus):
            self.setFocus()

    def show_blocks(self) -> None:
        self.has_blocks = True
        self.update()

    def eventFilter(self, watched, event) -> bool:
        if watched is self._page and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._shown_again(self._page)

    def mousePressEvent(self, event) -> None:
        event.accept()

    def keyPressEvent(self, event) -> None:
        event.accept()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(COLORS["surface_page"]))
        if self.has_blocks:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["gray_200"]))
            for block in self._blocks():
                painter.drawRoundedRect(block, RADIUS["md"], RADIUS["md"])
        painter.end()

    def _blocks(self) -> Iterator[QRect]:
        """A title, a row of cards and the lines of a table, as most pages have them."""
        edge, gap = SPACING["xl"], SPACING["lg"]
        width = self.width() - 2 * edge
        yield QRect(edge, edge, min(320, width), 28)
        top = edge + 28 + gap
        card = (width - 3 * gap) // 4
        for number in range(4):
            yield QRect(edge + number * (card + gap), top, card, 84)
        top += 84 + gap
        while top + 32 <= self.height() - edge:
            yield QRect(edge, top, width, 32)
            top += 32 + SPACING["md"]


class PageLoader(QObject):
    """Loads one page of the main window at a time; a new one replaces the one before."""

    def __init__(self, window: RemoteMainWindow, backend: RemoteBackend, event_bus) -> None:
        super().__init__(window)
        self._window = window
        self._backend = backend
        self._reader = backend.read_ahead()
        self._event_bus = event_bus
        self._changes: dict = {}
        self._loading: Optional[_Loading] = None
        self._quietly: Optional[Quietly] = None
        self._covers: dict[QWidget, tuple[_Cover, _Loading]] = {}
        self._line: Optional[RunningLine] = None
        self._fade: Optional[PageFade] = None
        self._locked = False
        self._stopped = False
        self._waiting_timer = QTimer(self)
        self._waiting_timer.setSingleShot(True)
        self._waiting_timer.setInterval(SHOW_WAITING_AFTER_MS)
        self._waiting_timer.timeout.connect(self._show_waiting)
        event_bus.register(ServerDataChanged, self._on_changed)

    # ---- For the shells ----

    def load(
        self, page: QWidget, fill: Callable[[], None], *, subject: Any = SAME_SUBJECT,
        reads: Optional[PageReads] = None, always: bool = False,
        part: Optional[QWidget] = None,
    ) -> None:
        if self._stopped:
            return
        self._drop()
        content: Optional[_Content] = getattr(page, "_loaded_content", None)
        if subject is SAME_SUBJECT:
            subject = content.subject if content is not None else None
        subject_now = subject() if callable(subject) else subject
        keeps_content = part is None and content is not None and content.subject == subject_now
        if keeps_content:
            self._uncover(page)  # Another subject was opened, and left before it came.
            if not always and self._is_fresh(page, content):
                return
        loading = _Loading(
            page, fill, reads or getattr(page, "page_reads", None), subject,
            keeps_content=keeps_content, quietly=self._quietly, part=part, before=content,
        )
        self._loading = loading
        if loading.quietly is None:
            if not loading.keeps_content:
                self._cover(loading)
            self._lock(page)
            self._waiting_timer.start()
        # Opening "Settings" passes through "Users": only the last page is read.
        QTimer.singleShot(0, self, lambda: self._start(loading))

    def is_loading(self, page: Optional[QWidget] = None) -> bool:
        loading = self._loading
        return loading is not None and (page is None or loading.page is page)

    def after_loading(self, callback: Callable[[], None]) -> None:
        """When the page in front is filled; at once if it is, never if it is left before."""
        if self._loading is None:
            callback()
        else:
            self._loading.afterwards.append(callback)

    def already_filled(self, page: QWidget, subject: Hashable = None) -> None:
        """``page`` has read its content itself."""
        page._loaded_content = _Content(subject)

    @contextmanager
    def quietly(self, may_fill: Callable[[], bool], given_up: Callable[[], None]):
        """What is loaded inside shows no sign of it and gives way to the user."""
        self._quietly = Quietly(may_fill, given_up)
        try:
            yield
        finally:
            self._quietly = None

    def stop(self) -> None:
        """Nothing that is still on its way concerns anybody any more."""
        if not self._stopped:
            self._stopped = True
            self._event_bus.unregister(ServerDataChanged, self._on_changed)
            self._loading = None
            self._waiting_timer.stop()
            self._hide_line()

    # ---- Is it necessary? ----

    def _on_changed(self, event: ServerDataChanged) -> None:
        for area in event.areas:
            self._changes[area] = self._changes.get(area, 0) + 1

    def _marks(self) -> _Marks:
        auth = self._backend.auth
        return _Marks(auth.writes_sent, auth.failures, get_clock().today(), dict(self._changes))

    def _is_fresh(self, page: QWidget, content: _Content) -> bool:
        areas = getattr(page, "SHOWN_AREAS", None)
        return (
            bool(areas) and not getattr(page, "ALWAYS_READ", False)
            and content.marks is not None and content.marks.still_hold(self._marks(), areas)
            and time.monotonic() - content.read_at <= LONGEST_FRESH_SECONDS
            and self._backend.hears_of_changes()
        )

    # ---- Reading ----

    def _is_current(self, loading: _Loading) -> bool:
        return loading is self._loading and isValid(loading.page) and isValid(loading.area)

    def _start(self, loading: _Loading) -> None:
        if not self._is_current(loading):
            return
        loading.marks = self._marks()
        loading.answers = Answers()
        if loading.before is not None:
            # Left before it is filled, the page may be set to something it does not show.
            loading.page._loaded_content = replace(loading.before, marks=None)
        rounds = iter(()) if loading.reads is None else loading.reads()
        self._next_round(loading, rounds, None)

    def _next_round(self, loading: _Loading, rounds: Iterator, values: Optional[list]) -> None:
        try:
            reads = rounds.send(values) if values is not None else next(rounds)
            calls = [plan(read) for read in reads]
        except StopIteration:
            self._fill(loading)
            return
        except Exception:
            # The page then makes its calls itself, and reports what is wrong with them.
            logger.exception("Could not read ahead for %s", type(loading.page).__name__)
            self._fill(loading)
            return
        sent = [call for call in calls if call is not None]

        def arrived(answers: list[Answer]) -> None:
            if not self._is_current(loading):
                return
            self._backend.report(answers)
            loading.answers.add(answers)
            if loading.answers.broken is not None:
                self._fill(loading)
                return
            by_call = {id(answer.call): answer.value for answer in answers}
            self._next_round(loading, rounds, [by_call.get(id(call)) for call in calls])

        def failed(_error: Exception) -> None:
            if self._is_current(loading):
                self._fill(loading)

        if sent:
            run_in_background(
                self._window, lambda: self._reader.fetch(sent), arrived, failed,
                name="page-loading",
            )
        else:
            self._next_round(loading, rounds, [None] * len(calls))

    # ---- Filling the page ----

    def _fill(self, loading: _Loading) -> None:
        if not self._is_current(loading):
            return
        if self._window.visible_page() is not loading.page:
            self._drop()  # Left in a way that loads nothing.
            return
        quietly = loading.quietly
        if quietly is not None and not quietly.may_fill():
            self._loading = None
            quietly.given_up()
            return
        if (
            QApplication.activeModalWidget() is not None
            or QApplication.activePopupWidget() is not None
        ):
            # A menu or dialog speaks of the rows that are there now.
            QTimer.singleShot(_LOOK_AGAIN_MS, self, lambda: self._fill(loading))
            return
        if (
            loading.marks.writes != self._backend.auth.writes_sent
            and loading.answers.broken is None
        ):
            # Something was saved after the answers were asked for.
            self._start(loading)
            return
        page = loading.page
        view = ViewState(page) if loading.keeps_content else None
        self._fade = PageFade(loading.area) if quietly is None else None
        self._loading = None
        self._end_waiting()
        # The labels of the old content are only gone, and the new ones in their places,
        # when Qt has handled what filling the page queues. Until then it stays covered.
        QTimer.singleShot(0, self, lambda: self._uncover(loading.area, loading))
        try:
            with using(loading.answers):
                loading.fill()
        except Exception:
            # As from a click: the pages report their own errors.
            logger.exception("Filling %s failed", type(page).__name__)
            loading.answers.failed = True
        if loading.part is None and isValid(page):
            self._uncover_filled_parts(page)
        if not isValid(page) or self._loading is not None or self._stopped:
            self._end_fade()  # Filling it has led to another page.
            return
        # A page that is made when it is first opened replaces its placeholder.
        filled = self._window.visible_page()
        self._note_content(loading, filled)
        if view is not None:
            view.restore()
        if self._fade is not None and filled.isVisible():
            self._fade.start()
        else:
            self._end_fade()
        for callback in loading.afterwards:
            callback()

    def _note_content(self, loading: _Loading, page: QWidget) -> None:
        subject = loading.subject_now()
        good = (
            not loading.answers.failed
            and self._backend.auth.failures == loading.marks.failures
        )
        if good and loading.part is None:
            page._loaded_content = _Content(subject, loading.marks, time.monotonic())
        elif good and loading.before is not None:
            # The rest of the page is as old as it was.
            page._loaded_content = replace(loading.before, subject=subject)
        elif loading.keeps_content or loading.part is not None:
            page._loaded_content = _Content(subject)
        else:
            # It may be filled in part, or still show what it did before.
            page._loaded_content = None

    # ---- What the user sees meanwhile ----

    def _drop(self) -> None:
        """The user goes elsewhere: what was on its way is of no interest any more."""
        loading, self._loading = self._loading, None
        self._end_fade()
        self._waiting_timer.stop()
        self._hide_line()
        self._unlock()
        if loading is not None and loading.quietly is not None:
            loading.quietly.given_up()

    def _end_fade(self) -> None:
        if self._fade is not None:
            self._fade.cut_short()
            self._fade = None

    def _cover(self, loading: _Loading) -> None:
        """The cover stays until its area is filled, also if the user comes back later."""
        self._covers = {
            area: known for area, known in self._covers.items() if isValid(area)
        }
        area = loading.area
        if area in self._covers:
            cover = self._covers[area][0]
            cover.cover()
        else:
            cover = _Cover(area, self._cover_is_shown)
        self._covers[area] = (cover, loading)

    def _uncover(self, area: QWidget, filled: Optional[_Loading] = None) -> None:
        """With ``filled`` only if the cover does not wait for another loading by now."""
        known = self._covers.get(area)
        if known is not None and filled is not None and known[1] is not filled:
            return
        self._covers.pop(area, None)
        if known is not None and isValid(known[0]):
            area.removeEventFilter(known[0])
            known[0].hide()
            known[0].deleteLater()

    def _uncover_filled_parts(self, page: QWidget) -> None:
        """The tab in front was filled with its page, so nobody else uncovers it.

        A tab behind it was not, and may show another subject: it stays covered until it
        is opened and loaded.
        """
        for area, (_cover, left) in self._covers.items():
            if (
                left.part is not None and left.page is page
                and isValid(area) and area.isVisibleTo(page)
            ):
                # Later, as with the page itself.
                QTimer.singleShot(
                    0, self, lambda area=area, left=left: self._uncover(area, left)
                )

    def _cover_is_shown(self, area: QWidget) -> None:
        """A way to the page that does not load it must not end at an empty cover."""
        QTimer.singleShot(0, self, lambda: self._load_covered(area))

    def _load_covered(self, area: QWidget) -> None:
        known = self._covers.get(area)
        if (
            known is not None and isValid(area) and area.isVisible()
            and self._loading is None and not self._stopped
        ):
            left = known[1]
            self.load(
                left.page, left.fill, subject=left.subject, reads=left.reads,
                always=True, part=left.part,
            )

    def _show_waiting(self) -> None:
        loading = self._loading
        if loading is None or not isValid(loading.area):
            return
        known = self._covers.get(loading.area)
        if known is not None:
            known[0].show_blocks()
            return
        page = loading.page
        self._line = RunningLine(page)
        self._line.setGeometry(0, 0, page.width(), RunningLine.HEIGHT)
        self._line.show()
        self._line.raise_()

    def _hide_line(self) -> None:
        if self._line is not None and isValid(self._line):
            self._line.hide()
            self._line.deleteLater()
        self._line = None

    def _end_waiting(self) -> None:
        self._waiting_timer.stop()
        self._hide_line()
        self._unlock()

    def _lock(self, page: QWidget) -> None:
        lock = getattr(page, "set_write_enabled", None) or getattr(page, "set_editable", None)
        if lock is not None:
            lock(False)
            self._locked = True

    def _unlock(self) -> None:
        if self._locked:
            self._locked = False
            self._window._update_write_buttons()


def _loader_of(widget: QWidget) -> Optional[PageLoader]:
    return getattr(widget.window(), "page_loader", None)


def load_page(
    page: QWidget, fill: Optional[Callable[[], None]] = None, *, subject: Any = SAME_SUBJECT,
    reads: Optional[PageReads] = None, always: bool = False, part: Optional[QWidget] = None,
) -> None:
    """Fill ``page`` with ``fill``, by default its ``refresh``, and its data read before.

    ``subject`` is what the page is about, such as a student: content about another one is
    never shown meanwhile. It can be a function, asked before and after the page is filled;
    without it the page is always about the same. ``always`` reads also if nothing seems
    to have changed.
    ``part`` is the only widget of the page that is filled, such as a tab.
    """
    fill = fill or page.refresh
    loader = _loader_of(page)
    if loader is None:
        fill()
    else:
        loader.load(
            page, fill, subject=subject, reads=reads, always=always, part=part
        )


def is_loading(page: QWidget) -> bool:
    loader = _loader_of(page)
    return loader is not None and loader.is_loading(page)


def reads_in_background(widget: QWidget) -> bool:
    """Whether a page opened from here is shown before its data is there."""
    return _loader_of(widget) is not None


def at_once(*reads: Read) -> Iterator[list[Read]]:
    """The reads of a page that needs only one round."""
    yield list(reads)


def together(reads: list[Read], rounds: Iterator[list[Read]]) -> Iterator[list[Read]]:
    """``rounds`` of a page, with ``reads`` of the caller added to the first one."""
    values: list = []
    added = reads
    first = True
    while True:
        try:
            own = next(rounds) if first else rounds.send(values)
        except StopIteration:
            if added:
                yield added
            return
        got = yield added + own
        values = got[len(added):]
        added, first = [], False


def refresh_page(page: QWidget) -> None:
    """What a "Refresh" button does: read the page again in any case."""
    load_page(page, always=True)


def after_loading(widget: QWidget, callback: Callable[[], None]) -> None:
    """Call back when the page that is being loaded is filled; without one at once."""
    loader = _loader_of(widget)
    if loader is None:
        callback()
    else:
        loader.after_loading(callback)


__all__ = [
    "LONGEST_FRESH_SECONDS", "PageLoader", "Quietly", "Read", "SHOW_WAITING_AFTER_MS",
    "after_loading", "at_once", "is_loading", "load_page", "reads_in_background", "refresh_page",
    "together",
]
