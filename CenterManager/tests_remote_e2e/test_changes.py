"""TECH-109c: the application hears that somebody else has changed something."""

from __future__ import annotations

import os
import statistics
import threading
import time

import pytest
from PySide6.QtTest import QTest

from centermanager.client import AuthClient, ChangePoller, HTTPTransport, RemoteBackend
from centermanager.core.based_on import based_on
from centermanager.core.data_areas import DataArea
from centermanager.events.server_events import ServerDataChanged
from desktop_app import CHANGES, DesktopApp
from test_rpc_reads import PASSWORD

# The desktop asks every 5 seconds; the rest is for a slow test computer.
SOON = 10
CLIENTS = 10
WRITES = 60


def _wait(condition, seconds: float = SOON) -> bool:
    """Let the application run until the condition holds."""
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(20)
    return condition()


class Listener:
    """What the window's event bus delivers, and on which thread."""

    def __init__(self, app: DesktopApp) -> None:
        self.heard: list[frozenset] = []
        self.threads: set[int] = set()
        app.window._event_bus.subscribe(ServerDataChanged, self._hear)

    def _hear(self, event: ServerDataChanged) -> None:
        self.heard.append(event.areas)
        self.threads.add(threading.get_ident())

    def wait(self, count: int, seconds: float = SOON) -> None:
        assert _wait(lambda: len(self.heard) >= count, seconds), self.heard


def _somebody_else(server_url: str, username: str) -> RemoteBackend:
    backend = RemoteBackend(
        AuthClient(HTTPTransport(server_url, "1.2.0")), "1.2.0"
    )
    backend.auth.login(username, PASSWORD, "1.2.0")
    return backend


def _note(backend: RemoteBackend, student_id: int, text: str) -> None:
    """Without the proxies: the current user of this process is the one of the window."""
    response = backend.auth.request("POST", "/api/v1/rpc", json={
        "service": "StudentNoteService", "method": "create_note", "args": [],
        "kwargs": {"student_id": student_id, "note_type": "General", "content": text},
    })
    assert response.status_code == 200, response.text


def test_the_window_hears_of_the_changes_of_others_only(app, server, database) -> None:
    def work(app) -> None:
        listener = Listener(app)
        # The own change is no news.
        students = app.window._student_service
        with app.calls_of_the_test():
            student = students.get_student(database.ids.student)
            with based_on(student):
                students.update_student(student.id, notes="Mine")
        asked = app.transport.asked_for_changes
        assert _wait(lambda: app.transport.asked_for_changes >= asked + 2, 2 * SOON)
        app.settle()
        assert listener.heard == []

        other = _somebody_else(server.url, "manager")
        _note(other, student.id, "Theirs")
        listener.wait(1)
        assert listener.heard == [{DataArea.STUDENTS}]
        assert listener.threads == {threading.get_ident()}, "delivered to the GUI thread"

    app.run("teacher", PASSWORD, work)
    assert app.boxes == []


def test_a_restart_of_the_server_is_told_as_a_change_of_everything(app, server, database) -> None:
    def work(app) -> None:
        listener = Listener(app)
        app.open_students()
        server.stop()
        asked = app.transport.asked_for_changes
        assert _wait(lambda: app.transport.asked_for_changes > asked)
        app.settle()
        assert not app.banner.isVisible() and app.window._current_user is not None
        server.start()
        # Written before the application asks again, and unknown to its old mark.
        _note(_somebody_else(server.url, "manager"), database.ids.student, "Meanwhile")
        listener.wait(1, 40)
        assert listener.heard == [frozenset(DataArea)]
        assert not app.banner.isVisible()

    app.run("teacher", PASSWORD, work)
    assert app.boxes == []


def test_closing_does_not_wait_for_a_question_without_an_answer(server, link) -> None:
    network = link()
    app = DesktopApp(network.url)
    closed = []

    def work(app) -> None:
        network.never_answer(CHANGES)
        assert _wait(network.kept_back.is_set)
        closed.append(time.monotonic())

    app.run("teacher", PASSWORD, work)
    assert time.monotonic() - closed[0] < 3
    assert app.refresh_token is None and app.boxes == []


@pytest.mark.timeout(180)
def test_ten_clients_asking_do_not_slow_the_writes_down(server, database, capsys) -> None:
    """They ask every half second, ten times as often as the desktop does."""
    writer = _somebody_else(server.url, "manager")
    # One session with ten connections: the server allows only few sign-ins a minute.
    session = _somebody_else(server.url, "teacher").auth
    others = [
        AuthClient(HTTPTransport(server.url, "1.2.0"), session.token_store) for _ in range(CLIENTS)
    ]
    for auth in others:
        auth._access_token = session.access_token

    def write() -> list[float]:
        durations = []
        for number in range(WRITES):
            started = time.perf_counter()
            _note(writer, database.ids.student, f"Note {number}")
            durations.append((time.perf_counter() - started) * 1000)
        return durations

    write()  # connections and caches
    alone = write()
    heard = [threading.Event() for _ in others]
    pollers = [
        ChangePoller(auth, lambda _event, told=told: told.set(), interval=0.5)
        for auth, told in zip(others, heard)
    ]
    for poller in pollers:
        poller.start()
    try:
        assert all(told.wait(10) for told in heard)
        together = write()
    finally:
        for poller in pollers:
            poller.stop()

    rows = [
        (name, statistics.median(times), statistics.quantiles(times, n=20)[-1])
        for name, times in (("Không có client hỏi", alone), (f"{CLIENTS} client hỏi", together))
    ]
    table = "\n".join([
        "### Thời gian một lệnh ghi khi các client hỏi thay đổi (mỗi client 0,5 giây một lần)", "",
        "| | Trung vị (ms) | 95% (ms) |", "|---|---:|---:|",
        *(f"| {name} | {median:.1f} | {high:.1f} |" for name, median, high in rows), "",
    ])
    with capsys.disabled():
        print("\n" + table)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write(table + "\n")
    # Generous, because the test computer is shared; the table has the real figures.
    assert statistics.median(together) < statistics.median(alone) * 2 + 20
