"""Issue #142: reads of a page fetched together before the page asks for them."""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest

from centermanager.client import Read, ReadAhead, ServerUnavailable, SessionExpired
from centermanager.client.proxy import RemoteServiceProxy, RpcManifest, read_answer
from centermanager.client.read_ahead import Answers, PlannedCall, Replay, plan, using
from centermanager.client.transport import HTTPTransport, RemoteHTTPError
from centermanager.wire import encode

METHODS = {
    "Books.find": "read", "Books.count": "read", "Books.mine": "write", "Books.sell": "write",
}


class _Auth:
    """Answers like the server: a book for its number, an error for number 13."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, list[str]]] = []
        self.lost = False
        self.expired = False

    def request(self, _method, path, *, json, writes=True, changes_data=None):
        if self.expired:
            raise SessionExpired("Please sign in again.")
        calls = json["calls"] if path.endswith("/batch") else [json]
        self.sent.append((path, [call["method"] for call in calls]))
        if self.lost:
            raise ServerUnavailable()
        if path.endswith("/batch"):
            return httpx.Response(200, json={"answers": [self._answer(call) for call in calls]})
        answer = self._answer(json)
        return httpx.Response(answer.pop("status"), json=answer)

    @staticmethod
    def _answer(call) -> dict:
        if call["args"] == encode((13,)):
            return {"status": 403, "error": {"type": "RPC_NOT_ALLOWED"}}
        return {"status": 200, "result": encode([call["method"], len(call["args"])]), "events": []}


@pytest.fixture
def shop():
    auth = _Auth()
    manifest = RpcManifest(frozenset(METHODS), METHODS)
    books = RemoteServiceProxy("Books", auth, manifest=lambda: manifest)
    return auth, books


def _fetch(auth, calls, *, limit=3):
    return ReadAhead(auth, lambda: limit, read_answer).fetch(calls)


def _plan(books, method, *args):
    return plan(Read(books, method, *args))


def test_reads_go_together_up_to_the_limit_and_keep_their_order(shop) -> None:
    auth, books = shop
    calls = [_plan(books, "find", number) for number in (1, 13, 2, 3)]
    assert auth.sent == [], "planning sends nothing"
    answers = _fetch(auth, calls)
    assert [path.rsplit("/", 1)[1] for path, _ in auth.sent] == ["batch", "rpc"]
    assert [answer.call for answer in answers] == calls
    assert [type(answer.error) for answer in answers] == [
        type(None), RemoteHTTPError, type(None), type(None)
    ]


def test_an_older_server_is_asked_one_by_one(shop) -> None:
    auth, books = shop
    answers = _fetch(auth, [_plan(books, "find", n) for n in (1, 13, 2)], limit=0)
    assert [len(names) for _, names in auth.sent] == [1, 1, 1]
    assert [answer.error is None for answer in answers] == [True, False, True]


def test_the_page_gets_every_answer_once(shop) -> None:
    auth, books = shop
    prepared = Answers()
    prepared.add(_fetch(auth, [_plan(books, "find", 1), _plan(books, "find", 13)]))
    auth.sent.clear()
    with using(prepared):
        assert books.find(1)[0] == "find"
        with pytest.raises(RemoteHTTPError):
            books.find(13)
        assert auth.sent == []
        books.find(1)  # asked again: perhaps because something has changed
        books.find(2)  # never declared
    assert [names for _, names in auth.sent] == [["find"], ["find"]]
    books.find(1)
    assert len(auth.sent) == 3, "nothing is left for later"
    assert prepared.failed and prepared.broken is None


def test_a_write_is_never_read_ahead_unless_repeating_it_does_no_harm(shop) -> None:
    auth, books = shop
    with pytest.raises(ValueError, match="Books.sell writes"):
        _plan(books, "sell")
    mine = plan(Read.repeatable_write(books, "mine"))
    _fetch(auth, [mine, _plan(books, "count"), _plan(books, "find", 1)])
    assert [names for _, names in auth.sent] == [["mine"], ["count", "find"]]


def test_what_this_user_may_not_call_is_left_to_the_page(shop) -> None:
    _auth, books = shop
    assert plan(Read(books, "secret")) is None


@pytest.mark.parametrize(("problem", "error"), (
    ("lost", ServerUnavailable), ("expired", SessionExpired),
))
def test_after_a_lost_connection_the_page_does_not_ask_again(shop, problem, error) -> None:
    auth, books = shop
    calls = [_plan(books, "find", number) for number in range(5)]
    setattr(auth, problem, True)
    prepared = Answers()
    prepared.add(_fetch(auth, calls))
    asked = len(auth.sent)
    assert asked == (1 if problem == "lost" else 0), "the second group is not tried"
    with using(prepared):
        for number in (0, 4, 99):
            with pytest.raises(error):
                books.find(number)
    assert len(auth.sent) == asked


def test_connections_outlive_the_pause_between_two_clicks() -> None:
    transport = HTTPTransport("http://localhost", "1.2.0")
    assert transport._client._transport._pool._keepalive_expiry == 60.0


@pytest.mark.parametrize("folder", ("deploy", "trial"))
def test_the_server_keeps_a_connection_longer_than_the_client(folder) -> None:
    """Closed by the server first, a connection can fail the very request it is used for."""
    dockerfile = (Path(__file__).resolve().parents[1] / folder / "Dockerfile").read_text()
    seconds = re.search(r'--timeout-keep-alive[", ]+(\d+)', dockerfile)
    assert seconds and int(seconds[1]) >= 60 + 10


def _replayed(auth, code) -> tuple[object, int]:
    """Run ``code`` as an action does: once more for each call that has no answer yet."""
    answers = []
    for runs in range(1, 10):
        try:
            with using(Replay(answers)):
                return code(), runs
        except PlannedCall as planned:
            answers += _fetch(auth, [planned.call])
    raise AssertionError("it never ends")


def test_an_action_sends_each_call_once_however_often_its_code_runs(shop) -> None:
    auth, books = shop
    number = iter(range(100, 200))  # another argument in each run, like a key of its own

    def code():
        try:
            books.find(13)
        except RemoteHTTPError:
            books.count(next(number))
        return books.sell(1)[0]

    assert _replayed(auth, code) == ("sell", 4)
    assert [names for _, names in auth.sent] == [["find"], ["count"], ["sell"]]


def test_an_action_that_goes_another_way_the_second_time_is_an_error(shop) -> None:
    auth, books = shop
    methods = iter(("find", "count"))
    with pytest.raises(RuntimeError, match="count was called where find was before"):
        _replayed(auth, lambda: getattr(books, next(methods))(1))
    assert len(auth.sent) == 1


def test_what_follows_a_write_is_not_repeated(shop) -> None:
    """Its events must not be told twice, so the rest is sent as it comes."""
    auth, books = shop
    runs = []

    def code():
        books.sell(1)
        runs.append("sold")
        return books.find(1)[0]

    assert _replayed(auth, code) == ("find", 2)
    assert runs == ["sold"] and len(auth.sent) == 2
