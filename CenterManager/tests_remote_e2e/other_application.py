"""Starts ``somebody_else.py`` and tells it what to do."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from test_rpc_reads import PASSWORD

HERE = Path(__file__).resolve().parent


class SomebodyElse:
    """The application of a second user, in a process of its own."""

    def __init__(self, server_url: str, ids, log: Path, username: str) -> None:
        self._log = log
        with log.open("w") as stderr:
            self.process = subprocess.Popen(
                [sys.executable, str(HERE / "somebody_else.py"), server_url, username, PASSWORD,
                 str(ids.student), str(ids.income)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, text=True,
                env={**os.environ, "PYTHONPATH": str(HERE.parent / "src"),
                     "QT_QPA_PLATFORM": "offscreen"},
            )

    def starts(self, request: str) -> None:
        """Without waiting, so that the application of the test goes on meanwhile."""
        self.process.stdin.write(f"{request}\n")
        self.process.stdin.flush()

    def wait(self) -> None:
        line = self.process.stdout.readline().strip()
        assert line == "READY", self._log.read_text(errors="replace")[-4000:]

    def edits(self, what: str) -> None:
        self.starts(what)
        self.wait()

    def closes(self) -> None:
        self.starts("close")
        assert self.process.wait(30) == 0, self._log.read_text(errors="replace")[-4000:]
