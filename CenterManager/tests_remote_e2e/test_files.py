"""TECH-110a: files over a real connection, which can be slow or break off."""

from __future__ import annotations

import socket
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from centermanager.wire import decode_exception
from test_rpc_reads import MISSING_ID, PASSWORD

FIVE_MB = 5 * 1024 * 1024
CONTENT = b"%PDF-1.4\n".ljust(FIVE_MB, b"x")


class _Client:
    def __init__(self, server) -> None:
        self.server = server
        self.http = httpx.Client(base_url=f"{server.url}/api/v1", trust_env=False, timeout=30)
        self.headers: dict[str, dict[str, str]] = {}

    def as_(self, username: str) -> dict[str, str]:
        if username not in self.headers:
            answer = self.http.post("/auth/login", json={
                "username": username, "password": PASSWORD, "client_version": "1.2.0",
            })
            assert answer.status_code == 200, answer.text
            self.headers[username] = {"Authorization": f"Bearer {answer.json()['access_token']}"}
        return self.headers[username]

    def upload(self, username: str, kind: str, owner: int, content: bytes) -> httpx.Response:
        return self.http.post(
            f"/files/{kind}/{owner}", headers=self.as_(username),
            files={"file": ("scan.pdf", content)}, data={"upload_id": str(uuid.uuid4())},
        )

    def begin(self, owner: int, length: int) -> socket.socket:
        """An upload whose body the test sends by hand."""
        connection = socket.create_connection(("127.0.0.1", self.server.port), timeout=30)
        connection.sendall((
            f"POST /api/v1/files/student_document/{owner} HTTP/1.1\r\nHost: test\r\n"
            f"Authorization: {self.as_('admin')['Authorization']}\r\n"
            f"Content-Type: multipart/form-data; boundary=b\r\nContent-Length: {length}\r\n\r\n"
        ).encode())
        return connection


BODY = (
    b'--b\r\nContent-Disposition: form-data; name="upload_id"\r\n\r\n'
    b'00000000-0000-4000-8000-000000000001\r\n--b\r\nContent-Disposition: form-data; '
    b'name="file"; filename="scan.pdf"\r\n\r\n' + CONTENT + b"\r\n--b--\r\n"
)


@pytest.fixture
def client(server):
    client = _Client(server)
    yield client
    client.http.close()


def _files(server) -> list[bytes]:
    return [path.read_bytes() for path in server.files_dir.rglob("*") if path.is_file()]


def test_a_slow_upload_of_five_megabytes_holds_nobody_up(server, client, database) -> None:
    student = database.ids.student
    client.as_("admin")
    longest = 0.0
    with client.begin(student, len(BODY)) as connection:
        for part in range(20):
            start = part * len(BODY) // 20
            connection.sendall(BODY[start:(part + 1) * len(BODY) // 20])
            started = time.monotonic()
            answer = client.http.get(f"/files/student_photo/{student}", headers=client.as_("admin"))
            longest = max(longest, time.monotonic() - started)
            assert answer.status_code == 404  # the seeded photo has no file
            time.sleep(0.05)
        assert connection.recv(65536).startswith(b"HTTP/1.1 200 ")
    assert longest < 5.0
    assert _files(server) == [CONTENT]


def test_many_large_uploads_at_once_arrive_whole(server, client, database) -> None:
    client.as_("manager")
    contents = [CONTENT[:-1] + bytes([number]) for number in range(6)]
    with ThreadPoolExecutor(6) as pool:
        answers = list(pool.map(
            lambda content: client.upload("manager", "student_document", database.ids.student, content),
            contents,
        ))
    assert [answer.status_code for answer in answers] == [200] * 6
    assert sorted(_files(server)) == contents


@pytest.mark.parametrize(("username", "kind", "owner", "size", "status"), [
    ("teacher", "teacher_document", "teacher", FIVE_MB, 403),
    ("teacher", "income_voucher", "income", FIVE_MB, 404),
    ("manager", "student_document", None, FIVE_MB, 404),
    ("manager", "student_document", "student", 4 * FIVE_MB, 413),
])
def test_a_refusal_reaches_a_client_that_is_still_sending(
    server, client, database, username, kind, owner, size, status
) -> None:
    """The server answers before it has read the body; the reason must not be lost."""
    number = MISSING_ID if owner is None else getattr(database.ids, owner)
    for _ in range(5):
        answer = client.upload(username, kind, number, b"%PDF-".ljust(size, b"x"))
        assert answer.status_code == status, answer.text
        assert str(decode_exception(answer.json()["error"]))
    assert _files(server) == []


def test_an_upload_that_breaks_off_leaves_nothing(server, client, database) -> None:
    with client.begin(database.ids.student, len(BODY)) as connection:
        connection.sendall(BODY[: len(BODY) // 2])
        time.sleep(0.3)
    deadline = time.monotonic() + 20
    while "outcome=interrupted" not in server.log() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _files(server) == []
    # The same upload again: the user pressed the button a second time.
    with client.begin(database.ids.student, len(BODY)) as connection:
        connection.sendall(BODY)
        assert connection.recv(65536).startswith(b"HTTP/1.1 200 ")
    assert _files(server) == [CONTENT]
    assert "scan.pdf" not in server.log()
