"""Read what a page needs before the page asks for it (D-030).

A page names its reads, a background thread fetches them in one request, and while the
page then fills itself the service proxies hand out those answers instead of asking the
server. The page calls its services as ever, with every wrapper in between, so a read
that nobody named, or whose arguments have changed meanwhile, simply goes to the server.

No Qt here: ``centermanager.ui.page_loading`` decides when which part runs.
"""
from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Optional

from centermanager.client.auth import AuthClient, SessionExpired
from centermanager.client.transport import RemoteHTTPError, ServerUnavailable, WriteOutcomeUnknown
from centermanager.wire import encode


class Read:
    """One call that a page is going to make.

    ``repeatable`` is for a call that the server counts as a write although sending it
    twice does no more than sending it once; it then travels alone.
    """

    def __init__(self, service: object, method: str, *args, **kwargs) -> None:
        self.service, self.method, self.args, self.kwargs = service, method, args, kwargs
        self.repeatable = False

    @classmethod
    def repeatable_write(cls, service: object, method: str, *args, **kwargs) -> Read:
        read = cls(service, method, *args, **kwargs)
        read.repeatable = True
        return read


@dataclass(frozen=True)
class RemoteCall:
    """What a read becomes once it has passed the wrappers of its service."""

    service: str
    method: str
    args: object  # encoded
    kwargs: object  # encoded
    writes: bool

    @property
    def key(self) -> tuple[str, str, str]:
        return (
            self.service, self.method,
            json.dumps([self.args, self.kwargs], sort_keys=True, ensure_ascii=False),
        )

    @property
    def body(self) -> dict:
        return {
            "service": self.service, "method": self.method,
            "args": self.args, "kwargs": self.kwargs,
        }


@dataclass(frozen=True)
class Answer:
    call: RemoteCall
    value: Any = None
    events: object = None
    error: Optional[Exception] = None


class PlannedCall(BaseException):
    """Carries the call out of the wrappers; not an Exception, so none of them keeps it."""

    def __init__(self, call: RemoteCall) -> None:
        super().__init__(call.method)
        self.call = call


def stops_everything(error: Optional[Exception]) -> bool:
    """Whether every further call would fail in the same way."""
    return isinstance(error, (ServerUnavailable, SessionExpired, WriteOutcomeUnknown))


class Answers:
    """What was read ahead for one loading of one page; every answer is used once."""

    def __init__(self) -> None:
        self._waiting: dict[tuple, list[Answer]] = defaultdict(list)
        # After a lost connection or session: met by all other calls of the page too,
        # which would otherwise make the user wait for the same again.
        self.broken: Optional[Exception] = None
        self.failed = False

    def add(self, answers: Sequence[Answer]) -> None:
        for answer in answers:
            self._waiting[answer.call.key].append(answer)
            if answer.error is not None:
                self.failed = True
                if stops_everything(answer.error):
                    self.broken = answer.error

    def take(self, call: RemoteCall) -> Optional[Answer]:
        waiting = self._waiting.get(call.key)
        if waiting:
            return waiting.pop(0)
        if self.broken is not None:
            return Answer(call, error=self.broken)
        return None


_planning: ContextVar[bool] = ContextVar("read_ahead_planning", default=False)
_answers: ContextVar[Optional[Answers]] = ContextVar("read_ahead_answers", default=None)


@contextmanager
def using(answers: Answers) -> Iterator[None]:
    """Let the calls of this thread take ``answers`` first."""
    token = _answers.set(answers)
    try:
        yield
    finally:
        _answers.reset(token)


def prepared_answer(
    service: str, method: str, args: tuple, kwargs: dict, *, is_write: Callable[[], bool]
) -> Optional[Answer]:
    """For the proxies: the answer that is here already, or None to ask the server."""
    planning, answers = _planning.get(), _answers.get()
    if not planning and answers is None:
        return None
    call = RemoteCall(service, method, encode(tuple(args)), encode(kwargs), is_write())
    if planning:
        raise PlannedCall(call)
    return answers.take(call)


def plan(read: Read) -> Optional[RemoteCall]:
    """Find out what ``read`` sends; None if it never gets to the server.

    That is so for a method this user may not call, which the page then finds out itself.
    """
    method = getattr(read.service, read.method, None)
    if method is None:
        return None
    token = _planning.set(True)
    try:
        method(*read.args, **read.kwargs)
    except PlannedCall as planned:
        if planned.call.writes and not read.repeatable:
            raise ValueError(
                f"{planned.call.service}.{planned.call.method} writes: a page must not read it ahead."
            ) from None
        return planned.call
    finally:
        _planning.reset(token)
    return None


class ReadAhead:
    """Fetches planned calls, in any thread, and never raises for what went wrong there."""

    def __init__(
        self,
        auth: AuthClient,
        batch_limit: Callable[[], int],
        read_answer: Callable[[int, object], tuple[Any, object]],
    ) -> None:
        """``batch_limit`` is 0 for a server that answers single calls only."""
        self._auth = auth
        self._batch_limit = batch_limit
        self._read_answer = read_answer

    def fetch(self, calls: Sequence[RemoteCall]) -> list[Answer]:
        """The answers in the order of ``calls``; shorter if one of them ends it all."""
        try:
            limit = self._batch_limit()
        except SessionExpired as exc:
            return [Answer(call, error=exc) for call in calls]
        answers: list[Answer] = []
        pending = list(calls)
        while pending:
            size = 1
            if limit > 1 and not pending[0].writes:
                while size < min(limit, len(pending)) and not pending[size].writes:
                    size += 1
            group, pending = pending[:size], pending[size:]
            answers += self._fetch_batch(group) if size > 1 else [self._fetch_one(group[0])]
            if any(stops_everything(answer.error) for answer in answers):
                break
        return answers

    def _fetch_one(self, call: RemoteCall) -> Answer:
        try:
            response = self._auth.request(
                "POST", "/api/v1/rpc", json=call.body, writes=call.writes, changes_data=False
            )
            value, events = self._read_answer(response.status_code, _json(response))
        except Exception as exc:
            return Answer(call, error=exc)
        return Answer(call, value, events)

    def _fetch_batch(self, calls: Sequence[RemoteCall]) -> list[Answer]:
        try:
            response = self._auth.request(
                "POST", "/api/v1/rpc/batch", json={"calls": [call.body for call in calls]},
                writes=False,
            )
            payload = _json(response)
            if response.status_code != 200:
                self._read_answer(response.status_code, payload)  # raises
            items = payload.get("answers") if isinstance(payload, dict) else None
            if not isinstance(items, list) or len(items) != len(calls):
                raise RemoteHTTPError(500, "Server returned an invalid batch answer.")
        except Exception as exc:
            return [Answer(call, error=exc) for call in calls]
        return [self._read_item(call, item) for call, item in zip(calls, items)]

    def _read_item(self, call: RemoteCall, item: object) -> Answer:
        try:
            if not isinstance(item, dict) or not isinstance(item.get("status"), int):
                raise RemoteHTTPError(500, "Server returned an invalid batch answer.")
            value, events = self._read_answer(item["status"], item)
        except Exception as exc:
            return Answer(call, error=exc)
        return Answer(call, value, events)


def _json(response) -> object:
    try:
        return response.json()
    except ValueError as exc:
        raise RemoteHTTPError(response.status_code, "Server returned invalid JSON.") from exc


__all__ = [
    "Answer", "Answers", "Read", "ReadAhead", "RemoteCall", "plan", "prepared_answer",
    "stops_everything", "using",
]
