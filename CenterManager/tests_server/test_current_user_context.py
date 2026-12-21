"""Isolation tests for the async/thread-safe current-user context."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

from centermanager.core.current_user import (
    CurrentUserContext,
    clear_current_user,
    get_current_user,
    set_current_user,
)


def test_current_user_isolated_between_threads() -> None:
    barrier = Barrier(2)
    first = SimpleNamespace(id=101)
    second = SimpleNamespace(id=202)

    def read_after_both_set(user):
        set_current_user(user)
        barrier.wait(timeout=5)
        return get_current_user()

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            first_future = executor.submit(read_after_both_set, first)
            second_future = executor.submit(read_after_both_set, second)
            assert first_future.result(timeout=10) is first
            assert second_future.result(timeout=10) is second
        assert get_current_user() is None
    finally:
        clear_current_user()


def test_current_user_isolated_between_asyncio_tasks() -> None:
    first = SimpleNamespace(id=101)
    second = SimpleNamespace(id=202)

    async def read_after_yield(user):
        set_current_user(user)
        await asyncio.sleep(0)
        return get_current_user()

    async def run_tasks():
        return await asyncio.gather(
            read_after_yield(first),
            read_after_yield(second),
        )

    try:
        first_result, second_result = asyncio.run(run_tasks())
        assert first_result is first
        assert second_result is second
        assert get_current_user() is None
    finally:
        clear_current_user()


def test_current_user_context_nesting_restores_previous_value() -> None:
    outer = SimpleNamespace(id=1)
    middle = SimpleNamespace(id=2)
    inner = SimpleNamespace(id=3)

    set_current_user(outer)
    try:
        with CurrentUserContext(middle):
            assert get_current_user() is middle
            with CurrentUserContext(inner):
                assert get_current_user() is inner
            assert get_current_user() is middle
        assert get_current_user() is outer
    finally:
        clear_current_user()

    assert get_current_user() is None
