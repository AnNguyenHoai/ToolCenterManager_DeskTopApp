"""The data of the old app comes into a server installed by cm.sh, on a real Docker (#134).

Like the other tests here: they build on each other, in the order of the file, and need
root and a computer without an installed server. The invented old app and its transfer
files are made inside the server image, which has all it takes. The files of the real
Windows tool are used too where ``CM_TEST_TRANSFER_FILES`` names the folder with them
(see windows-remote-exe.yml): N.cmdata, and its password in N.txt.
"""

from __future__ import annotations

import json
import os
import pty
import re
import select
import shlex
import threading
import time
from pathlib import Path

import pytest

import test_backup
import test_deploy_server as base
from test_deploy_server import (
    HOME, PASSWORD, ROOT, SUDO, _can_sign_in, _container, _data, _healthy, _pending, _request,
    _run, _sql, _wait_for,
)

FILE_PASSWORD = "ABCD-EFGH-JKLM-NPQR-STUV"
OLD_ADMIN, OLD_PASSWORD = "quanly.cu", "Mat-Khau-Cu-114"  # see tests/old_app.py
PEOPLE = ("Nguyen Van Mau", "0900000123", "Lop bi mat", OLD_ADMIN, OLD_PASSWORD)
CONFIRMATION = "NHAP DU LIEU"
QUESTION = "Mật khẩu của file"
STORE = Path("/mnt/cm-test-import-store")
FROM_WINDOWS = os.environ.get("CM_TEST_TRANSFER_FILES")

MAKE_FILES = f"""
import hashlib, sys
from pathlib import Path
sys.path.insert(0, "/opt/centermanager/server/tests")
import old_app
out, password = Path("/out"), {FILE_PASSWORD!r}
app = old_app.make(Path("/tmp/new"))
old_app.make_transfer_file(app, out / "first.cmdata", password)
old_app.change(app, "INSERT INTO students (student_code, full_name, status, created_at, updated_at)"
    " VALUES ('S3', 'Nguyen Van Mau', 'ACTIVE', '2026-12-21 01:00:00', '2026-12-21 01:00:00')",
    "UPDATE incomes SET amount = 7 WHERE id = 1")
old_app.make_transfer_file(app, out / "second.cmdata", password, created_at="2026-12-21T09:30:00+07:00")
old_app.change(app, "UPDATE users SET is_active = 0")
old_app.make_transfer_file(app, out / "nobody.cmdata", password)
older = old_app.make(Path("/tmp/older"), old_app.OLDER)
old_app.make_transfer_file(older, out / "older.cmdata", password, revision=old_app.OLDER)
content = (out / "first.cmdata").read_bytes()
(out / "cut.cmdata").write_bytes(content[:-4096])
print(old_app.KEY.hex())
"""

# A server whose database changes money while it is loaded: the comparison must see it.
SPOIL = '''    op.execute("""CREATE FUNCTION spoil() RETURNS trigger LANGUAGE plpgsql AS
        $$ BEGIN NEW.amount := NEW.amount + 1; RETURN NEW; END $$""")
    op.execute("CREATE TRIGGER spoil BEFORE INSERT ON incomes FOR EACH ROW EXECUTE FUNCTION spoil()")
'''
# Loading takes long enough to interrupt it.
SLOW = '''    op.execute("""CREATE FUNCTION wait() RETURNS trigger LANGUAGE plpgsql AS
        $$ BEGIN PERFORM pg_sleep(60); RETURN NEW; END $$""")
    op.execute("CREATE TRIGGER wait BEFORE INSERT ON incomes FOR EACH ROW EXECUTE FUNCTION wait()")
'''


