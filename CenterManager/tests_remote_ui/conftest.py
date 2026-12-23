"""The real desktop window on a real server: Qt, FastAPI and PostgreSQL together."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# The seeded data and the approved permission table are those of the server tests.
for folder in (ROOT / "src", ROOT / "tests_server"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fastapi.testclient import TestClient  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402

from centermanager.client import AuthClient, RemoteBackend  # noqa: E402
from centermanager.core.current_user import set_current_user  # noqa: E402
from centermanager.events.event_bus import EventBus  # noqa: E402
from centermanager.remote_app import create_main_window  # noqa: E402
from centermanager.ui.edit_access import use_server_permissions  # noqa: E402
from centermanager.ui.remote_errors import RemoteErrorPresenter  # noqa: E402
from centermanager_server.app import create_app  # noqa: E402
from centermanager_server.settings import Settings  # noqa: E402
from test_remote_backend import MemoryTokenStore, RecordingTransport  # noqa: E402
from test_rpc_reads import PASSWORD  # noqa: E402
from test_rpc_writes import _Database  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="session")
def server():
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for remote UI tests.")
    admin_engine = create_engine(configured_url)
    database = _Database(admin_engine, configured_url)
    try:
        app = create_app(Settings(
            _env_file=None, database_url=database.url,
            jwt_secret="test-only-secret-with-at-least-32-characters",
            min_client_version="0.1.0",
        ))
        with TestClient(app) as client:
            database.snapshot()
            yield client, database
    finally:
        database.drop()
        admin_engine.dispose()


class Desktop:
    """A signed-in window plus what a test needs to look behind it."""

    def __init__(self, client: TestClient, database: _Database, username: str) -> None:
        self.ids = database.ids
        self.factory = database.factory
        limiter = client.app.state.login_rate_limiter
        limiter._by_ip.clear()
        limiter._by_username.clear()
        self.transport = RecordingTransport(client)
        self.errors = RemoteErrorPresenter()
        bus = EventBus()
        self.backend = RemoteBackend(
            AuthClient(self.transport, MemoryTokenStore()), "1.2.0",
            event_dispatcher=bus, observer=self.errors,
        )
        self.backend.login(username, PASSWORD)
        self.window = create_main_window(
            self.backend, bus, self.errors, server_name="localhost"
        )
        self.window.resize(1400, 900)
        self.window.show()

    @property
    def student(self):
        return self.window.student_workspace

    @property
    def class_(self):
        return self.window.class_workspace

    def open_student(self, student_id: int):
        self.window._on_workspace_selected("student")
        self.student.show_student(student_id)
        return self.student.detail_page

    def open_class(self, class_id: int):
        self.window._on_workspace_selected("class")
        self.class_.show_class(class_id)
        return self.class_.detail_page


@pytest.fixture
def desktop(qapp, server, monkeypatch):
    """Open the window for a role; a message box nobody expects fails the test."""
    client, database = server
    database.restore()
    shown: list[tuple[str, str]] = []

    def box(answer):
        def show(_parent, title, text, *_args, **_kwargs):
            shown.append((title, text))
            return answer
        return staticmethod(show)

    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, box(QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "question", box(QMessageBox.StandardButton.Yes))
    opened: list[Desktop] = []

    def open_as(username: str) -> Desktop:
        desktop = Desktop(client, database, username)
        desktop.messages = shown
        opened.append(desktop)
        return desktop

    yield open_as
    for item in opened:
        item.window.close()
        item.window.deleteLater()
    qapp.processEvents()
    use_server_permissions(None)
    set_current_user(None)
