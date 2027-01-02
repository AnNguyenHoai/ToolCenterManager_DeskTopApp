"""TECH-106d: the desktop window in server mode, without a server installed.

The answers of the server are scripted here, so these tests also run on the
Windows shards. tests_remote_ui runs the same window on the real server.
"""

from __future__ import annotations

import ast
import inspect
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

import centermanager.app as local_app
import centermanager.remote_app as remote_app
from centermanager.client import (
    AuthClient,
    HTTPTransport,
    RemoteBackend,
    RemoteCollaborationAdapter,
    RemoteHTTPError,
    ServerUnavailable,
    SessionExpired,
    WriteOutcomeUnknown,
)
from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock, reset_clock
from centermanager.core.config import Config
from centermanager.core.current_user import set_current_user
from centermanager.events.event_bus import EventBus
from centermanager.platform.business.guard import WriteGuard
from centermanager.ui import remote_main_window
from centermanager.ui.edit_access import (
    NOT_PERMITTED_TEXT,
    UNSUPPORTED_TEXT,
    can,
    lock_local_only,
    restrict,
    use_server_permissions,
)
from centermanager.ui.main_window import MainWindow
from centermanager.ui.remote_errors import (
    CONNECTION_LOST_TEXT,
    SESSION_EXPIRED_TEXT,
    UPDATE_REQUIRED_TEXT,
    RemoteErrorPresenter,
    connection_error_text,
    server_error_text,
)
from centermanager.ui.remote_login_dialog import (
    NO_SERVER_TEXT,
    WRONG_PASSWORD_TEXT,
    RemoteLoginDialog,
)
from centermanager.ui.remote_server_dialog import RemoteServerDialog
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT, save_error_text
from centermanager.wire import encode

# Without ClassService the class workspace is locked, as for a role without class.view.
READS = {"StudentOverviewService.list_student_page", "StudentService.list_students"}
WRITES = {"StudentService.create_student"}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _local_mode_afterwards():
    yield
    use_server_permissions(None)
    set_current_user(None)


class _MemoryTokenStore:
    value = None

    def save(self, token, expiry) -> None:
        self.value = (token, expiry)

    def load(self):
        return self.value

    def clear(self) -> None:
        self.value = None


class _Server:
    """Answers sign-in, and every service call with ``answer``."""

    def __init__(self) -> None:
        self.answer = self.empty
        self.login_status = 200
        self.calls: list[str] = []

    @staticmethod
    def empty(name: str) -> httpx.Response:
        rows = ([], 0) if name.endswith("_page") else []
        if name == "StudentOverviewService.list_student_page":
            rows = {
                "rows": [], "total": 0, "page": 1, "matching_ids": [], "class_names": [],
                "active_students": 0,
            }
        return httpx.Response(200, json={"result": encode(rows), "events": []})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/auth/login":
            if self.login_status != 200:
                return httpx.Response(self.login_status, json={"detail": "refused"})
            return httpx.Response(200, json={
                "access_token": "a", "refresh_token": "r",
                "refresh_expires_at": "2999-01-01T00:00:00+00:00", "user": {},
            })
        if path == "/api/v1/auth/me":
            return httpx.Response(200, json={
                "user": {
                    "id": 1, "username": "teacher", "full_name": "Test Teacher",
                    "email": None, "phone": None, "is_active": True, "role_id": 1,
                    "force_password_change": False, "last_login": None,
                },
                "role": {
                    "id": 1, "name": "teacher", "display_name": "Teacher",
                    "description": None, "is_system": True,
                    "permissions": [{
                        "id": 1, "name": Capability.STUDENT_VIEW.value,
                        "description": None, "category": None,
                    }],
                },
            })
        if path == "/api/v1/rpc/manifest":
            return httpx.Response(200, json={
                "methods": sorted(READS | WRITES),
                "access": {**dict.fromkeys(READS, "read"), **dict.fromkeys(WRITES, "write")},
            })
        if path == "/api/v1/rpc":
            body = json.loads(request.content)
            name = f"{body['service']}.{body['method']}"
            self.calls.append(name)
            return self.answer(name)
        return httpx.Response(401, json={"detail": "expired"})