class Terminal:
    """cm.sh in a terminal, where alone it takes the password."""

    def __init__(self, kit, *arguments: str) -> None:
        self._kit, self.said = kit, ""
        self.pid, self._screen = pty.fork()
        if self.pid == 0:
            os.execvp((SUDO + [kit.script])[0], [*SUDO, kit.script, "import", *arguments])

    def _read(self) -> bool:
        try:
            content = os.read(self._screen, 65536)
        except OSError:  # the other side is closed
            return False
        self.said += content.decode("utf-8", "replace")
        return bool(content)

    def wait_for(self, text: str, seconds: float = 240) -> None:
        end, start = time.monotonic() + seconds, getattr(self, "_seen", 0)
        while text not in self.said[start:]:
            assert time.monotonic() < end, f"no {text!r} in:\n{self.said}{base._log()}"
            if select.select([self._screen], [], [], 1)[0]:
                assert self._read(), f"no {text!r} in:\n{self.said}{base._log()}"
        self._seen = self.said.index(text, start) + len(text)

    def type(self, text: str) -> None:
        # Only when nothing is echoed any more is the script waiting for a secret.
        time.sleep(0.3)
        os.write(self._screen, text.encode())

    def close_window(self) -> None:
        os.close(self._screen)

    def end(self, ok: bool) -> str:
        while self._read():
            pass
        _, status = os.waitpid(self.pid, 0)
        self.said = self.said.replace("\r\n", "\n")
        self._kit.said += self.said
        assert (os.waitstatus_to_exitcode(status) == 0) == ok, self.said + base._log()
        return self.said


def _import(kit, name: str, *options: str, ok: bool = True, answer: str | None = None,
            password: str = FILE_PASSWORD) -> str:
    """Without ``answer`` it is the confirmation, where the command is to succeed."""
    if answer is None and ok and "--test" not in options:
        answer = CONFIRMATION
    terminal = Terminal(kit, *options, str(kit.files / name))
    terminal.wait_for(QUESTION)
    terminal.type(password + "\n")
    if answer is not None:
        terminal.wait_for(f"Gõ {CONFIRMATION}")
        terminal.type(answer + "\n")
    return terminal.end(ok)


def _left_as_before(kit, data) -> None:
    """After a command that must not have changed anything."""
    assert _data() == data and _healthy() and _pending() == {}
    assert _sql("SELECT count(*) FROM pg_database WHERE datname LIKE 'centermanager_%'") == "0"
    assert _run("test", "-e", str(HOME / "import"), check=False).returncode == 1
    assert _run("docker", "ps", "--quiet", "--all", "--filter",
                "label=com.docker.compose.oneoff=True").stdout == ""


def _reports() -> list[str]:
    return _run("sh", "-c", f"ls -d {HOME}/import-reports/* 2>/dev/null || true").stdout.split()


def _signs_in(username: str, password: str) -> bool:
    return _request("/api/v1/auth/login", {
        "username": username, "password": password, "client_version": "1.0.0"})[0] == 200


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    base._require_clean_computer()
    assert not STORE.exists() and not test_backup.TOOLS.exists()
    kit = base.Kit(tmp_path_factory.mktemp("import"))
    kit.publish("spoil", "1.1.0", SPOIL)
    kit.publish("slow", "1.2.0", SLOW)
    kit.key = "no key yet"
    _run("mkdir", str(STORE))
    kit.cm("install")
    kit.files = tmp_path_factory.mktemp("usb")
    kit.files.chmod(0o777)
    made = _run(
        "docker", "run", "--rm", "--interactive", "--network", "none", "--volume", f"{kit.files}:/out",
        "--volume", f"{ROOT}/tests:/opt/centermanager/server/tests:ro",
        f"centermanager-server:{kit.start}", "python", "-", input=MAKE_FILES,
    )
    kit.old_key = made.stdout.split()[-1]
    yield kit
    test_backup._remove(kit)
    _run("rm", "-rf", str(STORE))


# --- Before anything is imported ------------------------------------------------------


def test_what_is_missing_is_said_before_the_password_is_asked(kit) -> None:
    data, file = _data(), str(kit.files / "first.cmdata")
    for arguments in ((), ("--test",), ("--other", file), (file, file)):
        assert "Cách dùng" in kit.cm("import", *arguments, ok=False)
    assert "Không thấy file" in kit.cm("import", "--test", "/media/usb/none.cmdata", ok=False)
    # A password from a pipe would have been in a file or a command line before.
    said = kit.cm("import", "--test", file, answer=FILE_PASSWORD + "\n", ok=False)
    assert "gõ bằng bàn phím" in said
    assert "backup setup" in Terminal(kit, file).end(ok=False)
    _left_as_before(kit, data)


def test_an_empty_server_can_try_the_file(kit) -> None:
    data = _data()
    said = _import(kit, "first.cmdata", "--test")
    assert "File được tạo lúc 17:05 ngày 20/12/2026" in said
    assert "KHỚP" in said and "không có dòng nào do người dùng nhập" in said
    assert re.search(r"Khoản thu +3 +3 +0", said) and re.search(r"Tổng thu tiền mặt +250,001 +250,001 +0", said)
    assert "Đây là lần thử" in said and CONFIRMATION not in said
    _left_as_before(kit, data)


