"""TECH-110c: a large voucher ZIP over a real connection, and one that breaks off."""

from __future__ import annotations

import asyncio
import hashlib
import random
import threading
import time
import zipfile
from datetime import datetime

import pytest

from centermanager.client import (
    AuthClient,
    HTTPTransport,
    MemoryTokenStore,
    RemoteBackend,
    RemoteIncomeService,
    ServerUnavailable,
)
from centermanager.models.finance_attachment import FinanceAttachment
from test_rpc_reads import PASSWORD

COUNT, SIZE = 200, 100_000


@pytest.fixture
def vouchers(server, database) -> dict[int, str]:
    """200 vouchers of one income: id -> SHA-256."""
    rows = []
    for number in range(COUNT):
        content = random.Random(number).randbytes(SIZE)
        stored = f"Finance/{number}.pdf"
        path = server.files_dir / "Attachment" / stored
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        rows.append(FinanceAttachment(
            entity_type="INCOME", entity_id=database.ids.income, stored_path=stored,
            original_filename=f"{number}.pdf", mime_type="application/pdf", size_bytes=SIZE,
            uploaded_at=datetime(2026, 12, 1), sha256=hashlib.sha256(content).hexdigest(),
        ))
    with database.factory.begin() as db:
        db.query(FinanceAttachment).delete()  # the seeded ones have no files
        db.add_all(rows)
        db.flush()
        return {row.id: row.sha256 for row in rows}


def _sign_in(url: str) -> RemoteBackend:
    backend = RemoteBackend(
        AuthClient(HTTPTransport(url, "1.2.0"), MemoryTokenStore()), "1.2.0")
    backend.login("admin", PASSWORD)
    return backend


def _hashes(path) -> dict[int, str]:
    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
        return {
            int(name.rsplit("/", 1)[1].split("_")[0]): hashlib.sha256(archive.read(name)).hexdigest()
            for name in archive.namelist() if name != "transactions.csv"
        }


def test_the_server_answers_others_while_it_sends_200_vouchers(
    server, link, database, vouchers, tmp_path
) -> None:
    network = link()
    exporting, other = _sign_in(network.url), _sign_in(server.url)
    target, errors = tmp_path / "vouchers.zip", []

    def export() -> None:
        try:
            RemoteIncomeService(exporting).export_incomes_zip(target)
        except Exception as exc:
            errors.append(exc)

    network.bytes_per_second = COUNT * SIZE // 4  # four seconds for the ZIP
    thread = threading.Thread(target=export)
    thread.start()
    longest, answered = 0.0, 0
    while thread.is_alive():
        started = time.monotonic()
        assert other.service("StudentService").get_student(database.ids.student)
        longest, answered = max(longest, time.monotonic() - started), answered + 1
        time.sleep(0.02)
    assert errors == [] and _hashes(target) == vouchers
    assert answered > 20 and longest < 2.0
    left = [path for path in server.files_dir.rglob("*") if path.is_file()]
    assert len(left) == COUNT  # the ZIP itself is gone


def test_a_connection_that_breaks_during_the_zip_is_no_success(
    link, vouchers, tmp_path
) -> None:
    network = link()
    backend = _sign_in(network.url)
    network.bytes_per_second = COUNT * SIZE // 10
    cut = threading.Timer(2, network._run, [_cut_all(network)])
    cut.start()
    with pytest.raises(ServerUnavailable):
        RemoteIncomeService(backend).export_incomes_zip(tmp_path / "part.zip")
    cut.join()
    # The next one works, although the server was still sending.
    network.bytes_per_second = None
    RemoteIncomeService(backend).export_incomes_zip(tmp_path / "whole.zip")
    assert _hashes(tmp_path / "whole.zip") == vouchers


async def _cut_all(network) -> None:
    """End every open connection; the relay goes on for new ones."""
    for task in asyncio.all_tasks():
        if task is not asyncio.current_task() and "_serve" in repr(task.get_coro()):
            task.cancel()
