"""TECH-111c: a client computer asks for its server once and never falls back to local data."""

from __future__ import annotations

import datetime
import http.server
import json
import socket
import ssl
import sys
import threading
import time
from contextlib import contextmanager

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from centermanager import remote_app
from centermanager.client.server_address import (
    ServerCheckError,
    ServerProblem,
    check_server,
    parse_server_address,
)
from centermanager.core import application_identity, version
from centermanager.core.application_identity import DOWNLOAD_PAGE
from centermanager.core import config as config_module
from centermanager.core.config import Config
from centermanager.ui import remote_server_dialog
from centermanager.ui.remote_errors import UPDATE_REQUIRED_TEXT
from centermanager.ui.remote_login_dialog import RemoteLoginDialog
from centermanager.ui.remote_server_dialog import (
    CHECKING_TEXT,
    INVALID_ADDRESS_TEXT,
    PROBLEM_TEXTS,
    RemoteServerDialog,
)

OLD, NEW = "https://old.example.com", "https://new.example.com"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


# --- The address ---------------------------------------------------------------


@pytest.mark.parametrize("text, url", (
    ("app.example.com", "https://app.example.com"),
    ("  https://app.example.com/ ", "https://app.example.com"),
    ("HTTPS://App.Example.COM", "https://app.example.com"),
    ("app.example.com:8443", "https://app.example.com:8443"),
    ("http://localhost:8000", "http://localhost:8000"),
    ("http://127.0.0.1:8765/", "http://127.0.0.1:8765"),
))
def test_an_address_is_understood_as_people_type_it(text, url) -> None:
    assert parse_server_address(text) == url


@pytest.mark.parametrize("text", (
    "", "   ", "https://", "http://app.example.com", "ftp://app.example.com", "app example.com",
    "https://user:secret@app.example.com", "https://app.example.com?x=1",
    "app.example.com:port", "app.example.com:0", "app.example.com:99999", "https://[::1",
))
def test_an_unusable_address_is_refused(text) -> None:
    with pytest.raises(ValueError):
        parse_server_address(text)


# --- What answers there: real sockets, so the errors are those of the system -----


class _Handler(http.server.BaseHTTPRequestHandler):
    status, body = 200, {"status": "ok", "db": "ok"}

    def do_GET(self) -> None:
        assert self.path == "/api/v1/health"
        body = self.body if isinstance(self.body, bytes) else json.dumps(self.body).encode()
        self.send_response(self.status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


@contextmanager
def _serving(status: int = 200, body=None, *, tls: ssl.SSLContext | None = None):
    handler = type("Handler", (_Handler,), {
        "status": status, "body": _Handler.body if body is None else body,
    })
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.handle_error = lambda *_args: None  # a refused handshake
    if tls is not None:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"{'http' if tls is None else 'https'}://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def _check(url: str, timeout: float = 5.0) -> None:
    # Without the proxy that the computer of the test may use.
    check_server(url, "1.0.0", client=httpx.Client(
        base_url=url, timeout=timeout, trust_env=False
    ))


def _problem(url: str, timeout: float = 5.0) -> ServerProblem:
    with pytest.raises(ServerCheckError) as caught:
        _check(url, timeout)
    return caught.value.problem


@pytest.fixture(scope="module")
def self_signed(tmp_path_factory) -> ssl.SSLContext:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    path = tmp_path_factory.mktemp("tls") / "server.pem"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ) + certificate.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(path)
    return context


def test_a_working_server_is_accepted() -> None:
    with _serving() as url:
        _check(url)


@pytest.mark.parametrize("status, body, problem", (
    (503, {"status": "degraded", "db": "error"}, ServerProblem.SERVER_FAILING),
    (502, b"<html>Bad gateway</html>", ServerProblem.SERVER_FAILING),
    (404, b"<html>Not found</html>", ServerProblem.NOT_CENTERMANAGER),
    (301, b"", ServerProblem.NOT_CENTERMANAGER),
    (200, b"<html>Welcome</html>", ServerProblem.NOT_CENTERMANAGER),
    (200, ["ok"], ServerProblem.NOT_CENTERMANAGER),
    (200, {"status": "ok"}, ServerProblem.NOT_CENTERMANAGER),
))
def test_an_answer_that_is_not_a_working_server(status, body, problem) -> None:
    with _serving(status, body) as url:
        assert _problem(url) is problem