@pytest.fixture(scope="module")
def filled(kit):
    """The server with made-up people of its own, and with backups."""
    _run("docker", "exec", "--interactive", "--env", f"TRIAL_USER_PASSWORD={PASSWORD}",
         _container("server"), "python", "-",
         input=(ROOT / "trial" / "fake_data.py").read_text(encoding="utf-8"))
    test_backup._setup(kit, "2", str(STORE))
    return kit


def test_a_trial_changes_nothing_while_the_server_answers(filled) -> None:
    data, server, answers, stop = _data(), _container("server"), [], threading.Event()

    def use_the_app() -> None:
        while not stop.wait(0.2):
            answers.append(_healthy())

    user = threading.Thread(target=use_the_app)
    user.start()
    try:
        said = _import(filled, "first.cmdata", "--test")
    finally:
        stop.set()
        user.join()
    assert len(answers) > 10 and all(answers)
    lost = re.search(r"SẼ MẤT ([\d,]+) DÒNG", said)
    assert lost and int(lost[1].replace(",", "")) > 100 and "Học sinh: 24" in said
    _left_as_before(filled, data)
    assert _container("server") == server
    folder = _reports()[-1]
    assert _run("stat", "-c", "%a %U", str(HOME / "import-reports"), folder).stdout.split() == [
        "700", "root"] * 2
    assert _run("cat", f"{folder}/bao-cao.txt").stdout.strip() in said


# --- Failures: the server keeps its data, and the command can be run again -------------


def test_three_wrong_passwords(filled) -> None:
    data = _data()
    terminal = Terminal(filled, str(filled.files / "first.cmdata"))
    for _ in range(3):
        terminal.wait_for(QUESTION)
        terminal.type("ABCD-EFGH-JKLM-NPQR-STUW\n")
    said = terminal.end(ok=False)
    assert said.count("Mật khẩu không đúng") == 3 and "không thay đổi, server vẫn chạy" in said
    _left_as_before(filled, data)

    terminal = Terminal(filled, "--test", str(filled.files / "first.cmdata"))
    terminal.wait_for(QUESTION)
    terminal.type("wrong\n")
    terminal.wait_for(QUESTION)
    terminal.type(FILE_PASSWORD.lower().replace("-", " ") + "\n")
    assert "KHỚP" in terminal.end(ok=True)


@pytest.mark.parametrize("name, reason", [
    ("cut.cmdata", "chép chưa hết"),
    ("nobody.cmdata", "không có quản trị viên nào đăng nhập được"),
])
def test_a_file_that_cannot_be_used(filled, name, reason) -> None:
    data = _data()
    said = _import(filled, name, ok=False)
    assert reason in said and "không thay đổi, server vẫn chạy" in said and "Gõ" not in said
    _left_as_before(filled, data)


def test_too_little_space(filled, tmp_path) -> None:
    data = _data()
    fake = tmp_path / "df"
    fake.write_text('#!/bin/sh\nprintf "Avail\\n%s\\n" $((1024 * 1024 * 1024))\n')
    fake.chmod(0o755)
    script, filled.script = filled.script, str(tmp_path / "cm")
    Path(filled.script).write_text(f'#!/bin/sh\nPATH={tmp_path}:$PATH exec {script} "$@"\n')
    Path(filled.script).chmod(0o755)
    try:
        said = Terminal(filled, str(filled.files / "first.cmdata")).end(ok=False)
    finally:
        filled.script = script
    assert "không đủ chỗ" in said and "Chưa thay đổi gì" in said
    _left_as_before(filled, data)


def test_a_difference_stops_the_import(filled) -> None:
    filled.cm("update", "spoil")
    data, before = _data(), _reports()
    said = _import(filled, "first.cmdata", ok=False)
    assert "KHÔNG khớp" in said and re.search(r"Tổng thu tiền mặt +250,001 +250,003 +2", said)
    _left_as_before(filled, data)
    folder, = set(_reports()) - set(before)
    assert "reconcile-report.json" in _run("ls", folder).stdout
    filled.cm("rollback", answer="KHOI PHUC\n")


