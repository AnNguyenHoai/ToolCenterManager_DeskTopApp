#!/usr/bin/env python3
"""Try server mode on one computer, with fake data only.

    python trial/trial.py start    server, fake data, then the application
    python trial/trial.py server   server and fake data only
    python trial/trial.py app      the application only
    python trial/trial.py stop     stop the server, keep the fake data
    python trial/trial.py remove   delete everything that the trial created

Needs Docker Desktop and Python 3.10 or newer. Use a clone of its own: the
script refuses a clone where the local application already has data.
Guide: docs/TRIAL_SERVER_MODE_VI.md
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT = 8765
SERVER_URL = f"http://127.0.0.1:{PORT}"
CONFIG = {"backend": {"mode": "remote", "server_url": SERVER_URL}}
ACCOUNTS = ("admin", "quanly", "giaovien", "letan", "ketoan")


class TrialError(Exception):
    """A message for the person who runs the script."""


class Trial:
    def __init__(self, root: Path = ROOT) -> None:
        self.root = root
        self.folder = root / "trial"
        self.private = self.folder / ".local"
        self.environment_file = self.private / "trial.env"
        self.accounts_file = self.private / "accounts.txt"
        self.venv = self.private / "venv"
        self.config_file = root / "runtime" / "Config" / "config.json"

    # ----- Never touch the data of the local application -----

    def check_clone(self) -> None:
        runtime = self.root / "runtime"
        data = [
            *(runtime / "Database").glob("*.db"),
            *(path for path in (runtime / "repository",) if path.exists()),
        ]
        if data or (self.config_file.exists() and not self._config_is_ours()):
            raise TrialError(
                "Bản clone này đã được dùng cho app local (có dữ liệu hoặc config.json riêng).\n"
                "Script dừng lại và chưa thay đổi gì. Hãy clone repo vào một thư mục mới "
                "rồi chạy lại ở đó."
            )

    def _config_is_ours(self) -> bool:
        try:
            backend = json.loads(self.config_file.read_text(encoding="utf-8"))["backend"]
            return {key: backend.get(key) for key in CONFIG["backend"]} == CONFIG["backend"]
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            return False

    # ----- Steps -----

    def create_secrets(self) -> None:
        if self.environment_file.exists():
            return
        self.private.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.environment_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with open(descriptor, "w", encoding="utf-8") as file:
            file.write(
                f"TRIAL_DATABASE_PASSWORD={secrets.token_hex(24)}\n"
                f"TRIAL_JWT_SECRET={secrets.token_hex(32)}\n"
                f"TRIAL_USER_PASSWORD={secrets.token_urlsafe(9)}\n"
                f"TRIAL_PORT={PORT}\n"
            )

    def write_accounts(self, password: str) -> None:
        """Written at every start: a newer version may bring another account."""
        self.accounts_file.write_text(
            "Tài khoản chạy thử (dữ liệu giả), dùng chung một mật khẩu:\n"
            f"  Tên đăng nhập: {', '.join(ACCOUNTS)}\n"
            f"  Mật khẩu:      {password}\n",
            encoding="utf-8",
        )

    def compose(self, *arguments: str) -> None:
        if shutil.which("docker") is None:
            raise TrialError("Chưa cài Docker Desktop.")
        if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
            raise TrialError("Docker chưa chạy. Hãy mở Docker Desktop, chờ nó sẵn sàng rồi chạy lại.")
        done = subprocess.run([
            "docker", "compose", "--env-file", str(self.environment_file),
            "-f", str(self.folder / "compose.yml"), *arguments,
        ])
        if done.returncode != 0:
            raise TrialError(f"Lệnh docker compose {arguments[0]} bị lỗi, xem thông báo ở trên.")

    def server(self) -> None:
        self.check_clone()
        self.create_secrets()
        self.compose("up", "--build", "--detach", "--wait")
        password = next(
            line.partition("=")[2]
            for line in self.environment_file.read_text(encoding="utf-8").splitlines()
            if line.startswith("TRIAL_USER_PASSWORD=")
        )
        self.write_accounts(password)
        os.environ["TRIAL_USER_PASSWORD"] = password
        self.compose(
            "exec", "-T", "-e", "TRIAL_USER_PASSWORD", "server", "python", "trial/fake_data.py"
        )
        print(f"\nServer chạy thử: {SERVER_URL} (chỉ máy này truy cập được)")
        print(self.accounts_file.read_text(encoding="utf-8"))

    def app(self) -> None:
        self.check_clone()
        if not self.environment_file.exists():
            raise TrialError("Chưa có server chạy thử. Chạy lệnh start trước.")
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text(json.dumps(CONFIG, indent=4), encoding="utf-8")
        python = self.venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        installed = self.private / "installed"
        if not installed.exists():
            print("Đang cài thư viện cho app, chỉ lần đầu và mất vài phút...")
            venv.create(self.venv, clear=True, with_pip=True)
            if subprocess.run([
                str(python), "-m", "pip", "install", "--quiet",
                "-r", str(self.root / "requirements.txt"),
            ]).returncode != 0:
                raise TrialError("Không cài được thư viện, xem thông báo ở trên.")
            installed.touch()
        print("Đang mở app...")
        if subprocess.run([str(python), str(self.root / "run.py")], cwd=self.root).returncode != 0:
            raise TrialError("App dừng vì lỗi, xem thông báo ở trên.")

    def stop(self) -> None:
        if self.environment_file.exists():
            self.compose("stop")
        print("Đã dừng server chạy thử. Dữ liệu giả vẫn còn.")

    def remove(self) -> None:
        if self.environment_file.exists():
            self.compose("down", "--volumes", "--rmi", "local")
        if self.config_file.exists() and self._config_is_ours():
            self.config_file.unlink()
        if self.private.exists():
            shutil.rmtree(self.private)
        print("Đã xóa server, dữ liệu giả, mật khẩu và cấu hình của bản chạy thử.")


def main(arguments: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", line_buffering=True)
    trial = Trial()
    commands = {
        "start": (trial.server, trial.app), "server": (trial.server,), "app": (trial.app,),
        "stop": (trial.stop,), "remove": (trial.remove,),
    }
    if len(arguments) != 1 or arguments[0] not in commands:
        print(__doc__)
        return 2
    try:
        for step in commands[arguments[0]]:
            step()
    except TrialError as error:
        print(f"\n{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