def test_an_unknown_name() -> None:
    assert _problem("https://no-such-server.invalid") is ServerProblem.NOT_FOUND


def test_an_untrusted_certificate(self_signed) -> None:
    with _serving(tls=self_signed) as url:
        assert _problem(url) is ServerProblem.BAD_CERTIFICATE


def test_a_server_that_does_not_answer_in_time() -> None:
    with socket.create_server(("127.0.0.1", 0)) as silent:
        url = f"http://127.0.0.1:{silent.getsockname()[1]}"
        assert _problem(url, timeout=0.3) is ServerProblem.TIMEOUT


def test_a_computer_that_refuses_the_connection() -> None:
    with socket.create_server(("127.0.0.1", 0)) as closed:
        port = closed.getsockname()[1]
    assert _problem(f"http://127.0.0.1:{port}") is ServerProblem.NO_CONNECTION


# --- The dialog ------------------------------------------------------------------


def _wait_until(condition) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline
        QApplication.processEvents()
        time.sleep(0.005)


def _checked(monkeypatch, outcome: Exception | None) -> RemoteServerDialog:
    def check(_url, _version) -> None:
        if outcome is not None:
            raise outcome
    monkeypatch.setattr(remote_server_dialog, "check_server", check)
    dialog = RemoteServerDialog()
    dialog.address_edit.setText("app.example.com")
    dialog.check_button.click()
    _wait_until(lambda: dialog.status_label.text() != CHECKING_TEXT)
    return dialog


def test_every_problem_has_its_own_text() -> None:
    assert set(PROBLEM_TEXTS) == set(ServerProblem)
    assert len({INVALID_ADDRESS_TEXT, *PROBLEM_TEXTS.values()}) == len(ServerProblem) + 1


@pytest.mark.parametrize("problem", list(ServerProblem))
def test_a_problem_is_named_and_the_address_is_not_accepted(qapp, monkeypatch, problem) -> None:
    dialog = _checked(monkeypatch, ServerCheckError(problem))
    assert dialog.status_label.text() == PROBLEM_TEXTS[problem]
    assert not dialog.continue_button.isEnabled() and dialog.server_url is None
    assert dialog.check_button.isEnabled() and not dialog.address_edit.isReadOnly()


def test_an_unexpected_error_leaves_the_dialog_usable(qapp, monkeypatch) -> None:
    dialog = _checked(monkeypatch, RuntimeError("x"))
    assert dialog.status_label.text() == remote_server_dialog.UNEXPECTED_TEXT
    assert dialog.check_button.isEnabled() and not dialog.continue_button.isEnabled()


def test_an_invalid_address_is_not_sent_anywhere(qapp, monkeypatch) -> None:
    monkeypatch.setattr(
        remote_server_dialog, "check_server", lambda *_args: pytest.fail("it was sent")
    )
    dialog = RemoteServerDialog()
    dialog.address_edit.setText("http://app.example.com")
    dialog.check_button.click()
    assert dialog.status_label.text() == INVALID_ADDRESS_TEXT
    assert not dialog.continue_button.isEnabled()


def test_a_checked_address_is_accepted_until_it_is_edited(qapp, monkeypatch) -> None:
    dialog = _checked(monkeypatch, None)
    assert dialog.continue_button.isEnabled() and dialog.continue_button.isDefault()
    assert dialog.server_url == "https://app.example.com"
    dialog.address_edit.textEdited.emit("other.example.com")
    assert not dialog.continue_button.isEnabled() and dialog.server_url is None