class _Desktop:
    def __init__(self) -> None:
        self.server = _Server()
        client = httpx.Client(
            transport=httpx.MockTransport(self.server), base_url="https://server.test"
        )
        self.errors = RemoteErrorPresenter()
        bus = EventBus()
        self.backend = RemoteBackend(
            AuthClient(
                HTTPTransport("https://server.test", "1.0.0", client=client),
                _MemoryTokenStore(),
            ),
            "1.0.0", event_dispatcher=bus, observer=self.errors,
        )
        self.backend.login("teacher", "secret")
        self.window = remote_app.create_main_window(
            self.backend, bus, self.errors, server_name="server.test"
        )
        self.window.show()
        self.window._on_workspace_selected("student")
        self.window.student_workspace.navigate_to("students")
        QApplication.processEvents()
        self.banner = self.window.connection_banner
        assert self.banner.isHidden()

    def create_student(self) -> None:
        self.window._student_service.create_student(full_name="Somebody")

    def list_students(self) -> None:
        self.window._student_service.list_students()


@pytest.fixture
def desktop(qapp):
    item = _Desktop()
    yield item
    item.window.close()
    item.window.deleteLater()
    qapp.processEvents()


def _sign_in(dialog: RemoteLoginDialog) -> None:
    dialog.login_btn.click()
    deadline = time.monotonic() + 20
    while dialog.is_waiting() and time.monotonic() < deadline:
        QApplication.processEvents()
    assert not dialog.is_waiting()


def _answer_status(status: int):
    return lambda _name: httpx.Response(status, json={})


def _lose_connection(_name: str) -> httpx.Response:
    raise httpx.ReadTimeout("lost")


# --- Each kind of problem, shown in one place ---------------------------------


def test_lost_connection_shows_a_banner_and_retry_reads_again(desktop) -> None:
    desktop.server.answer = _lose_connection
    with pytest.raises(ServerUnavailable):
        desktop.list_students()
    QApplication.processEvents()
    assert desktop.banner.isVisible() and desktop.banner.label.text() == CONNECTION_LOST_TEXT
    assert desktop.banner.retry_button.isVisible()
    assert not desktop.banner.sign_in_button.isVisible()

    desktop.banner.retry_button.click()
    QApplication.processEvents()
    assert desktop.banner.isVisible(), "the server is still away"

    desktop.server.answer, desktop.server.calls = desktop.server.empty, []
    desktop.banner.retry_button.click()
    QApplication.processEvents()
    assert desktop.server.calls == ["StudentOverviewService.list_student_page"]
    assert not desktop.banner.isVisible()


def test_after_an_outage_nothing_is_sent_until_the_event_loop_runs(desktop) -> None:
    desktop.server.answer, desktop.server.calls = _lose_connection, []
    with pytest.raises(ServerUnavailable):
        desktop.list_students()
    desktop.server.answer = desktop.server.empty
    with pytest.raises(ServerUnavailable):
        desktop.list_students()
    with pytest.raises(ServerUnavailable):
        desktop.create_student()
    assert desktop.server.calls == ["StudentService.list_students"]

    QApplication.processEvents()
    assert desktop.banner.isVisible()
    desktop.create_student()
    assert desktop.server.calls[-1] == "StudentService.create_student"


def test_server_error_is_not_called_a_lost_connection(desktop) -> None:
    desktop.server.answer = _answer_status(500)
    with pytest.raises(RemoteHTTPError):
        desktop.list_students()
    QApplication.processEvents()
    assert desktop.banner.label.text() == server_error_text(500)
    assert "Mất kết nối" not in desktop.banner.label.text()
    assert desktop.banner.isVisible() and desktop.banner.retry_button.isVisible()


def test_page_that_loads_in_part_keeps_the_banner(desktop) -> None:
    desktop.server.answer = _answer_status(500)
    with pytest.raises(RemoteHTTPError):
        desktop.list_students()
    desktop.server.answer = desktop.server.empty
    desktop.list_students()
    QApplication.processEvents()
    assert desktop.banner.isVisible()


