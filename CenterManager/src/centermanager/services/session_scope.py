# -*- coding: utf-8 -*-
"""Which session numbers a contract covers (BUG-028, D-021).

A cancelled session keeps its number and the lesson that replaces it gets a later one.
A contract of N sessions therefore covers N sessions that are not cancelled, counted
from its first number; a number that is not scheduled yet counts as a coming session.
"""
from __future__ import annotations

from typing import Collection, FrozenSet, Iterable

from centermanager.models.session import SessionStatus


def cancelled_numbers(sessions: Iterable) -> FrozenSet[int]:
    return frozenset(
        int(item.session_number)
        for item in sessions
        if getattr(item, "status", None) == SessionStatus.CANCELLED.value
        and getattr(item, "session_number", None) is not None
    )


def next_session(number: int, cancelled: Collection[int]) -> int:
    """``number``, or the first later one that is not cancelled."""
    while number in cancelled:
        number += 1
    return number


def last_session(first: int, count: int, cancelled: Collection[int]) -> int:
    """The number of the ``count``-th session from ``first`` that is not cancelled."""
    if count < 1:
        raise ValueError("A contract covers at least one session.")
    number = next_session(int(first), cancelled)
    for _ in range(int(count) - 1):
        number = next_session(number + 1, cancelled)
    return number


def count_sessions(first: int, last: int, cancelled: Collection[int]) -> int:
    """How many numbers of ``first``..``last`` are not cancelled."""
    if last < first:
        return 0
    return last - first + 1 - sum(1 for number in cancelled if first <= number <= last)


def sessions_left(enrollment, sessions: Iterable) -> list[int]:
    """The numbers of the contract that are neither completed nor cancelled."""
    settled = {
        int(item.session_number) for item in sessions
        if item.status in (SessionStatus.COMPLETED.value, SessionStatus.CANCELLED.value)
    }
    first, last = int(enrollment.enrolled_from_session), int(enrollment.enrolled_until_session)
    return [number for number in range(first, last + 1) if number not in settled]
