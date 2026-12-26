"""Administrators see in the window when the server is not backed up any more (#113)."""

from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication

from centermanager.core.clock import get_clock
from centermanager.ui.remote_login_dialog import RemoteLoginDialog
from test_rpc_writes import ROLES

HOUR = 3600


@pytest.fixture
def note(server, monkeypatch, tmp_path):
    """Let the server read a note of cm.sh that the test writes."""
    service = server[0].app.state.rpc_registry._services["BackupStatusService"]
    monkeypatch.setattr(service, "_folder", tmp_path)

    def write(hours_ago: float, **values: str) -> None:
        lines = {"SUCCESS": int(time.time() - hours_ago * HOUR), "RESULT": "ok", **values}
        (tmp_path / "status").write_text("".join(f"{k}={v}\n" for k, v in lines.items()))

    return write


def _warning(opened) -> str:
    QApplication.processEvents()
    line = opened.window.backup_warning_line
    return line.label.text() if line.isVisible() else ""


@pytest.mark.parametrize("role", ROLES)
def test_only_the_administrator_is_warned_after_signing_in(desktop, note, role) -> None:
    note(25, RESULT="NO_ACCESS")
    opened = desktop(role)
    if role == "admin":
        text = _warning(opened)
        assert "quá 24 giờ" in text and "Google không còn cho phép" in text
        opened.window.backup_warning_line.close_button.click()
        assert _warning(opened) == ""
    else:
        assert _warning(opened) == ""
    assert opened.messages == [], "the line does not stop anybody from working"


def test_a_recent_backup_and_a_server_without_backups_give_no_warning(
    desktop, note, server, monkeypatch
) -> None:
    note(23)
    assert _warning(desktop("admin")) == ""
    service = server[0].app.state.rpc_registry._services["BackupStatusService"]
    monkeypatch.setattr(service, "_folder", None)
    opened = desktop("admin")
    assert _warning(opened) == ""
    assert "không tự sao lưu" in opened.open_page("admin", "settings").backup_label.text()


def test_a_damaged_store_is_a_warning_although_backups_go_on(desktop, note) -> None:
    note(1, CHECK="damaged")
    assert "bị hỏng" in _warning(desktop("admin"))


def test_the_settings_page_shows_the_last_backup(desktop, note) -> None:
    note(2)
    opened = desktop("admin")
    page = opened.open_page("admin", "settings")
    taken = get_clock().now().replace(second=0, microsecond=0)
    assert page.backup_label.isVisible()
    assert page.backup_label.text().startswith("Sao lưu gần nhất: ")
    assert f"{taken:%Y}" in page.backup_label.text()
    note(2, RESULT="STORE_FULL")
    page.refresh()
    assert "nơi lưu bản sao đã đầy" in page.backup_label.text()
    note(30, RESULT="STORE_FULL")
    page.refresh()
    assert "quá 24 giờ" in page.backup_label.text()


def test_signing_in_again_asks_again(desktop, note, monkeypatch) -> None:
    note(1)
    opened = desktop("admin")
    assert _warning(opened) == ""
    note(48)
    monkeypatch.setattr(RemoteLoginDialog, "exec", lambda self: RemoteLoginDialog.DialogCode.Accepted)
    opened.window.ask_to_sign_in_again()
    assert "quá 24 giờ" in _warning(opened)


def test_an_older_server_without_the_method_is_no_problem(desktop, note, monkeypatch) -> None:
    note(48)
    from centermanager.ui import backup_status_line

    monkeypatch.setattr(backup_status_line, "can", lambda name: False)
    opened = desktop("admin")
    assert _warning(opened) == ""
    assert not opened.open_page("admin", "settings").backup_label.isVisible()
