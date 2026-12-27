"""Stands for cloudflared in test_tunnel.py; "Cloudflare" is a thread of the tests.

Like the real one it only dials out, reads its token from a file as user 65532, answers
`ready` while it is connected, and ends when it cannot connect for some time.
"""

from __future__ import annotations

import base64
import json
import socket
import struct
import sys
import threading
import time

METRICS = ("127.0.0.1", 2000)
CONNECTIONS, TRIES = 6, 5


def _host_of_the_tests() -> str:
    with open("/proc/net/route") as routes:
        for line in routes:
            fields = line.split()
            if fields[1] == "00000000":
                return socket.inet_ntoa(struct.pack("<L", int(fields[2], 16)))
    raise OSError("no way out")


def _copy(source: socket.socket, target: socket.socket) -> None:
    try:
        while block := source.recv(65536):
            target.sendall(block)
        target.shutdown(socket.SHUT_WR)
    except OSError:
        pass


class Connector:
    def __init__(self, token: str) -> None:
        content = json.loads(base64.b64decode(token))
        self.port, self.secret = int(content["t"]), content["s"]
        self.connected, self.failed = 0, 0

    def dial(self) -> socket.socket:
        edge = socket.create_connection((_host_of_the_tests(), self.port), timeout=3)
        edge.sendall(self.secret.encode() + b"\n")
        if edge.recv(3) != b"ok\n":
            print("ERR Register tunnel error: Unauthorized: Invalid tunnel secret", flush=True)
            raise OSError
        edge.settimeout(None)
        return edge

    def serve(self) -> None:
        """One request for each connection, then the next connection."""
        while True:
            try:
                edge = self.dial()
            except OSError:
                self.failed += 1
                time.sleep(1)
                continue
            self.failed = 0
            self.connected += 1
            try:
                first = edge.recv(65536)
            except OSError:
                first = b""
            self.connected -= 1
            if first:
                threading.Thread(target=self.forward, args=(edge, first), daemon=True).start()
            else:
                time.sleep(0.2)

    @staticmethod
    def forward(edge: socket.socket, first: bytes) -> None:
        with edge:
            try:
                origin = socket.create_connection(("gateway", 8080), timeout=5)
            except OSError:
                edge.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                return
            origin.settimeout(None)
            with origin:
                origin.sendall(first)
                threading.Thread(target=_copy, args=(edge, origin), daemon=True).start()
                _copy(origin, edge)

    def report(self) -> None:
        with socket.create_server(METRICS) as server:
            while True:
                with server.accept()[0] as asked:
                    asked.sendall(b"1" if self.connected else b"0")

    def run(self) -> None:
        for work in [self.report] + [self.serve] * CONNECTIONS:
            threading.Thread(target=work, daemon=True).start()
        while self.failed < TRIES * CONNECTIONS:
            time.sleep(0.2)
        sys.exit("ERR no more connections active and exiting")


arguments = sys.argv[1:]
assert arguments[:3] == ["tunnel", "--metrics", "127.0.0.1:2000"], arguments
if arguments[3:] == ["ready"]:
    with socket.create_connection(METRICS, timeout=3) as metrics:
        sys.exit(0 if metrics.recv(1) == b"1" else 1)
assert arguments[3:5] == ["run", "--token-file"], arguments
with open(arguments[5]) as file:
    Connector(file.read().strip()).run()
