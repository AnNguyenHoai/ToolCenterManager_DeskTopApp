# -*- coding: utf-8 -*-
"""Fetch in another thread what a page or a dialog has declared that it reads (D-030)."""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Optional

from PySide6.QtWidgets import QWidget

from centermanager.client.read_ahead import Answer, Answers, Read, plan
from centermanager.ui.background import run_in_background

if TYPE_CHECKING:
    from centermanager.client import RemoteBackend
    from centermanager.client.read_ahead import ReadAhead

logger = logging.getLogger(__name__)


def read_in_rounds(
    owner: QWidget,
    backend: RemoteBackend,
    reader: ReadAhead,
    reads: Optional[Callable[[], Iterator[list[Read]]]],
    answers: Answers,
    *,
    is_current: Callable[[], bool],
    done: Callable[[], None],
    name: str,
) -> None:
    """Put the answers to ``reads`` into ``answers``, then call ``done``.

    ``reads`` is a generator that yields a list and gets back its values. Nothing happens
    any more as soon as ``is_current`` says no. Whatever goes wrong ends in ``done`` too:
    who wanted the data makes the missing calls itself and reports what is wrong.
    """

    def next_round(rounds: Iterator, values: Optional[list]) -> None:
        try:
            wanted = rounds.send(values) if values is not None else next(rounds)
            calls = [plan(read) for read in wanted]
        except StopIteration:
            done()
            return
        except Exception:
            logger.exception("Could not read ahead for %s", type(owner).__name__)
            done()
            return
        sent = [call for call in calls if call is not None]

        def arrived(fetched: list[Answer]) -> None:
            if not is_current():
                return
            backend.report(fetched)
            answers.add(fetched)
            if answers.broken is not None:
                done()
                return
            by_call = {id(answer.call): answer.value for answer in fetched}
            next_round(rounds, [by_call.get(id(call)) for call in calls])

        def failed(_error: Exception) -> None:
            if is_current():
                done()

        if sent:
            run_in_background(owner, lambda: reader.fetch(sent), arrived, failed, name=name)
        else:
            next_round(rounds, [None] * len(calls))

    next_round(iter(()) if reads is None else reads(), None)


__all__ = ["read_in_rounds"]