@pytest.mark.parametrize("reload_now", (True, False))
def test_unknown_outcome_warns_and_offers_to_reload(desktop, monkeypatch, reload_now) -> None:
    shown: list[str] = []

    class Box(QMessageBox):
        def exec(self):
            shown.append(self.text())
            self._chosen = next(
                button for button in self.buttons()
                if button.text() == ("Tải lại" if reload_now else "Đóng")
            )

        def clickedButton(self):
            return self._chosen

    monkeypatch.setattr(remote_main_window, "QMessageBox", Box)
    desktop.server.answer = _lose_connection
    with pytest.raises(WriteOutcomeUnknown):
        desktop.create_student()
    desktop.server.answer, desktop.server.calls = desktop.server.empty, []
    QApplication.processEvents()
    assert shown == [OUTCOME_UNKNOWN_TEXT] and shown[0].startswith("Chưa chắc đã lưu")
    assert desktop.server.calls == ["StudentOverviewService.list_student_page"] * reload_now


def test_outdated_application_is_asked_to_update(desktop, monkeypatch) -> None:
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", staticmethod(lambda _parent, _title, text: shown.append(text))
    )
    desktop.server.answer = _answer_status(426)
    with pytest.raises(RemoteHTTPError):
        desktop.list_students()
    QApplication.processEvents()
    assert shown == [UPDATE_REQUIRED_TEXT] and "cập nhật" in shown[0]
    assert not desktop.banner.isVisible()


def test_expired_session_signs_in_again_on_the_same_screen(desktop, monkeypatch) -> None:
    dialogs: list[RemoteLoginDialog] = []

    def sign_in(dialog) -> int:
        dialogs.append(dialog)
        desktop.server.answer, desktop.server.calls = desktop.server.empty, []
        dialog.password_edit.setText("secret")
        _sign_in(dialog)
        return dialog.result()

    monkeypatch.setattr(RemoteLoginDialog, "exec", sign_in)
    page = desktop.window.student_workspace.content_stack.currentWidget()
    desktop.server.answer = _answer_status(401)
    for _ in range(2):
        with pytest.raises(SessionExpired):
            desktop.list_students()
    QApplication.processEvents()

    assert len(dialogs) == 1
    assert dialogs[0].username_edit.text() == "teacher" and dialogs[0].username_edit.isReadOnly()
    assert desktop.window.central_stack.currentWidget() is desktop.window.student_workspace
    assert desktop.window.student_workspace.content_stack.currentWidget() is page
    assert "StudentOverviewService.list_student_page" in desktop.server.calls
    assert desktop.banner.isHidden()


def test_cancelled_sign_in_can_be_started_again(desktop, monkeypatch) -> None:
    opened: list[int] = []
    monkeypatch.setattr(RemoteLoginDialog, "exec", lambda _dialog: opened.append(1) or 0)
    desktop.server.answer = _answer_status(401)
    with pytest.raises(SessionExpired):
        desktop.list_students()
    QApplication.processEvents()
    assert desktop.banner.label.text() == SESSION_EXPIRED_TEXT
    assert not desktop.banner.retry_button.isVisible()
    desktop.banner.sign_in_button.click()
    assert len(opened) == 2


def test_domain_errors_stay_with_the_screen(desktop) -> None:
    for status in (403, 404, 409, 422):
        desktop.server.answer = _answer_status(status)
        with pytest.raises(RemoteHTTPError):
            desktop.list_students()
    QApplication.processEvents()
    assert desktop.banner.isHidden()


def test_error_texts() -> None:
    assert connection_error_text(ServerUnavailable(status_code=503)) == CONNECTION_LOST_TEXT
    assert connection_error_text(RemoteHTTPError(500, "x")) == server_error_text(500)
    assert connection_error_text(ValueError("x")) is None
    assert connection_error_text(None) is None
    assert save_error_text(WriteOutcomeUnknown(), "Nothing was saved") == OUTCOME_UNKNOWN_TEXT
    assert save_error_text(ValueError("x"), "Nothing was saved") == "Nothing was saved"


