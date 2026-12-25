# -*- coding: utf-8 -*-
"""Text that people typed, on its way into a CSV or Excel cell."""
from __future__ import annotations

from typing import Any

_FORMULA_STARTS = ("=", "+", "-", "@")


def text_cell(value: Any) -> Any:
    """Keep a spreadsheet program from running a text as a formula.

    Only for cells that hold text: a number that is written as text would become one.
    Anything but a string is returned as it is.
    """
    if isinstance(value, str) and value.lstrip().startswith(_FORMULA_STARTS):
        return "'" + value
    return value


__all__ = ["text_cell"]
