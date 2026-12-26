"""Backups outside the computer and the way back, on a real Docker (#113).

Like test_deploy_server.py, whose helpers these tests use: they build on each other, in
the order of the file, and need root and a computer without an installed server. Google
is played by a small server and a WebDAV store; the real Drive is not reached here.
"""

from __future__ import annotations

import http.server
import json
import os
import re
import shlex
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import pytest

import test_deploy_server as base
from test_deploy_server import (
    HOME, PASSWORD, ROOT, SUDO, _can_sign_in, _container, _data, _healthy, _pending, _request,
    _run, _sql, _wait_for,
)

SYSTEMD = Path("/run/systemd/system").is_dir()
TOOLS = Path("/usr/local/lib/centermanager")
UNIT = "centermanager-backup"
WORKER = "centermanager-backup"  # the container with restic
STORE = Path("/mnt/cm-test-store")
PNG = b"\x89PNG\r\n\x1a\n" + bytes(64)
KEY = re.compile(r"^    ((?:[A-Z2-9]{4}-){7}[A-Z2-9]{4})$", re.M)


# --- Helpers ----------------------------------------------------------------------


def _status() -> dict[str, str]:
    text = _run("cat", str(HOME / "backup-status/status"), check=False).stdout
    return dict(line.split("=", 1) for line in text.splitlines())


def _setup(kit, *answers: str, retype=lambda key: [key], ok: bool = True) -> str:
    """`backup setup`, reading a new key off the screen like a person."""
    process = subprocess.Popen(
        [*SUDO, kit.script, "backup", "setup"], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
    )
    process.stdin.write("".join(f"{answer}\n" for answer in answers))
    process.stdin.flush()
    said = ""
    for line in process.stdout:
        said += line
        if found := KEY.search(line):
            kit.key = found[1]
            process.stdin.write("".join(f"{answer}\n" for answer in retype(found[1])))
            process.stdin.flush()
    process.stdin.close()
    assert (process.wait(timeout=240) == 0) == ok, said + base._log()
    assert said.count(kit.key) <= 1, "the key is shown once"
    kit.said += said.replace(kit.key, "")
    return said


def _snapshots(kit) -> list[str]:
    return re.findall(r"^([0-9a-f]{8}) \d{4}-", kit.cm("backup", "list"), re.M)


def _add_file(size_mb: int) -> Path:
    """Content that takes restic a while; no row names it."""
    path = HOME / "files/Attachment/large.bin"
    _run("sh", "-c", f"head -c {size_mb}M /dev/urandom >{path} && chown 10001 {path}")
    return path


def _in_background(kit, *arguments: str) -> subprocess.Popen:
    return subprocess.Popen(
        [*SUDO, kit.script, *arguments], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8",
    )


def _script_of(kit, *arguments: str) -> str:
    pattern = f"^(/usr/bin/)?bash {kit.script} {' '.join(arguments)}"
    return _run("pgrep", "-o", "-f", pattern).stdout.strip()


def _is_sending() -> bool:
    return "restic backup" in _run("docker", "top", WORKER, "-eo", "pid,args", check=False).stdout


def _install(kit) -> None:
    kit.cm("install")


def _remove(kit) -> None:
    _run("docker", "rm", "--force", WORKER, check=False)
    if SYSTEMD:
        _run("systemctl", "disable", "--now", f"{UNIT}.timer", check=False)
    _run("rm", "-rf", str(TOOLS), *(
        f"/etc/systemd/system/{UNIT}.{kind}" for kind in ("service", "timer")))
    base._remove_server(kit)


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    base._require_clean_computer()
    assert not STORE.exists() and not TOOLS.exists()
    kit = base.Kit(tmp_path_factory.mktemp("backup"))
    kit.publish("schema", "1.1.0", '    op.execute("ALTER TABLE classes ADD COLUMN probe text")')
    kit.key = "no key yet"
    _run("mkdir", str(STORE))
    yield kit
    _remove(kit)
    _run("umount", str(STORE), check=False)
    _run("rm", "-rf", str(STORE))