def test_the_window_works_during_the_check_and_can_be_closed(qapp, monkeypatch) -> None:
    release, ended = threading.Event(), threading.Event()

    def slow(_url, _version) -> None:
        release.wait(10)
        ended.set()

    monkeypatch.setattr(remote_server_dialog, "check_server", slow)
    dialog = RemoteServerDialog()
    dialog.address_edit.setText("app.example.com")
    dialog.check_button.click()  # returns at once
    assert not ended.is_set() and dialog.status_label.text() == CHECKING_TEXT
    assert not dialog.check_button.isEnabled() and dialog.cancel_button.isEnabled()
    dialog.cancel_button.click()
    release.set()
    assert ended.wait(10)
    for _ in range(20):
        QApplication.processEvents()
        time.sleep(0.005)
    assert dialog.server_url is None and dialog.result() == QDialog.DialogCode.Rejected


# --- Starting: asked once, then remembered -----------------------------------------


@pytest.fixture
def started(qapp, monkeypatch, tmp_path):
    """run_remote_app without a network; ``answers`` are those of the address dialog."""

    class Start:
        path = tmp_path / "config.json"
        answers: list[str | None] = []
        sign_ins: list = []
        asked: list[str] = []
        signed_in_to: list[str] = []
        backends: list = []

    start = Start()
    start.answers, start.sign_ins, start.asked = [], [], []
    start.signed_in_to, start.backends = [], []
    monkeypatch.setattr(remote_app, "forget_stored_session", lambda: None)
    monkeypatch.setattr(
        config_module, "get_paths", lambda: type("Paths", (), {"config_file": start.path})
    )

    def ask(dialog) -> int:
        start.asked.append(dialog.address_edit.text())
        dialog._server_url = start.answers.pop(0)
        return int(dialog._server_url is not None)

    real_backend = remote_app.RemoteBackend

    def backend(*args, **kwargs):
        start.backends.append(real_backend(*args, **kwargs))
        return start.backends[-1]

    def sign_in(dialog) -> int:
        start.signed_in_to.append(dialog.server_label.text())
        return start.sign_ins.pop(0)(dialog) if start.sign_ins else 0

    monkeypatch.setattr(RemoteServerDialog, "exec", ask)
    monkeypatch.setattr(RemoteLoginDialog, "exec", sign_in)
    monkeypatch.setattr(remote_app, "RemoteBackend", backend)

    def run() -> int:
        config = Config(config_module.load_config(start.path))
        return remote_app.run_remote_app(qapp, config)

    start.run = run
    return start


def _write(path, data: dict) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def test_the_address_is_asked_once_and_other_settings_stay(started) -> None:
    _write(started.path, {"backend": {"mode": "remote"}, "other": {"kept": 1}})
    started.answers = [NEW]
    assert started.run() == 0 and started.run() == 0
    assert started.asked == [""]
    assert started.signed_in_to == ["Máy chủ: new.example.com"] * 2
    saved = json.loads(started.path.read_text(encoding="utf-8"))
    assert saved["backend"] == {"mode": "remote", "server_url": NEW}
    assert saved["other"] == {"kept": 1}


def test_cancelling_the_first_question_saves_nothing(started) -> None:
    _write(started.path, {"backend": {"mode": "remote"}})
    before = started.path.read_bytes()
    started.answers = [None]
    assert started.run() == 0
    assert started.signed_in_to == [] and started.path.read_bytes() == before


def test_an_address_that_cannot_be_saved_is_used_this_time(started, monkeypatch) -> None:
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *args: shown.append(args)))

    def full(*_args) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(config_module, "save_config", full)
    _write(started.path, {"backend": {"mode": "remote"}})
    started.answers = [NEW]
    assert started.run() == 0
    assert started.signed_in_to == ["Máy chủ: new.example.com"] and len(shown) == 1


def _change_server(dialog) -> int:
    dialog.change_server_button.click()
    return dialog.result()


