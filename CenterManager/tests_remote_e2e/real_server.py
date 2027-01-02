"""A real server process, and a network link to it that tests can disturb."""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
JWT_SECRET = "test-only-secret-with-at-least-32-characters"
START_SECONDS = 60


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class ServerProcess:
    """``uvicorn`` with one worker, as in production; it can stop and start again."""

    def __init__(
        self, database_url: str, log_file: Path,
        application: str = "centermanager_server.app:create_app",
    ) -> None:
        self._application = application
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self._log_file = log_file
        self.files_dir = log_file.parent / "files"
        self.files_dir.mkdir(exist_ok=True)
        self._environment = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join(map(str, (ROOT / "src", Path(__file__).parent))),
            "CM_SERVER_DATABASE_URL": database_url,
            "CM_SERVER_JWT_SECRET": JWT_SECRET,
            "CM_SERVER_FILES_DIR": str(self.files_dir),
            "CM_SERVER_MIN_CLIENT_VERSION": "0.1.0",
        }
        self._process: subprocess.Popen | None = None

    def start(self) -> None:
        with self._log_file.open("ab") as log:
            self._process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "--factory",
                 self._application, "--host", "127.0.0.1",
                 "--port", str(self.port), "--workers", "1",
                 "--timeout-keep-alive", "75"],  # as deploy/Dockerfile
                cwd=ROOT, env=self._environment, stdout=log, stderr=log,
            )
        deadline = time.monotonic() + START_SECONDS
        while True:
            try:
                if httpx.get(f"{self.url}/api/v1/health", trust_env=False).status_code == 200:
                    return
            except httpx.TransportError:
                pass
            if self._process.poll() is not None or time.monotonic() > deadline:
                raise AssertionError(f"The server did not start:\n{self.log()}")
            time.sleep(0.05)

    def stop(self) -> None:
        if self._process is None:
            return
        self._process.terminate()
        try:
            self._process.wait(20)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
        self._process = None

    def log(self) -> str:
        return self._log_file.read_text(errors="replace")


class NetworkLink:
    """A TCP relay in front of the server.

    ``round_trip`` seconds are added to every request, as a distant server
    would. ``lose_answer_to`` lets a request through and cuts the connection
    when the server answers: the work is done, but the client never hears it.
    ``never_answer`` keeps requests to a path back, and the client waits.
    ``answer_late`` lets requests to a path through only after some seconds.
    ``bytes_per_second`` is the speed of a slow line, in each direction.
    """

    def __init__(self, server_port: int, *, round_trip: float = 0.0) -> None:
        self._server_port = server_port
        self._round_trip = round_trip
        self._lost: bytes | None = None
        self._kept_back: bytes | None = None
        self.bytes_per_second: int | None = None
        self._late: dict[bytes, float] = {}
        self.kept_back = threading.Event()
        self.lost_answers = 0
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._listener = self._run(asyncio.start_server(self._serve, "127.0.0.1", 0))
        self.port = self._listener.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"

    def lose_answer_to(self, method: str) -> None:
        """Lose the answer of the next call of this RPC method."""
        self._lost = f'"{method}"'.encode()

    def lose_answer_to_path(self, path: str) -> None:
        self._lost = path.encode()

    def answer_late(self, path: str, seconds: float) -> None:
        self._late[path.encode()] = seconds

    def never_answer(self, path: str) -> None:
        self._kept_back = path.encode()

    def close(self) -> None:
        self._run(self._shut_down())
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(10)
        self._loop.close()

    def _run(self, work):
        return asyncio.run_coroutine_threadsafe(work, self._loop).result(20)

    async def _shut_down(self) -> None:
        self._listener.close()
        tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _serve(self, client_reader, client_writer) -> None:
        try:
            server_reader, server_writer = await asyncio.open_connection(
                "127.0.0.1", self._server_port
            )
        except OSError:
            client_writer.close()
            return
        cut = asyncio.Event()
        relays = [
            asyncio.ensure_future(self._requests(client_reader, server_writer, cut)),
            asyncio.ensure_future(self._answers(server_reader, client_writer, cut)),
        ]
        try:
            await asyncio.wait(relays, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for relay in relays:
                relay.cancel()
            client_writer.close()
            server_writer.close()

    async def _read(self, reader) -> bytes:
        data = await reader.read(65536)
        if self.bytes_per_second is not None:
            await asyncio.sleep(len(data) / self.bytes_per_second)
        return data

    async def _requests(self, reader, writer, cut) -> None:
        arrived: asyncio.Queue = asyncio.Queue()

        async def receive() -> None:
            while data := await self._read(reader):
                arrived.put_nowait((self._loop.time() + self._round_trip, data))
            arrived.put_nowait((0.0, b""))

        receiver = asyncio.ensure_future(receive())
        held = False
        try:
            while True:
                due, data = await arrived.get()
                if not data:
                    return
                due += sum(seconds for path, seconds in self._late.items() if path in data)
                await asyncio.sleep(max(0.0, due - self._loop.time()))
                if self._kept_back is not None and self._kept_back in data:
                    self.kept_back.set()
                    held = True
                if held:  # Also the body, which may come by itself.
                    continue
                if self._lost is not None and self._lost in data:
                    self._lost = None
                    cut.set()
                writer.write(data)
                await writer.drain()
        finally:
            receiver.cancel()

    async def _answers(self, reader, writer, cut) -> None:
        while data := await self._read(reader):
            if cut.is_set():
                self.lost_answers += 1
                return
            writer.write(data)
            await writer.drain()
