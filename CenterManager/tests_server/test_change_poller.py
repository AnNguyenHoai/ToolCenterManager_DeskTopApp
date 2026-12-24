"""TECH-109c: the thread of the desktop that asks for changes; no Qt involved."""

from __future__ import annotations

import logging
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import httpx
import pytest

from centermanager.client import ChangePoller, SessionExpired
from centermanager.core.data_areas import DataArea
from centermanager.events.server_events import ServerDataChanged
from test_client_transport import future_expiry, make_auth

SRC = Path(__file__).resolve().parents[1] / "src"
INTERVAL = 0.01


class Server:
    """Answers with the queued answers, then that nothing has changed."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.asked: list[tuple[float, str | None]] = []
        self.idle = threading.Event()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append((time.monotonic(), request.url.params.get("since")))
        if not self.answers:
            self.idle.set()
            return httpx.Response(200, json={
                "mark": request.url.params.get("since"), "all": False, "areas": [],
            })
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    @property
    def marks(self) -> list[str | None]:
        return [mark for _moment, mark in self.asked]


def _changed(mark: str, *areas: str, everything: bool = False) -> dict:
    return {"mark": mark, "all": everything, "areas": list(areas)}


def _poll(server: Server, auth=None, **kwargs) -> list[frozenset]:
    """Run until all answers are used; what was published."""
    published: list[ServerDataChanged] = []
    poller = ChangePoller(
        auth or make_auth(server), published.append,
        **{"since": "r.0", "interval": INTERVAL, "longest_wait": INTERVAL * 4, **kwargs},
    )
    poller.start()
    try:
        assert server.idle.wait(10)
    finally:
        poller.stop()
    return [event.areas for event in published]


def test_changes_are_published_and_the_next_question_starts_after_them() -> None:
    server = Server(_changed("r.0"), _changed("r.3", "students", "finance"), _changed("r.4", "classes"))
    assert _poll(server) == [{DataArea.STUDENTS, DataArea.FINANCE}, {DataArea.CLASSES}]
    assert server.marks[:4] == ["r.0", "r.0", "r.3", "r.4"]


def test_everything_and_an_unknown_area_mean_every_area() -> None:
    server = Server(_changed("n.0", everything=True), _changed("n.1", "students", "invented_later"))
    assert _poll(server, since=None) == [set(DataArea)] * 2
    assert server.marks[:3] == [None, "n.0", "n.1"]


def test_an_outage_is_silent_slows_down_and_misses_nothing(caplog) -> None:
    notified: list[bool] = []
    failures = [
        httpx.ConnectError("refused"), httpx.ReadTimeout("silent"), httpx.Response(502),
        httpx.Response(500), httpx.Response(404), httpx.Response(200, text="<html>"),
        httpx.Response(200, json=["x"]), httpx.Response(200, json=_changed(None)),
    ]
    server = Server(*failures, _changed("r.9", "sessions"))
    auth = make_auth(server, lambda: notified.append(True))
    with caplog.at_level(logging.DEBUG, logger="centermanager"):
        assert _poll(server, auth, interval=0.05, longest_wait=0.2) == [{DataArea.SESSIONS}]
    assert server.marks[:10] == ["r.0"] * 9 + ["r.9"]
    moments = [moment for moment, _mark in server.asked]
    waits = [after - before for before, after in zip(moments, moments[1:])]
    assert waits[0] >= 0.1 and all(wait >= 0.2 for wait in waits[1:8])
    assert waits[8] < 0.2  # the usual pace after the first answer
    # The session is untouched, and one outage is one line without any address.
    assert auth.access_token == "access-old" and auth.token_store.load() is not None
    assert notified == [] and not auth.session_expired.is_set()
    assert [record.getMessage() for record in caplog.records] == [
        "Asking for changes failed: ServerUnavailable"
    ]


def test_an_outage_while_renewing_the_token_does_not_sign_out() -> None:
    questions = Server(httpx.Response(401), httpx.Response(401), _changed("r.1", "teachers"))
    renewals = [httpx.ConnectError("refused"), httpx.Response(200, json={
        "access_token": "access-new", "refresh_token": "refresh-new",
        "refresh_expires_at": future_expiry(),
    })]

    def handler(request):
        if not request.url.path.endswith("/auth/refresh"):
            return questions(request)
        answer = renewals.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    auth = make_auth(handler)
    assert _poll(questions, auth) == [{DataArea.TEACHERS}]
    assert auth.access_token == "access-new"


def test_an_ended_session_is_not_asked_for_and_the_next_one_goes_on() -> None:
    server = Server()
    requests: list[str] = []

    def handler(request):
        requests.append(request.url.path)
        if request.url.path.endswith("/auth/refresh"):
            return httpx.Response(401)
        if request.url.path.endswith("/auth/login"):
            return httpx.Response(200, json={
                "access_token": "access-2", "refresh_token": "refresh-2",
                "refresh_expires_at": future_expiry(),
            })
        if request.headers["Authorization"] != "Bearer access-2":
            return httpx.Response(401)
        return server(request)

    auth = make_auth(handler)
    published: list = []
    poller = ChangePoller(auth, published.append, since="r.0", interval=INTERVAL)
    poller.start()
    try:
        assert auth.session_expired.wait(10)
        time.sleep(INTERVAL * 10)
        assert requests == ["/api/v1/changes", "/api/v1/auth/refresh"]
        server.answers.append(_changed("r.7", "employees"))
        auth.login("u", "p", "1.2.3")
        assert server.idle.wait(10)
    finally:
        poller.stop()
    # From the old mark, so what happened before the new sign-in is told as well.
    assert server.marks[0] == "r.0" and [item.areas for item in published] == [{"employees"}]


@pytest.mark.parametrize("ending", ["sign_in", "sign_out"])
@pytest.mark.parametrize("answer", ["renewed", "refused"])
def test_a_late_renewal_does_not_touch_another_session(ending: str, answer: str) -> None:
    """The user signs out or in while the thread is renewing the token."""
    renewing, go_on = threading.Event(), threading.Event()

    def tokens(name: str) -> httpx.Response:
        return httpx.Response(200, json={
            "access_token": f"access-{name}", "refresh_token": f"refresh-{name}",
            "refresh_expires_at": future_expiry(),
        })

    def handler(request):
        if request.url.path.endswith("/auth/login"):
            return tokens("other")
        if request.url.path.endswith("/auth/refresh"):
            renewing.set()
            assert go_on.wait(10)
            return tokens("late") if answer == "renewed" else httpx.Response(401)
        return httpx.Response(200 if request.url.path.endswith("/logout") else 401, json={})

    notified: list[bool] = []
    auth = make_auth(handler, lambda: notified.append(True))
    errors: list[Exception] = []

    def ask() -> None:
        try:
            auth.request("GET", "/api/v1/changes", writes=False)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=ask)
    thread.start()
    assert renewing.wait(10)
    auth.login("u", "p", "1.2.3") if ending == "sign_in" else auth.logout()
    go_on.set()
    thread.join(10)

    assert [type(error) for error in errors] == [SessionExpired] and notified == []
    stored = auth.token_store.load()
    if ending == "sign_in":
        assert auth.access_token == "access-other" and stored[0] == "refresh-other"
        assert not auth.session_expired.is_set()
    else:
        assert auth.access_token is None and stored is None


def test_nothing_is_published_after_stop() -> None:
    asked, answer = threading.Event(), threading.Event()

    def handler(_request):
        asked.set()
        assert answer.wait(10)
        return httpx.Response(200, json=_changed("r.1", "students"))

    published: list = []
    poller = ChangePoller(make_auth(handler), published.append, interval=INTERVAL)
    poller.start()
    assert asked.wait(10)
    started = time.monotonic()
    poller.stop()
    assert time.monotonic() - started < 1
    answer.set()
    poller._thread.join(10)
    assert not poller._thread.is_alive() and published == []


def test_the_process_ends_while_a_question_has_no_answer() -> None:
    """The server accepts the connection and says nothing; the read timeout is 15 s."""
    script = textwrap.dedent("""
        import socket, threading, time
        from centermanager.client import AuthClient, ChangePoller, HTTPTransport
        listener = socket.create_server(("127.0.0.1", 0))
        auth = AuthClient(HTTPTransport(f"http://127.0.0.1:{listener.getsockname()[1]}", "1"),
                          token_store=object())
        auth._access_token = "token"
        poller = ChangePoller(auth, print, interval=0.01)
        poller.start()
        connection, _address = listener.accept()
        assert b"/api/v1/changes" in connection.recv(65536)
        poller.stop()
        print(time.time(), flush=True)
    """)
    done = subprocess.run(
        [sys.executable, "-c", script], env={"PYTHONPATH": str(SRC), "NO_PROXY": "*"},
        capture_output=True, text=True, timeout=30,
    )
    ended = time.time()
    assert done.returncode == 0 and done.stderr == "", done.stderr
    assert ended - float(done.stdout) < 3
