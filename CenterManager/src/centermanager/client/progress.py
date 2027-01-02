# -*- coding: utf-8 -*-
"""How far a file is on its way, for the line that the user sees.

The screen starts a transfer in a thread of its own and calls a service there, which
knows nothing of screens. So whoever wants to be told says so for its thread.
"""
from __future__ import annotations

import io
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

Report = Callable[[int, int], None]
_watching = threading.local()


@contextmanager
def watch_progress(report: Report) -> Iterator[None]:
    """Call ``report(bytes so far, bytes in all)`` for the files that this thread moves."""
    _watching.report = report
    try:
        yield
    finally:
        _watching.report = None


def report_progress(moved: int, total: int) -> None:
    """Tell it if somebody watches and the size is known."""
    _tell(getattr(_watching, "report", None), moved, total)


def _tell(report: Report | None, moved: int, total: int) -> None:
    if report is not None and total > 0:
        report(min(moved, total), total)


class CountedContent(io.BytesIO):
    """The content of an upload; tells how much of it has been handed over."""

    def __init__(self, content: bytes) -> None:
        super().__init__(content)
        self._size = len(content)
        self._report = getattr(_watching, "report", None)

    def read(self, size: int | None = -1) -> bytes:
        block = super().read(size)
        if block:
            _tell(self._report, self.tell(), self._size)
        return block


__all__ = ["CountedContent", "report_progress", "watch_progress"]
