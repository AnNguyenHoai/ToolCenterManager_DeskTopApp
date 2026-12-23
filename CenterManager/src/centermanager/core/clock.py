# -*- coding: utf-8 -*-
"""Deterministic application clock.

Production code reads time through :class:`Clock` instead of calling
``datetime.now()``/``date.today()`` directly. Tests can inject a fixed clock.
"""

from __future__ import annotations

from datetime import date, datetime, timezone, tzinfo
from typing import Callable, Optional


class Clock:
    """Provide the current date/time through injectable callables."""

    def __init__(
        self,
        now_fn: Optional[Callable[[], datetime]] = None,
        today_fn: Optional[Callable[[], date]] = None,
        zone: Optional[tzinfo] = None,
    ) -> None:
        self._now_fn = now_fn or datetime.now
        self._today_fn = today_fn or date.today
        self._zone = zone

    def now(self) -> datetime:
        """Return the current local date/time."""
        return self._now_fn()

    def today(self) -> date:
        """Return the current local date."""
        return self._today_fn()

    def to_local(self, instant: datetime) -> datetime:
        """Return an aware instant as the naive local time ``now()`` uses."""
        return instant.astimezone(self._zone).replace(tzinfo=None)


def zoned_clock(
    zone: tzinfo, utc_now: Optional[Callable[[], datetime]] = None
) -> Clock:
    """Return a clock showing the local time of ``zone`` on any computer.

    Times are naive, as everywhere in the business data. Tests pass ``utc_now``
    to choose the instant.
    """
    read_utc = utc_now or (lambda: datetime.now(timezone.utc))

    def now() -> datetime:
        return read_utc().astimezone(zone).replace(tzinfo=None)

    return Clock(now, lambda: now().date(), zone)


_fixed_clock: Optional[Clock] = None


def get_clock() -> Clock:
    """Return the application clock singleton."""
    global _fixed_clock
    if _fixed_clock is None:
        _fixed_clock = Clock()
    return _fixed_clock


def set_clock(clock: Clock) -> None:
    """Replace the application clock, primarily for deterministic tests."""
    global _fixed_clock
    _fixed_clock = clock


def reset_clock() -> None:
    """Reset the application clock to system time."""
    global _fixed_clock
    _fixed_clock = Clock()
