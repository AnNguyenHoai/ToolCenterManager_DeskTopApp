# -*- coding: utf-8 -*-
"""Qt-independent, thread-safe in-process event dispatcher."""
from __future__ import annotations

import logging
import threading
from typing import Callable, Protocol, Type

from centermanager.events.event import Event, EventHandler

logger = logging.getLogger(__name__)


class EventDispatcherProtocol(Protocol):
    """Structural interface consumed by application services."""

    def publish(self, event: Event) -> None: ...
    def subscribe(self, event_class: Type[Event], handler: EventHandler | Callable[[Event], None]) -> None: ...
    def unsubscribe(self, event_class: Type[Event], handler: EventHandler | Callable[[Event], None]) -> None: ...
    def register(self, event_class: Type[Event], handler: EventHandler | Callable[[Event], None]) -> None: ...
    def unregister(self, event_class: Type[Event], handler: EventHandler | Callable[[Event], None]) -> None: ...


class EventDispatcher:
    """Synchronous dispatcher; callbacks run on the thread calling publish()."""

    def __init__(self) -> None:
        self._handlers: dict[Type[Event], list[EventHandler | Callable[[Event], None]]] = {}
        self._handlers_lock = threading.RLock()

    def subscribe(self, event_class: Type[Event], handler: EventHandler | Callable[[Event], None]) -> None:
        with self._handlers_lock:
            self._handlers.setdefault(event_class, []).append(handler)

    def unsubscribe(self, event_class: Type[Event], handler: EventHandler | Callable[[Event], None]) -> None:
        with self._handlers_lock:
            handlers = self._handlers.get(event_class)
            if not handlers:
                return
            try:
                handlers.remove(handler)
            except ValueError:
                return
            if not handlers:
                self._handlers.pop(event_class, None)

    # Compatibility names used by the existing application/UI.
    register = subscribe
    unregister = unsubscribe

    def publish(self, event: Event) -> None:
        event_class = type(event)
        with self._handlers_lock:
            handlers = tuple(self._handlers.get(event_class, ()))
        for handler in handlers:
            try:
                callback = getattr(handler, "handle", None)
                if callable(callback):
                    callback(event)
                elif callable(handler):
                    handler(event)
                else:
                    logger.warning("Handler %r is not callable and has no handle method.", handler)
            except Exception:
                logger.exception("Error handling event %s with %r", event_class.__name__, handler)