@pytest.fixture(scope="module")
def filled(kit):
    """A server with made-up people, money and files."""
    _install(kit)
    _run("docker", "exec", "--interactive", "--env", f"TRIAL_USER_PASSWORD={PASSWORD}",
         _container("server"), "python", "-",
         input=(ROOT / "trial" / "fake_data.py").read_text(encoding="utf-8"))
    return kit


@pytest.fixture(scope="module")
def drive(tmp_path_factory):
    """A disk of its own for the store, with room for little."""
    image = tmp_path_factory.mktemp("drive") / "drive.img"
    _run("truncate", "--size", "600M", str(image))
    _run("mkfs.ext4", "-q", "-m", "0", str(image))
    _run("mount", "-o", "loop", str(image), str(STORE))
    _run("mkdir", str(STORE / "copies"))
    return image


# --- Setup --------------------------------------------------------------------------


def test_nothing_runs_before_the_setup(filled) -> None:
    for command in (("backup", "now"), ("backup", "list"), ("backup", "check"), ("restore", "--test")):
        assert "backup setup" in filled.cm(*command, ok=False)
    assert "CHƯA CÀI" in filled.cm("status")
    for command in (("backup",), ("backup", "other"), ("restore",), ("restore", "../x")):
        assert "Cách dùng" in filled.cm(*command, ok=False)


def test_a_place_that_cannot_hold_the_copies_is_refused(filled, drive) -> None:
    for folder in ("copies", "/mnt/not-there", str(HOME / "backups"), "/etc"):
        _setup(filled, "2", folder, ok=False)
    _setup(filled, "3", ok=False)
    assert "CHƯA CÀI" in filled.cm("status")


def test_a_key_that_was_not_put_away_is_never_used(filled, drive) -> None:
    said = _setup(filled, "2", f"{STORE}/copies", retype=lambda key: ["x", "", key[:-1]], ok=False)
    assert "Chưa cài sao lưu" in said and "MẤT KHÓA" in said
    assert _run("ls", "-A", f"{STORE}/copies").stdout == "", "no store with an unknown key"
    assert _run("test", "-e", f"{HOME}/backup/key", check=False).returncode != 0
    assert not TOOLS.exists()


def test_setup_makes_the_first_backup(filled, drive) -> None:
    refused = filled.key
    data = _data()
    _setup(filled, "2", f"{STORE}/copies/", retype=lambda key: ["wrong", key.lower().replace("-", " ")])
    assert filled.key != refused
    assert _data() == data and _healthy()
    status = _status()
    assert status["RESULT"] == status["CHECK"] == "ok"
    assert abs(int(status["SUCCESS"]) - time.time()) < 120 and int(status["STORE_BYTES"]) > 0
    assert _run("stat", "-c", "%a %U", f"{HOME}/backup/key", f"{HOME}/backup").stdout.split() == [
        "600", "root", "700", "root"]
    assert "Sao lưu ra ngoài" in (text := filled.cm("status")) and "CẢNH BÁO" not in text
    assert _run("ls", "-A", f"{HOME}/backup").stdout.split() == ["cache", "key", "settings"]


def test_the_restore_can_be_tried_without_touching_the_data(filled) -> None:
    data, server = _data(), _container("server")
    said = filled.cm("restore", "--test")
    tables, rows, files = map(int, re.search(r"(\d+) bảng, (\d+) dòng, (\d+) file", said).groups())
    assert tables > 40 and rows > 100 and files == len(data[1].splitlines()) > 0
    assert "Lưu ý" not in said
    assert _data() == data and _container("server") == server
    assert "centermanager_restore" not in _sql("SELECT string_agg(datname, ' ') FROM pg_database")
    assert int(_status()["TESTED"]) > 0


def test_the_server_sees_the_time_and_nothing_else(filled) -> None:
    server = _container("server")
    assert _run("docker", "exec", server, "ls", "-A", "/srv/backup-status").stdout == "status\n"
    write = _run("docker", "exec", server, "touch", "/srv/backup-status/x", check=False)
    assert "Read-only" in write.stderr
    mounts = json.loads(_run("docker", "inspect", server).stdout)[0]["Mounts"]
    assert {mount["Destination"] for mount in mounts} == {"/srv/files", "/srv/backup-status"}
    read = ("from centermanager_server.center.backup_status import *; from pathlib import Path;"
            "print(BackupStatusService(Path('/srv/backup-status')).get_status())")
    said = _run("docker", "exec", server, "python", "-c", read).stdout
    assert "'overdue': False" in said and "'problem': None" in said


