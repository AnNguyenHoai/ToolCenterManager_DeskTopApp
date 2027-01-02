"""Ask the server every few seconds what other sessions have changed (D-018)."""
from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable
from urllib.parse import quote

from centermanager.client.auth import AuthClient, SessionExpired
from centermanager.client.transport import RemoteHTTPError
from centermanager.core.data_areas import DataArea
from centermanager.events.server_events import ServerDataChanged

logger = logging.getLogger(__name__)

EVERY_AREA = frozenset(DataArea)


class ChangePoller:
    """Publish ServerDataChanged from a thread of its own, and nothing else.

    It does not go through the service proxies, so the user is never told about its
    failures: the next thing the user does meets the same problem and shows it. It asks
    again from the same mark, so nothing that happened in between is missed.
    """

    def __init__(
        self,
        auth: AuthClient,
        publish: Callable[[ServerDataChanged], None],
        *,
        since: str | None = None,
        interval: float = 5.0,
        longest_wait: float = 30.0,
    ) -> None:
        """``since`` is the mark of the sign-in, before any screen read data."""
        self._auth = auth
        self._publish = publish
        self._since = since
        self._interval = interval
        self._longest_wait = longest_wait
        self._stopped = threading.Event()
        # Held while publishing, so nothing is published after stop() returned.
        self._publishing = threading.RLock()
        self._last_answer = -math.inf
        # A daemon, so a request without an answer does not keep the application open.
        self._thread = threading.Thread(target=self._run, name="ChangePoller", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Publish nothing more; does not wait for a request on its way."""
        with self._publishing:
            self._stopped.set()

    def is_up_to_date(self) -> bool:
        """Whether the server has answered lately, so no change can have gone unnoticed."""
        silence = time.monotonic() - self._last_answer
        return not self._stopped.is_set() and silence <= 2.5 * self._interval

    def is_running(self) -> bool:
        """After stop() too, while a request is still on its way."""
        return self._thread.is_alive()

    def _run(self) -> None:
        wait = self._interval
        while not self._stopped.wait(wait):
            try:
                mark, areas = self._ask()
            except SessionExpired:
                # Without a session nothing is sent; it goes on after the next sign-in.
                wait = self._interval
                continue
            except Exception as exc:
                if wait == self._interval:
                    logger.warning("Asking for changes failed: %s", type(exc).__name__)
                wait = min(wait * 2, self._longest_wait)
                continue
            wait = self._interval
            with self._publishing:
                if self._stopped.is_set():
                    return
                if areas:
                    self._publish(ServerDataChanged(areas))
                self._since = mark
                self._last_answer = time.monotonic()

    def _ask(self) -> tuple[str, frozenset[DataArea]]:
        path = "/api/v1/changes"
        if self._since is not None:
            path += f"?since={quote(self._since)}"
        response = self._auth.request("GET", path, writes=False)
        if response.status_code != 200:
            raise RemoteHTTPError(response.status_code, "Unable to ask for changes.")
        payload = response.json()
        mark, everything, names = payload["mark"], payload["all"], payload["areas"]
        if not isinstance(mark, str):
            raise ValueError("Server returned an invalid mark.")
        if everything or not EVERY_AREA.issuperset(names):
            # An area this version does not know may be a part of one that it does.
            return mark, EVERY_AREA
        return mark, frozenset(DataArea(name) for name in names)


__all__ = ["EVERY_AREA", "ChangePoller"]
