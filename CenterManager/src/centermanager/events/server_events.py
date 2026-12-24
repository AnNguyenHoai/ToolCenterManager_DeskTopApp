# -*- coding: utf-8 -*-
"""Events that only a desktop working on the server receives."""
from __future__ import annotations

from dataclasses import dataclass

from centermanager.core.data_areas import DataArea
from centermanager.events.event import Event


@dataclass
class ServerDataChanged(Event):
    """Another session changed these areas; a signal to read again, not data."""

    areas: frozenset[DataArea]