# --- The schedule -------------------------------------------------------------------


@pytest.mark.skipif(not SYSTEMD, reason="needs systemd")
def test_the_schedule_runs_four_times_a_day_with_its_own_scripts(filled) -> None:
    shown = _run("systemctl", "show", f"{UNIT}.timer",
                 "--property=TimersCalendar,Persistent,ActiveState,UnitFileState").stdout
    assert "00/6:20:00" in shown and "Persistent=yes" in shown
    assert "ActiveState=active" in shown and "UnitFileState=enabled" in shown
    runs = _run("systemd-analyze", "calendar", "--iterations=8", "*-*-* 00/6:20:00").stdout
    assert len(set(re.findall(r"\b(\d\d):20:00", runs))) >= 4
    assert _run("stat", "-c", "%U %a", f"{TOOLS}/deploy/cm.sh").stdout.split() == ["root", "755"]
    moved = filled.clone.with_name("moved")
    filled.clone.rename(moved)  # the clone of the person is not needed for a backup
    try:
        before = _status()["SUCCESS"]
        _run("systemctl", "start", f"{UNIT}.service")
        assert int(_status()["SUCCESS"]) > int(before)
    finally:
        moved.rename(filled.clone)


def test_a_backup_and_another_command_never_run_together(filled) -> None:
    before = _status()
    holder = subprocess.Popen([*SUDO, "flock", f"{HOME}/.lock", "sleep", "30"])
    try:
        time.sleep(1)
        assert "đang chạy" in filled.cm("backup", "now", ok=False)
    finally:
        _run("pkill", "-f", "^sleep 30")
        holder.wait()
    assert _status() == before
    # Half-changed data must not become the newest backup.
    _run("tee", f"{HOME}/pending", input=f"STAGE=stopped\nOPERATION=update\nFROM={filled.start}\n")
    assert "chưa xong" in filled.cm("backup", "now", ok=False)
    assert _status()["SUCCESS"] == before["SUCCESS"] and _status()["RESULT"] == "UNFINISHED"
    filled.cm("start")
    filled.cm("backup", "now")


def test_a_server_that_was_stopped_is_backed_up_and_stays_stopped(filled) -> None:
    filled.cm("stop")
    before = int(_status()["SUCCESS"])
    filled.cm("backup", "now")
    assert int(_status()["SUCCESS"]) > before
    assert _container("server") == _container("postgres") == ""
    filled.cm("start")
    assert _healthy()


# --- Data that changes meanwhile ------------------------------------------------------


class _Office:
    """People who add and delete documents while a backup runs, over the real API."""

    def __init__(self) -> None:
        text = _request("/api/v1/auth/login", {
            "username": "admin", "password": PASSWORD, "client_version": "1.0.0"})[1]
        self.token = json.loads(text)["access_token"]
        self.saved, self.deleted, self.errors = 0, 0, []
        self._stop = threading.Event()
        self._threads = [threading.Thread(target=self._work, args=(n,)) for n in range(1, 5)]

    def _send(self, path: str, body: bytes, kind: str) -> dict:
        request = urllib.request.Request(base.URL + path, data=body, headers={
            "Authorization": f"Bearer {self.token}", "Content-Type": kind})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=30) as answer:
            return json.loads(answer.read())

    def _work(self, student: int) -> None:
        kept = []
        try:
            while not self._stop.is_set():
                line, name = uuid.uuid4().hex, uuid.uuid4()
                parts = (
                    f'--{line}\r\nContent-Disposition: form-data; name="upload_id"\r\n\r\n{name}\r\n'
                    f'--{line}\r\nContent-Disposition: form-data; name="file"; filename="a.png"\r\n'
                    f"Content-Type: image/png\r\n\r\n"
                ).encode() + PNG + os.urandom(20_000) + f"\r\n--{line}--\r\n".encode()
                self._send(f"/api/v1/files/student_document/{student}", parts,
                           f"multipart/form-data; boundary={line}")
                self.saved += 1
                kept.append(name)
                if len(kept) > 5:  # documents that the backup may just be looking at
                    number = _sql(f"SELECT id FROM documents WHERE file_path LIKE '%{kept.pop(0)}%'") \
                        if self.saved % 7 == 0 else None
                    if number:
                        self._send("/api/v1/rpc", json.dumps({
                            "service": "StudentDocumentService", "method": "delete_document",
                            "args": [int(number)]}).encode(), "application/json")
                        self.deleted += 1
        except Exception as exc:
            self.errors.append(exc)

    def __enter__(self):
        for thread in self._threads:
            thread.start()
        return self

    def __exit__(self, *_error) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join()