def test_another_server_starts_without_the_session_of_the_old_one(started, monkeypatch) -> None:
    _write(started.path, {"backend": {"mode": "remote", "server_url": OLD}})
    ended = []

    def half_signed_in(dialog) -> int:
        # As after a cancelled forced password change: signed in, no window yet.
        backend = started.backends[0]
        backend._user = object()
        backend.auth.token_store.save("old-token", "2999-01-01T00:00:00Z")

        def refuse(_method, path, *, json, **_options) -> None:
            ended.append((path, json["refresh_token"]))
            raise httpx.ConnectError("refused")

        monkeypatch.setattr(backend.auth.transport, "request", refuse)
        dialog.password_edit.setText("secret")
        return _change_server(dialog)

    def check_new(dialog) -> int:
        assert dialog.password_edit.text() == "" and dialog.username_edit.text() == ""
        return 0

    started.sign_ins = [half_signed_in, check_new]
    started.answers = [NEW]
    assert started.run() == 0
    assert started.asked == [OLD]
    assert started.signed_in_to == ["Máy chủ: old.example.com", "Máy chủ: new.example.com"]
    old, new = started.backends
    assert ended == [("/api/v1/auth/logout", "old-token")] and old.user is None
    assert new.auth.token_store.load() is None and new.user is None
    assert new.auth.transport.server_url == NEW
    assert json.loads(started.path.read_text(encoding="utf-8"))["backend"]["server_url"] == NEW


def test_cancelling_the_change_returns_to_the_same_server(started) -> None:
    _write(started.path, {"backend": {"mode": "remote", "server_url": OLD}})
    before = started.path.read_bytes()
    started.sign_ins, started.answers = [_change_server], [None]
    assert started.run() == 0
    assert started.signed_in_to == ["Máy chủ: old.example.com"] * 2
    assert started.path.read_bytes() == before


def test_signing_in_again_in_the_open_window_offers_no_other_server(qapp) -> None:
    dialog = RemoteLoginDialog(None, username="teacher")
    assert not hasattr(dialog, "change_server_button")


def test_an_outdated_app_says_where_the_new_one_is(qapp) -> None:
    assert DOWNLOAD_PAGE in UPDATE_REQUIRED_TEXT
    dialog = RemoteLoginDialog(None, server_name="app.example.com")
    dialog._show_error("Invalid username or password.")
    assert dialog.download_label.isHidden()
    dialog._show_error(UPDATE_REQUIRED_TEXT)
    assert not dialog.download_label.isHidden()
    assert DOWNLOAD_PAGE in dialog.download_label.text()


# --- The package decides what a missing setting means ---------------------------------


@pytest.fixture
def packaged(monkeypatch, tmp_path):
    def as_package(**manifest) -> None:
        (tmp_path / "RELEASE_MANIFEST.json").write_text(json.dumps({
            "application": "CenterManager", "version": "1.0.0", **manifest,
        }), encoding="utf-8")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "CenterManager.exe"))
    return as_package


@pytest.mark.parametrize("content", (
    None, "{", "{}", '{"backend": null}', '{"backend": {"mode": ""}}',
    '{"backend": {"mode": null}}', '{"backend": {"server_url": "https://a.example"}}',
))
def test_the_server_package_never_falls_back_to_local(packaged, tmp_path, content) -> None:
    packaged(edition=version.SERVER_EDITION)
    path = tmp_path / "config.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    assert Config(config_module.load_config(path)).get("backend.mode") == "remote"


@pytest.mark.parametrize("mode", ("local", "remote", "remot"))
def test_a_mode_in_the_file_wins_in_both_packages(packaged, tmp_path, mode) -> None:
    path = tmp_path / "config.json"
    _write(path, {"backend": {"mode": mode}})
    for manifest in ({}, {"edition": version.SERVER_EDITION}):
        packaged(**manifest)
        assert Config(config_module.load_config(path)).get("backend.mode") == mode


def test_the_other_package_and_the_source_stay_local(packaged, tmp_path) -> None:
    missing = tmp_path / "config.json"
    assert not version.is_server_edition()
    assert config_module.load_config(missing)["backend"] == {"mode": "local", "server_url": ""}
    packaged()
    assert not version.is_server_edition()
    assert config_module.load_config(missing)["backend"] == {"mode": "local", "server_url": ""}


def test_the_packages_are_two_applications_for_windows() -> None:
    assert (
        application_identity.WINDOWS_SERVER_APP_USER_MODEL_ID
        != application_identity.WINDOWS_APP_USER_MODEL_ID
    )
