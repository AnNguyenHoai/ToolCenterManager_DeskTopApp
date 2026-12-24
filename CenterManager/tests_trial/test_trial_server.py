"""The trial kit on a real Docker: fake data, local address only, clean removal."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from centermanager.client import AuthClient, HTTPTransport, RemoteBackend
from centermanager.core.version import APPLICATION_VERSION

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "label=com.docker.compose.project=centermanager-trial"


class _Memory:
    value = None

    def save(self, token, expiry) -> None:
        self.value = (token, expiry)

    def load(self):
        return self.value

    def clear(self) -> None:
        self.value = None


def _trial(command: str) -> str:
    done = subprocess.run(
        [sys.executable, str(ROOT / "trial" / "trial.py"), command],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def _docker(*arguments: str) -> list[str]:
    return subprocess.run(
        ["docker", *arguments], capture_output=True, text=True, check=True
    ).stdout.split()


@pytest.fixture
def server():
    yield _trial("server")
    _trial("remove")
    assert _docker("ps", "--all", "--quiet", "--filter", PROJECT) == []
    assert _docker("volume", "ls", "--quiet", "--filter", PROJECT) == []
    assert not (ROOT / "trial" / ".local").exists()


def _sign_in(username: str, password: str) -> RemoteBackend:
    transport = HTTPTransport("http://127.0.0.1:8765", APPLICATION_VERSION)
    backend = RemoteBackend(AuthClient(transport, _Memory()), APPLICATION_VERSION)
    backend.login(username, password)
    return backend


def _students(username: str, password: str) -> int:
    backend = _sign_in(username, password)
    _rows, total = backend.service("StudentService").search_students_page(
        search_text="Học Sinh Thử"
    )
    backend.logout()
    return total


def test_server_with_fake_data(server) -> None:
    password = server.split("Mật khẩu:")[1].split()[0]
    for username in ("admin", "quanly", "giaovien", "letan"):
        assert _students(username, password) == 24
    manager = _sign_in("quanly", password)
    assert len(manager.service("EmployeeService").list_visible_employees()) == 4
    manager.logout()
    accountant = _sign_in("ketoan", password)
    assert not accountant.can_call("StudentService.search_students_page")
    today = date.today()
    figures = accountant.service("FinanceDashboardService").get_dashboard_data(
        target_date=today, period_start=today.replace(day=1), period_configured=True,
        period_end=(today.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1),
    )
    assert figures["revenue_period"] >= 1_800_000 and figures["expense_period"] == 7_420_000
    accountant.logout()
    answer = httpx.post(
        "http://127.0.0.1:8765/api/v1/auth/login", trust_env=False,
        headers={"X-Client-Version": APPLICATION_VERSION},
        json={"username": "admin", "password": "admin123", "client_version": APPLICATION_VERSION},
    )
    assert answer.status_code == 401, "the default password does not work"

    published = [
        binding
        for container in _docker("ps", "--quiet", "--filter", PROJECT)
        for bindings in json.loads(subprocess.run(
            ["docker", "inspect", "--format", "{{json .NetworkSettings.Ports}}", container],
            capture_output=True, text=True, check=True,
        ).stdout).values()
        for binding in bindings or []
    ]
    assert published == [{"HostIp": "127.0.0.1", "HostPort": "8765"}]

    # A second start keeps the data and the password.
    assert password in _trial("server")
    assert _students("quanly", password) == 24