def test_a_backup_during_work_is_consistent(filled) -> None:
    for _round in range(3):
        with _Office() as office:
            _wait_for(lambda: office.saved > 20 and office.deleted > 0)
            filled.cm("backup", "now")
        assert office.errors == [] and office.deleted > 2, "the server went on"
        said = filled.cm("restore", "--test")
        assert "Lưu ý" not in said, "every document of the backup has its file"


def test_a_file_that_was_lost_before_does_not_spoil_the_test(filled) -> None:
    path = "/".join(_sql("SELECT file_path FROM documents ORDER BY id DESC LIMIT 1").split("/"))
    _run("rm", f"{HOME}/files/Attachment/{path.removeprefix('Attachment/')}")
    filled.cm("backup", "now")
    assert "Lưu ý: 1 bản ghi đã thiếu" in filled.cm("restore", "--test")
    _sql("DELETE FROM documents WHERE id = (SELECT max(id) FROM documents)")


# --- Failures: the old backups stay, the server runs, the next run works ---------------


def _fails(kit, result: str) -> str:
    before, snapshots = _status()["SUCCESS"], _run("ls", f"{STORE}/copies/snapshots", check=False).stdout
    said = kit.cm("backup", "now", ok=False)
    status = _status()
    assert (status["RESULT"], status["SUCCESS"]) == (result, before), said + base._log()
    assert "server vẫn chạy" in said and _healthy()
    assert "bị lỗi" in kit.cm("status")
    assert _run("ls", f"{STORE}/copies/snapshots", check=False).stdout == snapshots
    assert "stage" not in _run("ls", f"{HOME}/backup").stdout
    return said


def _works_again(kit) -> None:
    before = int(_status()["SUCCESS"])
    kit.cm("backup", "now")
    status = _status()
    assert int(status["SUCCESS"]) > before and status["RESULT"] == "ok"
    assert "bị lỗi" not in kit.cm("status")
    kit.cm("restore", "--test")


def test_a_full_store(filled) -> None:
    large = _add_file(40)
    _run("sh", "-c", f"dd if=/dev/zero of={STORE}/filler bs=1M 2>/dev/null; true")
    assert "đã đầy" in _fails(filled, "STORE_FULL")
    _run("rm", str(large))
    # The old backups can be read without a free byte.
    filled.cm("restore", "--test")
    _run("rm", f"{STORE}/filler")
    _works_again(filled)


def test_a_drive_that_is_not_there(filled, drive) -> None:
    _run("umount", str(STORE))
    try:
        assert "Ổ rời chưa cắm" in _fails(filled, "NO_STORE")
        assert list(STORE.iterdir()) == [], "nothing is written beside the drive"
        _run("mkdir", f"{STORE}/copies")  # an empty folder is not taken for a store either
        _fails(filled, "NO_STORE")
        _run("rmdir", f"{STORE}/copies")
    finally:
        _run("mount", "-o", "loop", str(drive), str(STORE))
    _works_again(filled)


def test_a_wrong_key(filled) -> None:
    _run("cp", "-p", f"{HOME}/backup/key", f"{HOME}/key-aside")
    _run("tee", f"{HOME}/backup/key", input="ABCDEFGH" * 4)
    try:
        _fails(filled, "WRONG_KEY")
        assert "Khóa" in filled.cm("restore", "--test", ok=False)
    finally:
        _run("mv", f"{HOME}/key-aside", f"{HOME}/backup/key")
    _works_again(filled)


