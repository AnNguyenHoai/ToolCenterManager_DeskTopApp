"""TECH-106d: ``backend.mode=remote`` opens the app without the local runtime."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import uvicorn
from test_rpc_reads import PASSWORD

ROOT = Path(__file__).resolve().parents[1]


def test_app_starts_signs_in_and_never_touches_local_data(server, tmp_path) -> None:
    client, database = server
    database.restore()
    host = uvicorn.Server(uvicorn.Config(
        client.app, host="127.0.0.1", port=0, log_level="warning", lifespan="off",
    ))
    thread = threading.Thread(target=host.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 20
        while not host.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert host.started
        port = host.servers[0].sockets[0].getsockname()[1]
        run = subprocess.run(
            [sys.executable, str(ROOT / "tests_remote_ui" / "startup_driver.py"),
             str(tmp_path / "runtime"), f"http://127.0.0.1:{port}", "teacher", PASSWORD],
            cwd=tmp_path, capture_output=True, text=True, timeout=90,
            env={**os.environ, "PYTHONPATH": str(ROOT / "src"),
                 "QT_QPA_PLATFORM": "offscreen", "NO_PROXY": "127.0.0.1"},
        )
    finally:
        host.should_exit = True
        thread.join(20)

    lines = [line for line in run.stdout.splitlines() if line.startswith("RESULT ")]
    assert lines, run.stderr[-3000:]
    result = json.loads(lines[0].removeprefix("RESULT "))
    assert result["login_error"] == ""
    assert result["exit_code"] == 0, run.stderr[-3000:]
    assert result["visible"] and result["students"] > 0 and result["classes"] > 0
    assert result["called"] == []
    assert result["seen"] == {"import": [], "process": [], "sqlite": [], "center_db": []}
    assert not result["sqlcipher_loaded"]
    assert result["center_db_files"] == []
