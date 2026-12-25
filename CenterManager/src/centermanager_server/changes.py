"""Remember which areas of the data were changed, for ``GET /api/v1/changes`` (D-018).

The list lives in the memory of the only worker. With a second worker each process
would know only its own writes, so that needs a shared store first (AD-10).
"""

from __future__ import annotations

import logging
import re
import threading
import uuid
from collections import deque
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from centermanager.core.data_areas import DataArea

# Hours of work of a whole center; a client asks every few seconds.
_KEPT_CHANGES = 1000


class ChangeLog:
    """The latest changes, numbered from the start of this server process."""

    def __init__(self, kept: int = _KEPT_CHANGES) -> None:
        self._run = uuid.uuid4().hex
        self._changes: deque[tuple[frozenset[DataArea], str]] = deque(maxlen=kept)
        self._last = 0
        self._lock = threading.Lock()

    def record(self, areas: Iterable[DataArea], session_id: str) -> None:
        """Note a committed write; a client that hears of it can read it already."""
        with self._lock:
            self._changes.append((frozenset(areas), session_id))
            self._last += 1

    @property
    def mark(self) -> str:
        """The present moment: what is recorded from now on comes after it."""
        with self._lock:
            return self._mark()

    def since(self, mark: str | None, session_id: str) -> tuple[str, frozenset[DataArea] | None]:
        """The new mark, and what other sessions changed after ``mark``.

        None instead of areas means that this cannot be told, so anything may have
        changed: the mark is missing, too old, or of another run of the server.
        """
        with self._lock:
            position = self._position(mark)
            if position is None:
                return self._mark(), None
            missed = self._last - position
            areas: set[DataArea] = set()
            for index in range(len(self._changes) - missed, len(self._changes)):
                changed, author = self._changes[index]
                if author != session_id:
                    areas |= changed
            return self._mark(), frozenset(areas)

    def _mark(self) -> str:
        return f"{self._run}.{self._last}"

    def _position(self, mark: str | None) -> int | None:
        """How many changes came before the mark; None if later ones are not all kept."""
        run, _, number = (mark or "").partition(".")
        if run != self._run or not re.fullmatch(r"[0-9]{1,18}", number):
            return None
        position = int(number)
        return position if self._last - len(self._changes) <= position <= self._last else None


class _Stored:
    """Whether one call has committed a row, also if it failed after that."""

    def __init__(self) -> None:
        self.anything = False


_stored: ContextVar[_Stored | None] = ContextVar("centermanager_server_stored", default=None)


@contextmanager
def notice_stored_rows() -> Iterator[_Stored]:
    """Tell a write that stored something from one that had nothing to do.

    Opening the own profile is a write that creates it only for an old account. If each
    time counted, two open profiles would make each other reload without end.
    """
    stored = _Stored()
    token = _stored.set(stored)
    try:
        yield stored
    finally:
        _stored.reset(token)


_FLUSHED = "centermanager_server_flushed"


def _after_flush(session: Session, _flush_context) -> None:
    session.info[_FLUSHED] = True


def _after_commit(session: Session) -> None:
    if session.in_nested_transaction():
        return  # a savepoint: the transaction can still be rolled back
    if session.info.pop(_FLUSHED, False) and (stored := _stored.get()):
        stored.anything = True


def _after_rollback(session: Session) -> None:
    if not session.in_nested_transaction():
        session.info.pop(_FLUSHED, None)


def watch_stored_rows(session_factory: sessionmaker) -> None:
    """Notice the writes of every session of this factory."""
    event.listen(session_factory, "after_flush", _after_flush)
    event.listen(session_factory, "after_commit", _after_commit)
    event.listen(session_factory, "after_rollback", _after_rollback)


class _WithoutChangeRequests(logging.Filter):
    """Drop the answered questions of the clients, one per client every 5 seconds."""

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn: client address, method, path with query, HTTP version, status code
        args = record.args
        return not (
            isinstance(args, tuple) and len(args) == 5
            and str(args[2]).startswith("/api/v1/changes") and args[4] == 200
        )


def keep_change_requests_out_of_the_access_log() -> None:
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, _WithoutChangeRequests) for item in logger.filters):
        logger.addFilter(_WithoutChangeRequests())


__all__ = [
    "ChangeLog", "keep_change_requests_out_of_the_access_log", "notice_stored_rows",
    "watch_stored_rows",
]