@pytest.mark.parametrize("how", ["INT", "TERM", "KILL"])
def test_an_interrupted_backup(filled, how) -> None:
    before = _status()
    large = _add_file(400)  # so there is time to interrupt it
    try:
        process = _in_background(filled, "backup", "now")
        _wait_for(_is_sending)
        _run("kill", f"-{how}", _script_of(filled, "backup", "now"))
        said = process.communicate(timeout=60)[0]
        assert process.returncode != 0
        assert _status()["SUCCESS"] == before["SUCCESS"] and _healthy()
        if how != "KILL":
            assert "Bị ngắt" in said and _status()["RESULT"] == "INTERRUPTED"
            assert not _run("docker", "ps", "--quiet", "--filter", f"name={WORKER}").stdout
    finally:
        _run("rm", str(large))
    if how == "KILL":
        # What a power cut also ends: the orphans of cm.sh, which hold its lock.
        _run("pkill", "-KILL", "-f", f"docker run .*{WORKER}", check=False)
    _works_again(filled)


def test_a_damaged_store_is_found_and_reported(filled) -> None:
    filled.cm("backup", "check")  # also removes what the interrupted runs had sent
    pack = _run("sh", "-c", f"ls -S {STORE}/copies/data/*/* | head -n 1").stdout.strip()
    _run("cp", "-a", f"{STORE}/copies/data", "/tmp/cm-test-data")
    _run("sh", "-c", f"chmod u+w {pack}; printf broken | dd of={pack} conv=notrunc 2>/dev/null")
    try:
        assert "bị hỏng" in filled.cm("backup", "check", ok=False)
        assert _status()["CHECK"] == "damaged" and "bị hỏng" in filled.cm("status")
        # The newest backup need not use that one pack, but it cannot do without all.
        _run("find", f"{STORE}/copies/data", "-type", "f", "-exec", "truncate", "-s", "0", "{}", "+")
        filled.cm("restore", "--test", ok=False)
        assert _healthy()
    finally:
        _run("rm", "-rf", f"{STORE}/copies/data")
        _run("mv", "/tmp/cm-test-data", f"{STORE}/copies/data")
    assert "nguyên vẹn" in filled.cm("backup", "check")
    assert _status()["CHECK"] == "ok" and "bị hỏng" not in filled.cm("status")


def test_old_backups_are_thinned_out(filled) -> None:
    image = _run("docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}",
                 "centermanager-backup").stdout.split()[0]
    script = ("day=1; while [ $day -le 420 ]; do restic backup --quiet --host centermanager"
              " --time \"$(date -d @$(($(date +%s) - day * 86400)) '+%F %T')\" /etc/hostname;"
              " day=$((day + ${STEP:-1})); [ $day -lt 40 ] || STEP=20; done")
    _run("docker", "run", "--rm", "--network", "none", "--volume", f"{STORE}/copies:/store",
         "--volume", f"{HOME}/backup/key:/key:ro", "--env", "RESTIC_PASSWORD_FILE=/key",
         "--env", "RESTIC_REPOSITORY=/store", image, "sh", "-c", script, timeout=300)
    recent = _snapshots(filled)
    today = [line for line in filled.cm("backup", "list").splitlines()
             if time.strftime("%Y-%m-%d") in line or time.strftime(
                 "%Y-%m-%d", time.localtime(time.time() + 7 * 3600)) in line]
    filled.cm("backup", "now")
    kept = _snapshots(filled)
    assert len(recent) > 55 and len(kept) < len(today) + 2 + 7 + 4 + 12
    assert set(line[:8] for line in today) <= set(kept), "everything of the last two days"
    assert len(kept) >= len(today) + 5 + 8, "days, weeks and months are left"


# --- Restoring ------------------------------------------------------------------------


def test_a_restore_needs_a_backup_and_the_consent(filled) -> None:
    data = _data()
    assert "Không" in filled.cm("restore", "00000000", ok=False)
    for answer in ("", "co\n"):
        said = filled.cm("restore", "latest", ok=False, answer=answer)
        assert "SẼ KHÔNG CÒN" in said
    assert _data() == data and _healthy()


def _change_everything() -> None:
    _sql("UPDATE students SET notes = 'after the backup'")
    _sql("DELETE FROM incomes")
    _run("sh", "-c", f"rm -rf {HOME}/files/Attachment/Uploads/Students")
    path = f"{HOME}/files/Attachment/new.png"
    _run("sh", "-c", f"echo new >{path} && chown 10001 {path}")