@pytest.mark.parametrize("status, expected", (
    (426, UPDATE_REQUIRED_TEXT), (503, NO_SERVER_TEXT), (401, WRONG_PASSWORD_TEXT),
    (422, WRONG_PASSWORD_TEXT),
    (500, "Máy chủ gặp lỗi (mã 500). Hãy thử lại; nếu vẫn lỗi, hãy báo quản trị viên."),
    (423, "Tài khoản đã bị khóa. Hãy báo quản trị viên."),
    (429, "Đã đăng nhập quá nhiều lần liên tiếp. Hãy đợi một phút rồi thử lại."),
))
def test_sign_in_dialog_explains_the_problem(desktop, status, expected) -> None:
    desktop.server.login_status = status
    dialog = RemoteLoginDialog(desktop.backend.permission_service)
    dialog.username_edit.setText("teacher")
    dialog.password_edit.setText("secret")
    _sign_in(dialog)
    assert dialog.error_label.text() == expected
    assert dialog.result() == 0


# --- Nothing local behind the window --------------------------------------------


def test_locked_services_are_absent_and_every_argument_is_decided(desktop) -> None:
    window = desktop.window
    for name in remote_app._LOCKED_SERVICES:
        assert getattr(window, f"_{name}") is None, name
    for name in ("_transaction", "_poller", "_sync_service", "_platform_context"):
        assert getattr(window, name) is None
    decided = {
        *remote_app._SERVER_SERVICES, *remote_app._LOCKED_SERVICES,
        "student_service", "document_service", "teacher_document_service",
        "export_service", "import_service", "report_service",
        "monthly_attendance_exception_service", "income_service",
        "employee_document_service", "attachment_service",
        "finance_period_service", "expense_service", "wallet_transfer_service",
        "permission_service", "collaboration_manager",
        "employee_schedule_service", "employee_working_time_service",
        "employee_work_registration_service", "configuration_service",
        "notification_service", "event_bus", "platform_context", "sync_service",
        "transaction_manager", "poller", "parent", "self",
    }
    assert set(inspect.signature(MainWindow.__init__).parameters) == decided


@pytest.mark.parametrize("zone, offset", [
    ("Asia/Tokyo", 9), (None, None), ("Not/A_Zone", None),
])
def test_dates_follow_the_zone_that_the_server_names(zone, offset) -> None:
    computer = get_clock()
    try:
        remote_app.use_center_clock(zone)
        if offset is None:
            assert get_clock() is computer, "an older or misconfigured server"
        else:
            now = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=offset)
            assert abs(get_clock().now() - now) < timedelta(minutes=1)
    finally:
        reset_clock()


def test_adapter_lists_its_members_and_never_locks(desktop) -> None:
    adapter = desktop.window._collaboration_manager
    assert isinstance(adapter, RemoteCollaborationAdapter)
    assert adapter.ensure_write() and adapter.is_writing() and adapter.is_initialized()
    assert adapter.get_session_id() is None
    assert adapter.get_lock_status()["locked"] is False
    assert adapter.get_health()["status"] == "HEALTHY"
    assert adapter.get_diagnostics()["user"] == "teacher"
    assert "__getattr__" not in vars(RemoteCollaborationAdapter)
    with pytest.raises(AttributeError):
        adapter.request_write
    assert WriteGuard(adapter).can_write()
    desktop.backend.forget_session()
    assert not adapter.ensure_write()
    assert not WriteGuard(adapter).can_write()


@pytest.mark.parametrize("url", (
    "", "http://server.example.com", "ftp://server.example.com",
    "https://user:secret@server.example.com",
))
def test_without_a_usable_server_url_the_address_is_asked_for(qapp, monkeypatch, url) -> None:
    """Since TECH-111c; before, the app showed a message and ended."""
    asked: list[RemoteServerDialog] = []
    monkeypatch.setattr(RemoteServerDialog, "exec", lambda dialog: asked.append(dialog) or 0)
    monkeypatch.setattr(
        remote_app, "HTTPTransport", lambda *_args: pytest.fail("an unusable address was used")
    )
    config = Config({"backend": {"mode": "remote", "server_url": url}})
    assert remote_app.run_remote_app(qapp, config) == 0
    assert len(asked) == 1
    shown = asked[0].status_label.text() + asked[0].address_edit.text()
    assert "secret" not in shown
    assert ("HTTPS" in shown) == bool(url), "a first start is no error"


