"""Tell the server in the background that a session is over.

The user has left already, so nobody waits for the answer: a session that the server does
not hear about expires there by itself. Only the end of the app gives it a moment.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

logger = logging.getLogger(__name__)

# The longest time that signing out or closing the app takes, whatever the server does.
LONGEST_WAIT = 3.0

_running: set[threading.Thread] = set()


def start(tell_server: Callable[[], None]) -> threading.Thread:
    """Run ``tell_server`` in a thread of its own."""

    def run() -> None:
        try:
            tell_server()
        except Exception as exc:
            logger.warning("Sign-out did not reach the server: %s", type(exc).__name__)

    thread = threading.Thread(target=run, name="sign-out", daemon=True)
    thread.start()
    expect(thread)
    return thread


def expect(thread: threading.Thread) -> None:
    """Also wait for ``thread``, which still has a session to end."""
    _running.difference_update([item for item in _running if not item.is_alive()])
    _running.add(thread)


def wait(seconds: float = LONGEST_WAIT) -> None:
    """Before the app ends: give what is on its way ``seconds`` in all."""
    deadline = time.monotonic() + seconds
    for thread in tuple(_running):
        thread.join(max(0.0, deadline - time.monotonic()))
    _running.clear()


__all__ = ["LONGEST_WAIT", "expect", "start", "wait"]