def test_a_restore_brings_back_rows_and_files(filled) -> None:
    filled.cm("backup", "now")
    data, snapshot = _data(), _snapshots(filled)[-1]
    _change_everything()
    changed = _data()
    said = filled.cm("restore", snapshot, answer="KHOI PHUC\n")
    assert _data() == data and _healthy() and _can_sign_in() and _pending() == {}
    # What was there just before is not in use any more, but it is not gone either.
    dump, folder = re.search(r"được giữ ở (\S+) và (\S+)", said).groups()
    assert _run("test", "-s", dump).returncode == 0
    files = _run("sh", "-c", f"cd {folder} && find . -type f -exec sha256sum {{}} + | sort").stdout
    assert files == changed[1]


@pytest.mark.parametrize("how", ["INT", "KILL"])
def test_an_interrupted_restore_returns_to_the_present_data(filled, how) -> None:
    _change_everything()
    data = _data()
    process = _in_background(filled, "restore", "latest")
    process.stdin.write("KHOI PHUC\n")
    process.stdin.close()
    process.stdin = None
    # The files were exchanged after the database, so both are the restored ones now.
    _wait_for(lambda: _pending().get("STAGE") == "changing"
              and _run("sh", "-c", f"ls -d {HOME}/backups/cm-*-files | wc -l").stdout.strip() == "2")
    _run("kill", f"-{how}", _script_of(filled, "restore", "latest"))
    process.communicate(timeout=240)
    assert process.returncode != 0
    if how == "KILL":
        _run("pkill", "-KILL", "-f", "docker compose --project-name centermanager", check=False)
        _run(*shlex.split(base.RESTART_DOCKER))
        _wait_for(lambda: _container("postgres") != "")
        assert _container("server") == "", "no server runs on half-changed data"
        assert "chưa xong" in filled.cm("start")
    assert _healthy() and _data() == data and _pending() == {}
    assert _run("sh", "-c", f"ls -d {HOME}/backups/cm-*-files | wc -l").stdout.strip() == "1"


def test_a_backup_of_an_older_version_is_brought_up_to_date(filled) -> None:
    filled.cm("backup", "now")
    old = _snapshots(filled)[-1]
    filled.cm("update", "schema")
    _sql("UPDATE classes SET probe = 'newer'")
    filled.cm("backup", "now")
    newer = _snapshots(filled)[-1]
    filled.cm("restore", old, answer="KHOI PHUC\n")
    assert filled.running() == "schema" and _healthy()
    assert _sql("SELECT count(*), count(probe) FROM classes") == "3|0"

    filled.cm("rollback", answer="KHOI PHUC\n")
    data = _data()
    said = filled.cm("restore", newer, answer="KHOI PHUC\n", ok=False)
    assert "1.1.0" in said and f"cm.sh update {filled.versions['schema'][:12]}" in said
    assert _data() == data and _healthy() and filled.running() == "start"


def test_everything_returns_on_an_empty_computer_with_the_store_and_the_key(filled) -> None:
    filled.cm("backup", "now")
    _sql("DELETE FROM user_sessions") if "user_sessions" in _data()[0] else None
    filled.cm("backup", "now")
    data, snapshots = _data(), _snapshots(filled)
    secrets = _run("cat", f"{HOME}/.env").stdout
    _remove(filled)
    assert not HOME.exists() and not TOOLS.exists()

    _install(filled)
    assert _sql("SELECT count(*) FROM students") == "0"
    assert _run("cat", f"{HOME}/.env").stdout != secrets
    said = _setup(filled, "2", f"{STORE}/copies", "wrong", filled.key)
    assert "đã có bản sao lưu" in said and "CHƯA tự sao lưu" in said
    # An empty database must not become the newest backup by itself.
    assert "ĐANG CÓ TRÊN MÁY NÀY" in filled.cm("backup", "now", ok=False)
    assert not TOOLS.exists() and _snapshots(filled) == snapshots

    filled.cm("restore", "latest", answer="KHOI PHUC\n")
    assert _data() == data and _can_sign_in()
    assert (TOOLS / "deploy/cm.sh").exists(), "from now on this computer makes the backups"
    filled.cm("backup", "now")


