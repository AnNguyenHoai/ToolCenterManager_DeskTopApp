"""BUG-017: two windows on one computer and account keep their own user."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from sqlalchemy import select

from centermanager.models.timeline_event import TimelineEvent
from centermanager.models.user import User
from real_server import ServerProcess
from test_rpc_reads import PASSWORD

HERE = Path(__file__).resolve().parent
USERS = ("manager", "teacher")
RENEWALS = 3
OLD_ENTRY, LOCAL_ENTRY = "CenterManager/default", "CenterManager/something local"


class _Window:
    def __init__(self, server_url: str, username: str, student_id: int, folder: Path) -> None:
        self._log = folder / f"{username}.log"
        with self._log.open("w") as stderr:
            self.process = subprocess.Popen(
                [sys.executable, str(HERE / "same_account.py"), server_url, username, PASSWORD,
                 str(student_id)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, text=True,
                env={**os.environ, "PYTHONPATH": str(HERE.parent / "src"),
                     "QT_QPA_PLATFORM": "offscreen",
                     "PYTHON_KEYRING_BACKEND": "credential_file.CredentialFile",
                     "TEST_CREDENTIAL_FILE": str(folder / "credentials.json")},
            )
        assert self._line() == "READY"

    def _line(self) -> str:
        line = self.process.stdout.readline().strip()
        assert line, self._log.read_text(errors="replace")[-4000:]
        return line

    def _tell(self, request: str) -> None:
        self.process.stdin.write(f"{request}\n")
        self.process.stdin.flush()

    def work(self) -> dict:
        self._tell("work")
        answer = json.loads(self._line())
        assert self._line() == "READY"
        return answer

    def close(self) -> None:
        self._tell("close")
        assert self.process.wait(30) == 0, self._log.read_text(errors="replace")[-4000:]


@pytest.fixture
def server(database, tmp_path):
    process = ServerProcess(
        database.url, tmp_path / "server.log", application="short_sessions:create_app"
    )
    process.start()
    yield process
    process.stop()


def test_each_window_keeps_its_own_user(server, database, tmp_path) -> None:
    credentials = tmp_path / "credentials.json"
    credentials.write_text(json.dumps({OLD_ENTRY: "of an older version", LOCAL_ENTRY: "kept"}))
    with database.factory() as db:
        permissions = {
            user.username: sorted(item.name for item in user.role.permissions)
            for user in db.scalars(select(User).where(User.username.in_(USERS))).unique()
        }
    assert permissions["manager"] != permissions["teacher"]

    windows: dict[str, _Window] = {}
    try:
        for username in USERS:
            windows[username] = _Window(
                server.url, username, database.ids.student, tmp_path
            )

        def assert_own_session(username: str) -> int:
            answer = windows[username].work()
            assert (answer["user"], answer["permissions"]) == (username, permissions[username])
            return answer["renewals"]

        renewals = dict.fromkeys(USERS, 0)
        rounds = 0
        while min(renewals.values()) < RENEWALS:
            time.sleep(2.1)  # longer than an access token lives
            for username in USERS:
                renewals[username] = assert_own_session(username)
            rounds += 1
            assert rounds < 4 * RENEWALS, renewals

        # Closing a window signs out its own session only.
        windows["manager"].close()
        time.sleep(2.1)
        assert assert_own_session("teacher") > renewals["teacher"]
        windows["teacher"].close()
    finally:
        for window in windows.values():
            if window.process.poll() is None:
                window.process.kill()
            window.process.communicate()

    assert json.loads(credentials.read_text()) == {LOCAL_ENTRY: "kept"}
    with database.factory() as db:
        written = db.scalars(select(TimelineEvent.created_by).where(
            TimelineEvent.student_id == database.ids.student,
            TimelineEvent.created_by.in_(USERS),
        )).all()
    assert (written.count("manager"), written.count("teacher")) == (rounds, rounds + 1)