@pytest.mark.parametrize("how", ["Ctrl+C", "window closed", "KILL"])
def test_an_interrupted_load(filled, how) -> None:
    if filled.running() != "slow":
        filled.cm("update", "slow")
    data = _data()
    terminal = Terminal(filled, str(filled.files / "first.cmdata"))
    terminal.wait_for(QUESTION)
    terminal.type(FILE_PASSWORD + "\n")
    _wait_for(lambda: _sql(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = 'centermanager_restore'"
        " AND wait_event = 'PgSleep'") == "1")
    # It sits in pipes now, and in no list of processes.
    running = _run("ps", "-eo", "args").stdout
    assert "centermanager_migrate" in running and FILE_PASSWORD not in running
    environments = _run(
        "sh", "-c", "for p in $(pgrep -f 'cm.sh|docker compose|centermanager_migrate');"
        " do tr '\\0' '\\n' </proc/$p/environ; done 2>/dev/null; true").stdout
    assert "CM_SERVER_JWT_SECRET" in environments and FILE_PASSWORD not in environments
    if how == "Ctrl+C":
        terminal.type("\x03")
        assert "Đã bị ngắt" in terminal.end(ok=False)
    elif how == "window closed":
        terminal.close_window()
        os.waitpid(terminal.pid, 0)
    else:
        script = _run("pgrep", "-o", "-f", f"^(/usr/bin/)?bash {filled.script} import").stdout.strip()
        _run("kill", "-KILL", script)
        os.waitpid(terminal.pid, 0)
        _run("pkill", "-KILL", "-f", "docker compose --project-name centermanager", check=False)
        assert _data() == data and _healthy()
        filled.cm("rollback", answer="KHOI PHUC\n")
        data = _data()
        _import(filled, "first.cmdata", "--test")  # also removes what the killed one left
    _left_as_before(filled, data)


def test_nothing_happens_without_the_consent(filled) -> None:
    data, backups = _data(), test_backup._snapshots(filled)
    said = _import(filled, "first.cmdata", ok=False, answer="co")
    assert "Đã hủy" in said and "TOÀN BỘ" in said and "APP CŨ" in said
    _left_as_before(filled, data)
    assert test_backup._snapshots(filled) == backups


def test_no_import_without_a_backup(filled) -> None:
    data = _data()
    _run("mv", f"{STORE}/config", f"{STORE}/config-aside")
    try:
        said = _import(filled, "first.cmdata", ok=False, answer=CONFIRMATION)
        assert "Chưa sao lưu được nên chưa nhập" in said
    finally:
        _run("mv", f"{STORE}/config-aside", f"{STORE}/config")
    _left_as_before(filled, data)


@pytest.mark.parametrize("how", ["INT", "KILL"])
@pytest.mark.parametrize("stage", ["stopped", "changing"])
def test_an_import_interrupted_during_the_exchange(filled, stage, how) -> None:
    data = _data()
    terminal = Terminal(filled, str(filled.files / "first.cmdata"))
    terminal.wait_for(QUESTION)
    terminal.type(FILE_PASSWORD + "\n")
    terminal.wait_for(f"Gõ {CONFIRMATION}")
    # The stages pass quickly, so the script itself is held where it writes one.
    script = _run("pgrep", "-o", "-f", f"^(/usr/bin/)?bash {filled.script} import").stdout.strip()
    terminal.type(CONFIRMATION + "\n")
    _wait_for(lambda: _pending().get("STAGE") == stage)
    _run("kill", f"-{how}", script)
    if how == "INT":
        assert "như trước" in terminal.end(ok=False)
    else:
        os.waitpid(terminal.pid, 0)
        _run("pkill", "-KILL", "-f", "docker compose --project-name centermanager", check=False)
        _run(*shlex.split(base.RESTART_DOCKER))
        _wait_for(lambda: _container("postgres") != "")
        assert "chưa xong" in filled.cm("start")
    _left_as_before(filled, data)


# --- The import -----------------------------------------------------------------------