# --- Google Drive ---------------------------------------------------------------------


class _Google(http.server.BaseHTTPRequestHandler):
    answer: dict = {}
    asked: list[dict] = []

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        self.asked.append(dict(urllib.parse.parse_qsl(body)))
        self.send_response(200 if "refresh_token" in self.answer else 400)
        self.end_headers()
        self.wfile.write(json.dumps(self.answer, indent=2).encode())

    def log_message(self, *_arguments) -> None:
        pass


@pytest.fixture
def google(filled, tmp_path):
    """The two addresses of Google in the script, led to this computer."""
    server = http.server.HTTPServer(("127.0.0.1", 0), _Google)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    image = _run("docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}",
                 "centermanager-backup").stdout.split()[0]
    _run("docker", "run", "--detach", "--name", "cm-test-cloud", image,
         "rclone", "serve", "webdav", "/srv", "--addr", ":8080")
    address = _run("docker", "inspect", "--format",
                   "{{.NetworkSettings.Networks.bridge.IPAddress}}", "cm-test-cloud").stdout.strip()
    script = filled.clone / "CenterManager/deploy/backup.sh"
    original = script.read_text(encoding="utf-8")
    text = original.replace(
        "GOOGLE_TOKEN=https://oauth2.googleapis.com/token",
        f"GOOGLE_TOKEN=http://127.0.0.1:{server.server_port}/token",
    ).replace('"type = drive"', f'"type = webdav" "url = http://{address}:8080"')
    assert text.count("127.0.0.1:") == 2 and "webdav" in text
    script.write_text(text, encoding="utf-8")
    yield _Google
    script.write_text(original, encoding="utf-8")
    server.shutdown()
    _run("docker", "rm", "--force", "cm-test-cloud")


CLIENT, SECRET, REFRESH = "123-abc.apps.googleusercontent.com", "GOCSPX-test_Secret", "1//0test-Refresh"


def _connect(kit, change=lambda address: address, ok: bool = True) -> str:
    """Answer like a person who copies the address from the browser."""
    process = subprocess.Popen(
        [*SUDO, "env", "no_proxy=127.0.0.1", kit.script, "backup", "setup"], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
    )
    process.stdin.write(f"1\n{CLIENT}\n{SECRET}\n")
    process.stdin.flush()
    said = ""
    for line in process.stdout:
        said += line
        if line.startswith("https://accounts.google.com/"):
            kit.asked = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(line.strip()).query))
            back = change(f"http://127.0.0.1:53682/?state={kit.asked['state']}&code=4%2F0Abc-d_e&scope=x")
            process.stdin.write(back + "\n")
            process.stdin.flush()
    assert (process.wait(timeout=240) == 0) == ok, said + base._log()
    kit.said += said
    return said


def test_the_store_moves_to_google_drive(filled, google) -> None:
    settings = _run("cat", f"{HOME}/backup/settings").stdout
    google.answer = {"error": "invalid_grant"}
    assert "invalid_grant" in _connect(filled, ok=False)
    assert "không phải của lần nối" in _connect(
        filled, lambda address: address.replace("state=", "state=0"), ok=False)
    assert "chưa cho phép" in _connect(
        filled, lambda address: re.sub("code=[^&]*", "error=access_denied", address), ok=False)
    google.answer = {"access_token": "a", "refresh_token": REFRESH, "scope": "openid"}
    assert "chưa đánh dấu" in _connect(filled, ok=False)
    assert _run("cat", f"{HOME}/backup/settings").stdout == settings, "the old store is still used"

    google.answer["scope"] = "https://www.googleapis.com/auth/drive.file"
    assert "KHÓA MÃ HÓA" not in _connect(filled), "the key that was put away stays"
    assert filled.asked["scope"] == "https://www.googleapis.com/auth/drive.file"
    assert filled.asked["redirect_uri"] == "http://127.0.0.1:53682/"
    assert filled.asked["access_type"] == "offline"
    assert google.asked[-1] == {
        "grant_type": "authorization_code", "code": "4/0Abc-d_e", "client_id": CLIENT,
        "client_secret": SECRET, "redirect_uri": "http://127.0.0.1:53682/"}
    access = f"{HOME}/backup/rclone/rclone.conf"
    assert _run("stat", "-c", "%a", access).stdout == "600\n"
    assert _run("grep", "-c", "scope = drive.file", access).stdout == "1\n"
    assert len(_snapshots(filled)) == 1
    filled.cm("restore", "--test")

    # Without the network: said clearly, nothing is noted as done, and the next run works.
    before = _status()["SUCCESS"]
    _run("docker", "stop", "--time", "1", "cm-test-cloud")
    said = filled.cm("backup", "now", ok=False)
    assert "Kiểm tra mạng" in said and _healthy()
    assert _status()["RESULT"] == "NO_NETWORK" and _status()["SUCCESS"] == before
    _run("docker", "start", "cm-test-cloud")
    _works_again(filled)


