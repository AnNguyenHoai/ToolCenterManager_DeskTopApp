# -*- coding: utf-8 -*-
"""Submission keys for commands that are entered in prompts instead of a form.

A form keeps one key while it is open. Prompts are gone after each attempt, so
the key is remembered with what the user entered.
"""
from __future__ import annotations

from datetime import date
from typing import Hashable
from uuid import uuid4

from centermanager.core.clock import get_clock


class SubmissionKeys:
    """The same content gets the same key until its outcome is known."""

    def __init__(self) -> None:
        self._open: dict[tuple[Hashable, ...], tuple[str, date]] = {}

    def begin(self, prefix: str, *content: Hashable) -> tuple[str, date]:
        """Key and date for this attempt.

        A repeated attempt keeps its first date too: the server recognizes the
        command only when all of its details are the same.
        """
        return self._open.setdefault(
            (prefix, *content), (f"{prefix}-{uuid4()}", get_clock().today())
        )

    def settle(self, prefix: str, *content: Hashable) -> None:
        """Forget the key: the command was saved, or certainly was not."""
        self._open.pop((prefix, *content), None)


__all__ = ["SubmissionKeys"]