def test_the_data_of_the_old_app_takes_over(filled) -> None:
    before = _data()
    token = json.loads(_request("/api/v1/auth/login", {
        "username": "quanly", "password": PASSWORD, "client_version": "1.0.0"})[1])["refresh_token"]
    filled.before = before
    said = _import(filled, "first.cmdata")
    assert "Xong. Server chạy với dữ liệu của app cũ" in said and "MIGRATE_FILES_VI.md" in said
    assert _healthy() and _pending() == {}
    assert _signs_in(OLD_ADMIN, OLD_PASSWORD) and not _can_sign_in()
    assert _request("/api/v1/auth/refresh", {"refresh_token": token})[0] == 401
    assert _sql("SELECT count(*) FROM students") == "2"
    assert _sql("SELECT sum(amount) FROM incomes WHERE status = 'ACTIVE'") == "250001.0000"
    assert _data()[1] == before[1], "no attached file is deleted"
    filled.way_back = re.search(r"cm.sh restore ([0-9a-f]{8})", said)[1]
    dump = re.search(r"cũng được giữ ở (\S+)", said)[1]
    assert _run("test", "-s", dump).returncode == 0


def test_a_newer_file_replaces_the_first(filled) -> None:
    _sql("INSERT INTO students (student_code, full_name, status) VALUES ('NEW', 'x', 'ACTIVE')")
    said = _import(filled, "second.cmdata")
    assert "File được tạo lúc 09:30 ngày 21/12/2026" in said
    # The sign-in above and the imported rows are not counted.
    assert re.search(r"SẼ MẤT 1 DÒNG .* từ lần nhập trước", said) and "Học sinh: 1" in said
    assert "CŨ HƠN" not in said
    assert _sql("SELECT string_agg(student_code, ' ' ORDER BY student_code) FROM students") == "S1 S2 S3"
    assert _sql("SELECT sum(amount) FROM incomes WHERE status = 'ACTIVE'") == "125007.5000"
    assert _signs_in(OLD_ADMIN, OLD_PASSWORD)
    # The first file again: older than what is there, which is said before the question.
    said = _import(filled, "first.cmdata", ok=False, answer="thoi")
    assert "CŨ HƠN" in said.split(f"Gõ {CONFIRMATION}")[0]


def test_an_old_revision_is_brought_up_to_date(filled) -> None:
    assert "KHỚP" in _import(filled, "older.cmdata")
    assert _healthy() and _signs_in(OLD_ADMIN, OLD_PASSWORD)


def test_the_way_back_leads_to_the_data_before_the_import(filled) -> None:
    filled.cm("restore", filled.way_back, answer="KHOI PHUC\n")
    def tables(data: tuple[str, str]) -> dict[str, str]:
        return dict(re.findall(r"^(\w+)\|(.*?)(?=^\w+\||\Z)", data[0], re.M | re.S))

    now, before = _data(), filled.before
    changed = {name for name, content in tables(now).items() if content != tables(before)[name]}
    assert "students" in tables(now) and tables(now).keys() == tables(before).keys()
    # Only what signing in, after the rows were noted, writes.
    assert changed <= {"users", "auth_sessions", "audit_logs", "auth_sessions_id_seq", "audit_logs_id_seq"}
    assert now[1] == before[1] and _can_sign_in()


@pytest.mark.skipif(not FROM_WINDOWS, reason="needs the files of the Windows tool")
def test_the_files_of_the_real_windows_tool(filled) -> None:
    files = sorted(Path(FROM_WINDOWS).glob("*.cmdata"))
    assert len(files) == 2, "the newest revision and an older one"
    for file in files:
        password = file.with_suffix(".txt").read_text(encoding="utf-8").strip()
        said = _import(filled, str(file.resolve()), password=password)
        assert "KHỚP" in said and _signs_in(OLD_ADMIN, OLD_PASSWORD)
        assert password not in said


def test_no_password_key_or_person_is_readable(filled) -> None:
    secrets = [*PEOPLE, FILE_PASSWORD, FILE_PASSWORD.replace("-", ""), filled.old_key]
    assert not any(secret in filled.said for secret in secrets), "cm.sh showed one"
    patterns = "\n".join(secrets)
    # The database of the server is PostgreSQL's own; dumps of it stay with root.
    found = _run(
        "grep", "-rlaF", "--exclude-dir=postgres", "--exclude-dir=releases", "--exclude=cm-*.dump",
        "-f", "-", str(HOME), "/etc/centermanager.conf",
        "/var/log", check=False, input=patterns,
    ).stdout.split()
    assert found == []
    assert _run("grep", "-c", "import", f"{HOME}/logs/cm.log").stdout.strip() != "0", "it was searched"
    logs = _run("sh", "-c", "for c in $(docker ps -aq); do docker logs $c 2>&1; done").stdout
    assert not any(secret in logs for secret in secrets)