def test_a_withdrawn_permission_of_google_is_named(filled) -> None:
    """The real rclone, with the answers that Google gives in such cases."""
    script = (
        'eval "$(sed -n "/^reason() {/,/^}/p" "$1")"; backup_setting() { echo drive; };'
        "free_gb() { echo 9; }; INTERRUPTED=0 HOME_DIR=/ ERRORS=$2; reason 1"
    )
    path = filled.clone.parent / "errors"
    for text, expected in {
        "rclone: couldn't fetch token: invalid_grant: maybe token expired?": "NO_ACCESS",
        "googleapi: Error 403: The user's Drive storage quota has been exceeded., "
        "storageQuotaExceeded": "STORE_FULL",
        "googleapi: Error 403: Rate Limit Exceeded, userRateLimitExceeded": "OTHER",
        "dial tcp: lookup www.googleapis.com: no such host": "NO_NETWORK",
    }.items():
        path.write_text(text)
        done = subprocess.run(
            ["bash", "-c", script, "-", str(ROOT / "deploy/backup.sh"), str(path)],
            capture_output=True, text=True, check=True)
        assert done.stdout.strip() == expected, text


# --- Secrets --------------------------------------------------------------------------


def test_no_key_token_or_person_is_in_any_log(filled) -> None:
    values = [filled.key, filled.key.replace("-", ""), SECRET, REFRESH, "4/0Abc-d_e"]
    values += [line.partition("=")[2] for line in _run("cat", f"{HOME}/.env").stdout.splitlines()
               if line.startswith(("CM_DATABASE_PASSWORD=", "CM_JWT_SECRET="))]
    people = [name for name in _sql("SELECT full_name FROM students").splitlines() if name]
    paths = [path for path in _sql("SELECT file_path FROM documents").splitlines() if path]
    assert len(people) > 20 and paths
    places = {
        "output": filled.said,
        "logs": _run("sh", "-c", f"cat {HOME}/logs/*").stdout,
        "status": _run("sh", "-c", f"cat {HOME}/backup-status/*").stdout,
        "server": _run("docker", "logs", _container("server")).stderr,
    }
    if SYSTEMD:
        places["journal"] = _run("journalctl", "--unit", UNIT, "--no-pager").stdout
    assert "Kho sao lưu" in places["output"] and "backup now" in places["logs"]
    # Only names of places reach the report of a failed test, never a value.
    leaks = [place for place, text in places.items() if any(item in text for item in values)]
    assert leaks == []
    assert [place for place, text in places.items()
            if any(item in text for item in [*people, *paths])] == []
    # And no access to Google in the backups themselves.
    assert "rclone" not in (ROOT / "deploy/backup.sh").read_text(encoding="utf-8").split(
        "collect() {")[1].split("\n}\n")[0]


@pytest.mark.skipif(not SYSTEMD, reason="needs systemd")
def test_stopping_the_scheduled_backup_ends_it_cleanly(filled) -> None:
    _setup(filled, "2", f"{STORE}/copies")
    before = _status()["SUCCESS"]
    large = _add_file(400)
    try:
        _run("systemctl", "start", "--no-block", f"{UNIT}.service")
        _wait_for(_is_sending)
        _run("systemctl", "stop", f"{UNIT}.service")
        assert _status()["RESULT"] == "INTERRUPTED" and _status()["SUCCESS"] == before
        assert not _run("docker", "ps", "--quiet", "--filter", f"name={WORKER}").stdout
    finally:
        _run("rm", str(large))
    _works_again(filled)