@pytest.mark.parametrize("url", ("https://server.example.com", "http://localhost:8000"))
def test_accepted_server_url_reaches_the_sign_in(qapp, monkeypatch, url) -> None:
    removed = []
    monkeypatch.setattr(remote_app, "forget_stored_session", lambda: removed.append(True))
    monkeypatch.setattr(RemoteLoginDialog, "exec", lambda _dialog: 0)
    config = Config({"backend": {"mode": "remote", "server_url": url}})
    assert remote_app.run_remote_app(qapp, config) == 0
    assert removed == [True], "the session of an older version is not used"


def _start(monkeypatch, tmp_path, qapp, mode: str) -> tuple[int, list[str]]:
    reached: list[str] = []
    paths = SimpleNamespace(
        ensure_directories=lambda: None, logs_dir=tmp_path, runtime_root=tmp_path
    )
    monkeypatch.setattr(local_app, "get_paths", lambda: paths)
    monkeypatch.setattr(local_app, "init_config", lambda: None)
    monkeypatch.setattr(local_app, "get_config", lambda: Config({"backend": {"mode": mode}}))
    monkeypatch.setattr(local_app, "setup_logging", lambda **_kwargs: None)
    monkeypatch.setattr(local_app, "configure_windows_app_identity", lambda: None)
    monkeypatch.setattr(local_app, "QApplication", lambda _argv: qapp)
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *_args: None))

    class Bootstrap:
        def run(self) -> bool:
            reached.append("local")
            return False

    monkeypatch.setattr(local_app, "BootstrapManager", Bootstrap)
    monkeypatch.setattr(
        remote_app, "run_remote_app", lambda *_args: reached.append("remote") or 0
    )
    return local_app.main(), reached


@pytest.mark.parametrize("mode, expected", (
    ("local", ["local"]), ("", ["local"]), ("remote", ["remote"]), ("Remote", ["remote"]),
    ("remot", []),
))
def test_start_up_takes_exactly_one_path(monkeypatch, tmp_path, qapp, mode, expected) -> None:
    exit_code, reached = _start(monkeypatch, tmp_path, qapp, mode)
    assert reached == expected
    assert exit_code == (0 if expected == ["remote"] else 1)


def test_remote_start_up_module_names_no_local_runtime() -> None:
    tree = ast.parse(inspect.getsource(remote_app))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not {name for name in imported if name.startswith((
        "centermanager.database", "centermanager.platform.sync",
        "centermanager.platform.collaboration", "centermanager.app",
    ))}


# --- Controls ----------------------------------------------------------------


def test_local_mode_leaves_controls_alone(qapp) -> None:
    button = QPushButton("Save")
    button.setToolTip("Original")
    for enabled in (True, False):
        button.setEnabled(enabled)
        restrict(button, "StudentService.create_student", capability="user.manage")
        lock_local_only(button)
        assert button.isEnabled() is enabled and button.toolTip() == "Original"
    assert can("Anything.at_all", capability="user.manage")


def test_server_mode_only_takes_away(qapp) -> None:
    use_server_permissions(SimpleNamespace(
        can_call=lambda name: name == "A.allowed", has_capability=lambda name: name == "yes"
    ))
    button = QPushButton("Save")
    button.setToolTip("Original")
    button.setStyleSheet("color: red;")

    restrict(button, "A.allowed", "A.denied")
    assert not button.isEnabled() and button.toolTip() == NOT_PERMITTED_TEXT
    assert button.graphicsEffect() is not None

    button.setEnabled(True)
    restrict(button, "A.allowed", capability="yes")
    assert button.isEnabled() and button.toolTip() == "Original"
    assert button.graphicsEffect() is None

    restrict(button, "A.allowed", capability="no")
    assert not button.isEnabled()

    button.setEnabled(False)
    restrict(button, "A.allowed")
    assert not button.isEnabled(), "the screen's own reason still counts"

    button.setEnabled(True)
    lock_local_only(button)
    assert not button.isEnabled() and button.toolTip() == UNSUPPORTED_TEXT
