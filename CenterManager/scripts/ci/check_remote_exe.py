#!/usr/bin/env python3
"""Check on Windows that the packaged application works in server mode.

    python scripts/ci/check_remote_exe.py PACKAGE_FOLDER

Starts CenterManager.exe with ``backend.mode=remote`` against a stand-in server
on this computer, signs in through the real dialog and closes the window. The
stand-in server knows one invented user and offers no data, so what is checked
is the package itself: it reaches the sign-in dialog, opens the main window,
knows the center's time zone (Windows itself has no such data), removes the session
that an older version left in the Windows Credential Manager, and stores none there.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

USERNAME, PASSWORD = "exe-check", "not-a-real-password"
REFRESH_TOKEN = "exe-check-refresh-token"
SECONDS = 120


class StandInServer(BaseHTTPRequestHandler):
    """Sign-in only; every other call answers that the server is away."""

    protocol_version = "HTTP/1.1"
    seen: list[str] = []

    def _reply(self, status: int, content: dict) -> None:
        body = json.dumps(content).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.seen.append(self.path)
        if self.path == "/api/v1/auth/login":
            sent = json.loads(body)
            if (sent["username"], sent["password"]) != (USERNAME, PASSWORD):
                self._reply(401, {"detail": "Invalid username or password."})
                return
            self._reply(200, {
                "access_token": "exe-check-access-token", "expires_in": 900,
                "refresh_token": REFRESH_TOKEN, "refresh_expires_at": "2099-01-01T00:00:00Z",
                "user": {"username": USERNAME},
            })
        elif self.path == "/api/v1/auth/me":
            self._reply(200, {
                "user": {
                    "id": 1, "username": USERNAME, "full_name": "Exe Check", "email": None,
                    "phone": None, "is_active": True, "role_id": 1,
                    "force_password_change": False, "last_login": None,
                },
                "role": {
                    "id": 1, "name": "teacher", "display_name": "Teacher",
                    "description": None, "is_system": True, "permissions": [],
                },
                "timezone": "Asia/Ho_Chi_Minh",
                "permissions": [],
            })
        elif self.path == "/api/v1/rpc/manifest":
            self._reply(200, {"methods": [], "access": {}})
        elif self.path == "/api/v1/health":
            self._reply(200, {"status": "ok", "db": "ok"})
        elif self.path == "/api/v1/auth/logout":
            self._reply(200, {"ok": True})
        else:
            self._reply(503, {"detail": "No data in this check."})

    do_GET = do_POST = _handle

    def log_message(self, *_args) -> None:
        pass


def wait_for(what: str, check):
    """Poll until ``check`` answers; a check that raises has no answer yet."""
    deadline = time.monotonic() + SECONDS
    problem: Exception | None = None
    while time.monotonic() < deadline:
        try:
            found = check()
            if found:
                print(f"OK: {what}", flush=True)
                return found
        except Exception as error:  # noqa: BLE001 - reported below
            problem = error
        time.sleep(0.25)
    raise SystemExit(f"FAILED: {what} ({problem!r}); requests: {StandInServer.seen}")


def stored_session() -> str | None:
    from keyring.backends.Windows import WinVaultKeyring

    return WinVaultKeyring().get_password("CenterManager", "default")


def store_session_of_an_older_version() -> None:
    from keyring.backends.Windows import WinVaultKeyring

    WinVaultKeyring().set_password("CenterManager", "default", json.dumps(
        {"refresh_token": "old-token", "refresh_expires_at": "2099-01-01T00:00:00Z"}
    ))


def main(package: Path) -> None:
    from pywinauto import Desktop

    server = ThreadingHTTPServer(("127.0.0.1", 0), StandInServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    config = package / "runtime" / "Config" / "config.json"
    config.write_text(json.dumps({"backend": {
        "mode": "remote", "server_url": f"http://127.0.0.1:{server.server_port}",
    }}), encoding="utf-8")
    assert stored_session() is None, "this computer already has a stored session"
    store_session_of_an_older_version()
    assert stored_session() is not None, "the old session was not stored"

    # The one-file executable shows its windows from a second process.
    application = subprocess.Popen([str(package / "CenterManager.exe")], cwd=package)
    desktop = Desktop(backend="uia")
    try:
        login = desktop.window(title="CenterManager - Đăng nhập", control_type="Window")
        wait_for("the sign-in dialog opens", lambda: login.exists(timeout=0))
        assert stored_session() is None, "the session of an older version is still stored"
        print("OK: the session of an older version is removed", flush=True)
        username, password = wait_for(
            "the dialog has its two fields",
            lambda: login.descendants(control_type="Edit")[:2],
        )
        username.iface_value.SetValue(USERNAME)
        password.iface_value.SetValue(PASSWORD)
        login.child_window(title="Đăng nhập", control_type="Button").wrapper_object().invoke()

        window = desktop.window(title="AnTechKids - Management App", control_type="Window")
        wait_for("the main window opens", lambda: window.exists(timeout=0))
        assert stored_session() is None, "the session must stay in the memory of the window"
        window.wrapper_object().close()
        wait_for("the application ends", lambda: application.poll() is not None)
        assert application.returncode == 0, f"exit code {application.returncode}"
        assert "/api/v1/auth/logout" in StandInServer.seen, StandInServer.seen
        assert stored_session() is None, "a session is stored after sign-out"
        assert not list(package.rglob("*.db")), "server mode created a local database"
        logs = [path.read_text(encoding="utf-8", errors="replace") for path in package.rglob("*.log")]
        assert any("MainWindow shown in server mode" in text for text in logs), "no log to check"
        assert not any("time zone" in text for text in logs), "the package lacks time zone data"
        print("OK: the time zone of the center is known", flush=True)
        print("OK: signed out, nothing left on this computer", flush=True)
    finally:
        if application.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(application.pid)], check=False)
        server.shutdown()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
