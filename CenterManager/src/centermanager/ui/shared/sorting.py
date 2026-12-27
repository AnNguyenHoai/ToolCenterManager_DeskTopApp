# -*- coding: utf-8 -*-
"""Order the records of a list page by the column that the user clicked."""
from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable
from typing import Any, TypeVar

Record = TypeVar("Record")

# Marks that make another letter (ă, â, ê, ô, ơ, ư), in the order of the alphabet.
_LETTER_MARKS = {"\u0306": 1, "\u0302": 2, "\u031b": 3}
# Marks of tone, in the order of Vietnamese dictionaries: huyền, hỏi, ngã, sắc, nặng.
_TONE_MARKS = {"\u0300": 1, "\u0309": 2, "\u0303": 3, "\u0301": 4, "\u0323": 5}


def vietnamese_key(text: str) -> tuple:
    """Sort key of the alphabet A, Ă, Â, B, C, D, Đ, E, Ê ...

    A tone only decides between words that are otherwise the same: "Ánh" comes after
    "An" and before "Bình".
    """
    letters: list[tuple[str, int]] = []
    tones: list[int] = []
    for char in unicodedata.normalize("NFD", text.strip().casefold()):
        if char == "đ":
            letters.append(("d", 1))
            tones.append(0)
        elif char in _LETTER_MARKS and letters:
            letters[-1] = (letters[-1][0], _LETTER_MARKS[char])
        elif char in _TONE_MARKS and letters:
            tones[-1] = _TONE_MARKS[char]
        else:
            letters.append((char, 0))
            tones.append(0)
    return tuple(letters), tuple(tones)


def sorted_records(
    records: Iterable[Record], value_of: Callable[[Record], Any], ascending: bool
) -> list[Record]:
    """Text in Vietnamese order without regard to capitals; records without a value last.

    ``value_of`` returns the date or number itself, not the text of the cell.
    """
    filled, empty = [], []
    for record in records:
        value = value_of(record)
        if value is None or (isinstance(value, str) and not value.strip()):
            empty.append(record)
        else:
            filled.append((vietnamese_key(value) if isinstance(value, str) else value, record))
    filled.sort(key=lambda item: item[0], reverse=not ascending)
    return [record for _value, record in filled] + empty


__all__ = ["sorted_records", "vietnamese_key"]
