"""The real desktop window on a real server: Qt, FastAPI and PostgreSQL together."""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
# The seeded data and the approved permission table are those of the server tests.
for folder in (ROOT / "src", ROOT / "tests_server"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_FILES_DIR = tempfile.mkdtemp(prefix="cm-test-files-")
atexit.register(shutil.rmtree, _FILES_DIR, ignore_errors=True)
os.environ["CM_SERVER_FILES_DIR"] = _FILES_DIR

from fastapi.testclient import TestClient  # noqa: E402
from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402

from centermanager.client import AuthClient, RemoteBackend  # noqa: E402
from centermanager.core.current_user import set_current_user  # noqa: E402
from centermanager.events.event_bus import EventBus  # noqa: E402
from centermanager.remote_app import create_main_window  # noqa: E402
from centermanager.ui.edit_access import use_server_permissions  # noqa: E402
from centermanager.ui.remote_errors import RemoteErrorPresenter  # noqa: E402
from centermanager.ui.remote_login_dialog import RemoteLoginDialog  # noqa: E402
from centermanager.ui.remote_main_window import RemoteMainWindow  # noqa: E402
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog  # noqa: E402
from centermanager_server.app import create_app  # noqa: E402
from centermanager_server.settings import Settings  # noqa: E402
from test_remote_backend import MemoryTokenStore, RecordingTransport  # noqa: E402
from test_rpc_reads import PASSWORD  # noqa: E402
from test_rpc_writes import _Database  # noqa: E402

RPC = "/api/v1/rpc"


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
        self.client, self.database = client, database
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

    @property
    def finance(self):
        return self.window.finance_workspace

    def open_finance(self, page_id: str, day=None):
        """The finance page, in the current period or in the period of ``day``."""
        window, shell = self.window, self.finance
        if window.central_stack.currentWidget() is not shell:
            window._on_workspace_selected("finance")
        if day is not None:
            combo = shell.period_combo
            combo.setCurrentIndex(next(
                index for index in range(combo.count()) if combo.itemData(index).contains(day)
            ))
        shell.navigate_to(page_id)
        return shell.content_stack.currentWidget()

    def open_student(self, student_id: int, tab: str = ""):
        """The profile of a student, with the tab of this name in front (``documents_tab``)."""
        self.window._on_workspace_selected("student")
        self.student.show_student(student_id)
        page = self.student.detail_page
        if tab:
            page.tab_widget.setCurrentWidget(getattr(page, tab))
        return page

    def open_page(self, workspace: str, page_id: str):
        """A page of the Teacher, Employee or Administration workspace."""
        shell = getattr(self.window, f"{workspace}_workspace")
        if self.window.central_stack.currentWidget() is not shell:
            self.window._on_workspace_selected(workspace)
        shell.navigate_to(page_id)
        return (shell.stack if workspace == "employee" else shell.content_stack).currentWidget()

    def open_teacher(self, teacher_id: int):
        self.open_page("teacher", "teachers")
        self.window.teacher_workspace._on_teacher_selected(teacher_id)
        return self.window.teacher_workspace.detail_page

    def open_employee(self, employee_id: int, tab: str = "Overview"):
        """The profile page of an employee with one tab in front."""
        page = self.open_page("employee", "employees")
        page.edit_selected(
            next(n for n, row in enumerate(page.filtered) if row["_id"] == employee_id)
        )
        profile = self.window.employee_workspace.profile_page
        tabs = profile.tabs
        tabs.setCurrentIndex(next(n for n in range(tabs.count()) if tabs.tabText(n) == tab))
        return profile

    def open_class(self, class_id: int):
        self.window._on_workspace_selected("class")
        self.class_.show_class(class_id)
        return self.class_.detail_page

    def session_window(self, session_id=None, *, editable: bool = True) -> SessionDetailDialog:
        """The window of a session, or of a new one for the seeded class."""
        window = self.window
        return SessionDetailDialog(
            window._session_service, window._class_service, window._attendance_service,
            session_id, class_id=self.ids.class_ if session_id is None else None,
            write_guard=window._collaboration_manager.ensure_write if editable else None,
            parent=window,
        )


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
    # A test may leave typed input behind; nobody is there to answer the question about it.
    monkeypatch.setattr(RemoteMainWindow, "_work_that_would_be_lost", lambda _window: [])
    for item in opened:
        item.window.close()
        item.window.deleteLater()
    qapp.processEvents()
    # processEvents leaves deleteLater() for later, and old windows slow each new one.
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    use_server_permissions(None)
    set_current_user(None)


@pytest.fixture
def broken(desktop, monkeypatch, request):
    """An open window, of the administrator by default, and ways to break what is behind it."""
    opened = desktop(getattr(request, "param", "admin"))
    opened.window._on_workspace_selected("student")
    opened.window._on_workspace_selected("class")
    QApplication.processEvents()
    send = opened.transport.request
    opened.saved = []
    opened.calls, opened.bands, opened.sign_ins, opened.unknown = [], [], [], []
    if hasattr(opened.student, "feedback_controller"):  # not every role may open students
        opened.student.feedback_controller.feedback_requested.connect(opened.bands.append)
    monkeypatch.setattr(RemoteLoginDialog, "exec", lambda _d: opened.sign_ins.append(1) or 0)
    monkeypatch.setattr(
        type(opened.window), "show_outcome_unknown",
        lambda _window, text: opened.unknown.append(text),
    )

    def replace(answer) -> None:
        def request(method, path, **kwargs):
            if path == RPC:
                opened.calls.append(f"{kwargs['json']['service']}.{kwargs['json']['method']}")
            return answer(method, path, **kwargs)
        monkeypatch.setattr(opened.transport, "request", request)

    def lose_connection() -> None:
        def answer(*_args, **_kwargs):
            raise httpx.ConnectError("refused")
        replace(answer)

    def expire_session() -> None:
        replace(lambda *_args, **_kwargs: httpx.Response(401, json={"detail": "expired"}))

    def lose_answers_of_writes() -> None:
        def answer(method, path, **kwargs):
            response = send(method, path, **kwargs)
            body = kwargs.get("json") or {}
            if path == RPC and opened.backend._manifest.is_write(
                f"{body['service']}.{body['method']}"
            ):
                raise httpx.ReadError("lost")
            return response
        replace(answer)

    def restore_connection() -> None:
        """Work again; ``saved`` collects the writes that the server accepted."""
        def answer(method, path, **kwargs):
            response = send(method, path, **kwargs)
            if path == RPC and response.status_code == 200:
                name = f"{kwargs['json']['service']}.{kwargs['json']['method']}"
                if opened.backend._manifest.is_write(name):
                    opened.saved.append(name)
            return response
        replace(answer)

    def fail_on_the_server() -> None:
        replace(lambda *_args, **_kwargs: httpx.Response(
            500, json={"error": {"type": "INTERNAL_ERROR"}}
        ))

    opened.lose_connection = lose_connection
    opened.restore_connection = restore_connection
    opened.fail_on_the_server = fail_on_the_server
    opened.expire_session = expire_session
    opened.lose_answers_of_writes = lose_answers_of_writes
    return opened
