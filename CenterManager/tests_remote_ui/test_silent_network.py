"""A network that drops packets costs one timeout per user action, not one per call."""

from __future__ import annotations

import httpx
import pytest
from PySide6.QtWidgets import QApplication

RPC = "/api/v1/rpc"


@pytest.fixture
def offline(desktop, monkeypatch):
    """An admin's window whose requests all end in a connect timeout."""
    opened = desktop("admin")
    opened.window._on_workspace_selected("student")
    QApplication.processEvents()
    send, attempts = opened.transport.request, []

    def drop(_method, path, **_kwargs):
        attempts.append(path)
        raise httpx.ConnectTimeout("no answer")

    monkeypatch.setattr(opened.transport, "request", drop)
    opened.attempts = attempts
    opened.reconnect = lambda: monkeypatch.setattr(opened.transport, "request", send)
    return opened


@pytest.mark.parametrize("screen", ("student dashboard", "one student", "one class"))
def test_a_screen_tries_the_dead_connection_once(offline, screen) -> None:
    window = offline.window
    # Reads of the screen before do not count.
    offline.attempts.clear()
    if screen == "student dashboard":
        window._on_workspace_selected("student")
    elif screen == "one student":
        offline.open_student(offline.ids.student)
    else:
        offline.open_class(offline.ids.class_)
    assert offline.attempts == [RPC]

    QApplication.processEvents()
    assert window.connection_banner.isVisible()


@pytest.mark.parametrize("screen", ("dashboard", "student"))
def test_retry_loads_the_page_when_the_connection_is_back(offline, screen) -> None:
    window = offline.window
    if screen == "student":
        offline.open_student(offline.ids.student)
    else:
        window._on_workspace_selected("student")
    QApplication.processEvents()
    banner = window.connection_banner
    assert banner.isVisible()

    offline.attempts.clear()
    banner.retry_button.click()
    assert offline.attempts == [RPC], "retry sends again, once"
    QApplication.processEvents()
    assert banner.isVisible()

    offline.reconnect()
    offline.transport.paths.clear()
    banner.retry_button.click()
    QApplication.processEvents()
    assert offline.transport.paths.count(RPC) > 1, "the whole page is read again"
    assert banner.isHidden()
    if screen == "student":
        name = window._student_service.get_student(offline.ids.student).full_name
        labels = offline.student.detail_page.findChildren(type(banner.label))
        assert any(name in label.text() for label in labels)
