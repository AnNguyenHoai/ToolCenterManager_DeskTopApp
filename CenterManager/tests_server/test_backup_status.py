"""The time of the last backup, which only administrators read (Issue #113)."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from centermanager_server.app import create_app
from centermanager_server.center.backup_status import BackupStatusService
from centermanager_server.settings import Settings
from test_rpc_writes import ROLES, env, write_env  # noqa: F401 (fixtures)

STATUS = "BackupStatusService.get_status"
HOUR = 3600


def _note(folder: Path, **values: object) -> None:
    (folder / "status").write_text(
        "".join(f"{name}={value}\n" for name, value in values.items()), encoding="ascii"
    )


@pytest.mark.parametrize(("hours", "overdue"), [(1, False), (23.9, False), (24.1, True)])
def test_a_backup_is_overdue_after_24_hours(tmp_path, hours: float, overdue: bool) -> None:
    seconds = int(time.time() - hours * HOUR)
    _note(tmp_path, SUCCESS=seconds, RESULT="ok", CHECK="ok")
    assert BackupStatusService(tmp_path).get_status() == {
        "monitored": True, "last_success": datetime.fromtimestamp(seconds, timezone.utc),
        "overdue": overdue, "problem": None, "damaged": False,
    }


def test_no_backup_or_an_unreadable_note_is_overdue(tmp_path) -> None:
    service = BackupStatusService(tmp_path)
    assert service.get_status()["overdue"], "a server that was never backed up"
    for content in (b"", b"SUCCESS=\n", b"SUCCESS=soon\n", b"SUCCESS=9" + b"9" * 40, b"\xff\xfe\x00"):
        (tmp_path / "status").write_bytes(content)
        status = service.get_status()
        assert status["overdue"] and status["last_success"] is None, content


def test_problems_are_explained_and_unknown_words_are_not_repeated(tmp_path) -> None:
    now = int(time.time())
    _note(tmp_path, SUCCESS=now, RESULT="STORE_FULL", CHECK="damaged")
    status = BackupStatusService(tmp_path).get_status()
    assert status["problem"] == "nơi lưu bản sao đã đầy"
    assert status["damaged"] and not status["overdue"]
    _note(tmp_path, SUCCESS=now, RESULT="something-secret")
    assert "secret" not in BackupStatusService(tmp_path).get_status()["problem"]


def test_every_result_of_the_script_has_a_text_here() -> None:
    import re

    from centermanager_server.center import backup_status

    script = (Path(__file__).resolve().parents[1] / "deploy/backup.sh").read_text(encoding="utf-8")
    codes = set(re.findall(r"(?:PROBLEM=|echo )([A-Z]+_?[A-Z]+)\b", script))
    general = {"OTHER", "DATABASE", "FILES"}
    assert codes - general == set(backup_status._PROBLEMS)


@pytest.mark.parametrize("role", ROLES)
def test_only_the_administrator_learns_about_backups(env, monkeypatch, tmp_path, role) -> None:
    _note(tmp_path, SUCCESS=1, RESULT="NO_NETWORK")
    service = env.client.app.state.rpc_registry._services["BackupStatusService"]
    monkeypatch.setattr(service, "_folder", tmp_path)
    response = env.rpc(role, STATUS)
    methods = env.client.get(
        "/api/v1/rpc/manifest", headers={"Authorization": f"Bearer {env.token(role)}"}
    ).json()["methods"]
    if role == "admin":
        assert env.result(role, STATUS)["overdue"] and STATUS in methods
    else:
        assert response.status_code == 403 and STATUS not in methods
        assert "overdue" not in response.text


def test_the_folder_comes_from_the_settings(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("CM_SERVER_BACKUP_STATUS_DIR", str(tmp_path))
    values = {
        "database_url": "postgresql+psycopg://nobody@127.0.0.1:1/none", "jwt_secret": "x" * 32,
        "files_dir": tmp_path,
    }
    app = create_app(Settings(_env_file=None, **values))
    assert app.state.rpc_registry._services["BackupStatusService"].get_status()["monitored"]
    monkeypatch.delenv("CM_SERVER_BACKUP_STATUS_DIR")
    app = create_app(Settings(_env_file=None, **values))
    assert not app.state.rpc_registry._services["BackupStatusService"].get_status()["monitored"]
    with pytest.raises(ValidationError):
        Settings(_env_file=None, backup_status_dir="relative", **values)
