# -*- coding: utf-8 -*-
"""Optional Qt adapter for dispatching worker publications on the GUI thread."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot


class QtEventBridge(QObject):
    """Own a queued Qt signal on the thread where the bridge is constructed."""

    event_ready = Signal(object)

    def __init__(self, dispatch: Callable[[object], None]) -> None:
        super().__init__()
        self._dispatch = dispatch
        self._qt_thread = QThread.currentThread()
        self.event_ready.connect(self._dispatch_event, Qt.ConnectionType.QueuedConnection)

    @property
    def qt_thread(self) -> QThread:
        return self._qt_thread

    @property
    def is_current_thread(self) -> bool:
        return QThread.currentThread() is self._qt_thread

    def publish_queued(self, event: object) -> None:
        self.event_ready.emit(event)

    @Slot(object)
    def _dispatch_event(self, event: object) -> None:
        self._dispatch(event)
