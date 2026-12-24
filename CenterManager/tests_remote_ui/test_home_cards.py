"""Every card on Home opens a page that fits the role."""

from __future__ import annotations

import sys

import pytest

from centermanager.ui.edit_access import NOT_PERMITTED_TEXT, UNSUPPORTED_TEXT
from centermanager.ui.remote_main_window import LockedWorkspacePage

ROLES = ("admin", "manager", "teacher", "reception", "finance")
# What the server lets the role read; every other workspace is a locked page.
OPENS = {
    "admin": {"student", "class", "finance"}, "manager": {"student", "class", "finance"},
    "teacher": {"student", "class"}, "reception": {"student", "class"}, "finance": {"finance"},
}


@pytest.fixture
def slot_errors(monkeypatch):
    """Qt prints an exception of a slot and goes on, so collect them here."""
    errors: list[BaseException] = []
    monkeypatch.setattr(sys, "excepthook", lambda _type, error, _trace: errors.append(error))
    return errors


@pytest.mark.parametrize("role", ROLES)
def test_every_home_card_opens_the_page_of_the_role(desktop, slot_errors, role) -> None:
    opened = desktop(role)
    window = opened.window
    cards = [card._workspace_id for card in window.home_page._cards]
    assert "student" in cards

    for workspace_id in cards:
        window._go_home()
        card = next(c for c in window.home_page._cards if c._workspace_id == workspace_id)
        card.action_btn.click()

        page = window.central_stack.currentWidget()
        assert slot_errors == [], workspace_id
        assert page is getattr(window, f"{workspace_id}_workspace"), workspace_id
        if workspace_id in OPENS[role]:
            assert not isinstance(page, LockedWorkspacePage), workspace_id
        else:
            locked_for_role = workspace_id in ("student", "class", "finance")
            assert page.message == (
                NOT_PERMITTED_TEXT if locked_for_role else UNSUPPORTED_TEXT
            ), workspace_id
    assert opened.messages == []
