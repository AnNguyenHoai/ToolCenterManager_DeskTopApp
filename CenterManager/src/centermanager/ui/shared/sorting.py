# -*- coding: utf-8 -*-
"""Order the records of a list page by the column that the user clicked."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, TypeVar

Record = TypeVar("Record")


def sorted_records(
    records: Iterable[Record], value_of: Callable[[Record], Any], ascending: bool
) -> list[Record]:
    """Text without regard to capitals; records without a value come last in both orders.

    ``value_of`` returns the date or number itself, not the text of the cell.
    """
    filled, empty = [], []
    for record in records:
        value = value_of(record)
        if isinstance(value, str):
            value = value.strip().casefold()
        if value is None or value == "":
            empty.append(record)
        else:
            filled.append((value, record))
    filled.sort(key=lambda item: item[0], reverse=not ascending)
    return [record for _value, record in filled] + empty


__all__ = ["sorted_records"]
