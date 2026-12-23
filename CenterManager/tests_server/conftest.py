"""Pytest configuration isolated from the desktop tests/conftest.py."""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from centermanager.core.clock import get_clock, set_clock, zoned_clock  # noqa: E402

CENTER_TIMEZONE = "Asia/Ho_Chi_Minh"


@pytest.fixture
def at_center_time(monkeypatch):
    """Put the operating system on UTC and choose what the center's clock shows.

    Use after ``create_app``, which installs the real clock:
    ``at_center_time(2026, 12, 5, 1, 30)`` is 18:30 UTC on 4 December.
    """
    installed = get_clock()
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()

    def choose(*wall_time: int) -> datetime:
        zone = ZoneInfo(CENTER_TIMEZONE)
        instant = datetime(*wall_time, tzinfo=zone).astimezone(timezone.utc)
        set_clock(zoned_clock(zone, lambda: instant))
        return instant

    yield choose
    set_clock(installed)
    monkeypatch.undo()
    time.tzset()
