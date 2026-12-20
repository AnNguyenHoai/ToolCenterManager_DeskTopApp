# -*- coding: utf-8 -*-
"""Backward-compatible EventBus facade over the pure-Python dispatcher."""
from __future__ import annotations

import logging

from centermanager.events.dispatcher import EventDispatcher, EventDispatcherProtocol
from centermanager.events.event import Event, EventHandler

logger = logging.getLogger(__name__)


class EventBus:
    """Compatibility facade adding optional Qt main-thread delivery.

    Importing this module does not import PySide6. Qt is loaded only when an
    EventBus instance is constructed in the desktop application.
    """

    def __init__(self) -> None:
        self._dispatcher: EventDispatcherProtocol = EventDispatcher()
        self._bridge = None
        self._qt_thread = None
        try:
            from centermanager.events.qt_bridge import QtEventBridge
            self._bridge = QtEventBridge(self._dispatcher.publish)
            self._qt_thread = self._bridge.qt_thread
        except ImportError:
            logger.debug("Qt event bridge unavailable; using direct dispatch", exc_info=True)
        except Exception:
            logger.debug("Qt event bridge unavailable; using direct dispatch", exc_info=True)

    def subscribe(self, event_class: type[Event], handler: EventHandler) -> None:
        self._dispatcher.subscribe(event_class, handler)

    def unsubscribe(self, event_class: type[Event], handler: EventHandler) -> None:
        self._dispatcher.unsubscribe(event_class, handler)

    def register(self, event_class: type[Event], handler: EventHandler) -> None:
        self.subscribe(event_class, handler)

    def unregister(self, event_class: type[Event], handler: EventHandler) -> None:
        self.unsubscribe(event_class, handler)

    def publish(self, event: Event) -> None:
        if self._bridge is not None and not self._bridge.is_current_thread:
            self._bridge.publish_queued(event)
            return
        self._dispatcher.publish(event)

    def publish_deferred(self, event: Event) -> None:
        if self._bridge is not None:
            self._bridge.publish_queued(event)
        else:
            self._dispatcher.publish(event)
