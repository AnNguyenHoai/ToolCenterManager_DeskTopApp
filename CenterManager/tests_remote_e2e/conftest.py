"""TECH-106f: the real application on a real server process and PostgreSQL."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# The seeded data are those of the server tests.
for folder in (ROOT / "src", ROOT / "tests_server", ROOT / "tests_remote_e2e"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# The tests leave the credentials of this computer alone.
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"

from sqlalchemy import create_engine  # noqa: E402

from desktop_app import DesktopApp  # noqa: E402
from other_application import SomebodyElse  # noqa: E402
from real_server import NetworkLink, ServerProcess  # noqa: E402
from test_rpc_writes import _Database  # noqa: E402


@pytest.fixture(scope="session")
def seeded_database():
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for remote end-to-end tests.")
    admin_engine = create_engine(configured_url)
    database = _Database(admin_engine, configured_url)
    try:
        database.snapshot()
        yield database
    finally:
        database.drop()
        admin_engine.dispose()


@pytest.fixture
def database(seeded_database):
    seeded_database.restore()
    return seeded_database


@pytest.fixture
def server(database, tmp_path):
    """A fresh process for each test, so the sign-in limiter starts empty."""
    process = ServerProcess(database.url, tmp_path / "server.log")
    process.start()
    yield process
    process.stop()
    assert "Traceback" not in process.log(), process.log()[-4000:]


@pytest.fixture
def link(server):
    """Opens a relay to the server; without arguments it only passes data on."""
    opened: list[NetworkLink] = []

    def open_link(**kwargs) -> NetworkLink:
        opened.append(NetworkLink(server.port, **kwargs))
        return opened[-1]

    yield open_link
    for item in opened:
        item.close()


@pytest.fixture
def app(server) -> DesktopApp:
    return DesktopApp(server.url)


@pytest.fixture
def start_other(server, database, tmp_path):
    """Opens the application of another user, in a process of its own."""
    started: list[SomebodyElse] = []

    def start(username: str) -> SomebodyElse:
        started.append(SomebodyElse(
            server.url, database.ids, tmp_path / f"{username}.log", username
        ))
        return started[-1]

    yield start
    for other in started:
        if other.process.poll() is None:
            other.process.kill()
        other.process.communicate()


@pytest.fixture
def somebody_else(start_other) -> SomebodyElse:
    return start_other("manager")
