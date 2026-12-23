"""Collect the domain events published while one RPC call runs."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from centermanager.events.dispatcher import EventDispatcher
from centermanager.events.event import Event

_collected: ContextVar[list[Event] | None] = ContextVar(
    "centermanager_server_rpc_events", default=None
)


class RequestEventDispatcher(EventDispatcher):
    """Dispatcher shared by all services that also records events per request.

    Handlers run on the publishing thread, so the context variable set around a
    service call sees that call's events only, however many run in parallel.
    """

    def publish(self, event: Event) -> None:
        collected = _collected.get()
        if collected is not None:
            collected.append(event)
        super().publish(event)


@contextmanager
def collect_events() -> Iterator[list[Event]]:
    """Yield the list that receives every event published inside the block."""
    collected: list[Event] = []
    token = _collected.set(collected)
    try:
        yield collected
    finally:
        _collected.reset(token)


__all__ = ["RequestEventDispatcher", "collect_events"]
