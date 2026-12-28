"""TECH-114 (b): a transfer file of the old app comes into a new database of the server."""
from __future__ import annotations

import base64
import io
import json
import re
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import psycopg
import pytest
from psycopg import sql
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).parent))
import old_app

from centermanager.core.clock import reset_clock, set_clock, zoned_clock
from centermanager_migrate import import_data
from centermanager_migrate.export import prepare_export
from centermanager_migrate.import_data import LIVE, TARGET, import_main
from centermanager_migrate.old_installation import SyncState
from tests.test_tech_104b_migration_load import _drop_database, _postgres_target

PASSWORD = "ABCD-EFGH-JKLM-NPQR-STUV"


@pytest.fixture(autouse=True)
def center_time():
    set_clock(zoned_clock(ZoneInfo("Asia/Ho_Chi_Minh")))
    yield
    reset_clock()


def make_file(app: Path, target: Path, **details) -> Path:
    return old_app.make_transfer_file(app, target, PASSWORD, **details)


@pytest.fixture(scope="module")
def empty_database():
    """A database as `cm.sh` makes it, the template of all others here."""
    name = "cm_tech114_" + uuid.uuid4().hex[:12]
    with pytest.MonkeyPatch.context() as patch:
        url, admin_dsn = _postgres_target(patch, name)
    yield SimpleNamespace(name=name, url=url, admin_dsn=admin_dsn)
    _drop_database(admin_dsn, name)


@pytest.fixture
def new_database(empty_database):
    made = []

    def make() -> str:
        name = "cm_tech114_" + uuid.uuid4().hex[:12]
        with psycopg.connect(empty_database.admin_dsn, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(empty_database.name)
            ))
        made.append(name)
        return make_url(empty_database.url).set(database=name).render_as_string(hide_password=False)

    yield make
    for name in made:
        _drop_database(empty_database.admin_dsn, name)


class Server:
    """Runs the command as `cm.sh import` does, each time with a new target."""

    def __init__(self, new_database, folder: Path, monkeypatch, capsys) -> None:
        self._new_database, self._folder = new_database, folder
        self._monkeypatch, self._capsys = monkeypatch, capsys
        self.use(new_database())

    def use(self, live: str) -> None:
        self.live = live
        self._monkeypatch.setenv(LIVE, live)

    def run(self, file: Path, *options: str, password: str = PASSWORD, prepare: str = ""):
        target, reports = self._new_database(), self._folder / uuid.uuid4().hex
        work = self._folder / "work"
        reports.mkdir()
        work.mkdir(exist_ok=True)
        if prepare:
            query(target, prepare)
        self._monkeypatch.setenv(TARGET, target)
        self._monkeypatch.setattr("sys.stdin", io.StringIO(password + "\n"))
        before = everything(self.live)
        code = import_main([
            "--file", str(file), "--work", str(work), "--report", str(reports), *options
        ])
        said, errors = self._capsys.readouterr()
        assert everything(self.live) == before, "the database in use is only read"
        assert list(work.iterdir()) == [], "nothing of the data stays"
        files = "".join(path.read_text(encoding="utf-8") for path in reports.iterdir())
        for secret in (*old_app.SECRETS, old_app.KEY.hex(), old_app.ADMIN, password, target, "postgresql:"):
            assert secret not in said + errors + files, secret
        return SimpleNamespace(code=code, said=said, errors=errors, target=target, reports=reports)


@pytest.fixture
def server(new_database, tmp_path, monkeypatch, capsys):
    return Server(new_database, tmp_path, monkeypatch, capsys)


def query(url: str, statement: str):
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            result = connection.execute(text(statement))
            return result.all() if result.returns_rows else None
    finally:
        engine.dispose()


def everything(url: str) -> list:
    return query(url, """
        SELECT table_name, query_to_xml(format('SELECT * FROM %I t ORDER BY t::text', table_name),
            true, true, '')::text
        FROM information_schema.tables WHERE table_schema = 'public' ORDER BY 1""")


def figures(said: str) -> dict[str, tuple[str, str, str]]:
    """The first line with each label."""
    found: dict[str, tuple[str, str, str]] = {}
    for line in said.splitlines():
        if match := re.fullmatch(r"  (\S.*?)  +(\S.*?)  +(\S.*?)  +(\S.*)", line):
            found.setdefault(match[1], match.groups()[1:])
    return found


@pytest.fixture
def app(tmp_path):
    return old_app.make(tmp_path / "old")


@pytest.fixture
def file(app, tmp_path):
    return make_file(app, tmp_path / "data.cmdata")


def test_the_file_of_the_tool_comes_in_with_every_row(app, server, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        "centermanager.database.encryption.unprotect_secret",
        lambda bundle: base64.b64encode(old_app.KEY).decode(),
    )
    prepared = prepare_export(
        app, work_root=tmp_path / "tool", sync_state=lambda *_a, **_k: SyncState(None, None)
    )
    written = prepared.write(tmp_path)
    prepared.discard()
    query(server.live, "INSERT INTO center_settings VALUES "
          "(1, 'Trung tâm', 'Đường 1', '09', 'a@b.vn', 'VND', '2026-2027', now())")

    done = server.run(written.path, password=written.password)

    assert done.code == 0, done.said + done.errors
    assert "KHỚP" in done.said and "Quản trị viên đăng nhập được: 1" in done.said
    found = figures(done.said)
    assert found["Học sinh"] == ("2", "2", "0") and found["Khoản thu"] == ("3", "3", "0")
    assert found["Tổng thu tiền mặt"] == ("250,001", "250,001", "0")
    assert found["Tổng chi ngân hàng"] == ("99,000", "99,000", "0")
    assert (done.reports / "bao-cao.txt").read_text(encoding="utf-8").strip() in done.said
    assert json.loads((done.reports / "reconcile-report.json").read_text())["status"] == "MATCHED"
    assert query(done.target, "SELECT full_name, notes FROM students WHERE student_code = 'S1'") == [
        old_app.SECRETS[:2]]
    # The old app keeps these in no database.
    assert query(done.target, "SELECT center_name FROM center_settings") == [("Trung tâm",)]
    assert "không có dòng nào do người dùng nhập" in done.said


def test_a_file_of_an_older_revision_is_upgraded(tmp_path, server):
    old = old_app.make(tmp_path / "older", old_app.OLDER)
    done = server.run(make_file(old, tmp_path / "old.cmdata", revision=old_app.OLDER))
    assert done.code == 0, done.said + done.errors
    assert figures(done.said)["Học sinh"] == ("2", "2", "0")


def test_opening_only_tells_when_the_file_was_made(file, server):
    done = server.run(file, "--open-only", password="abcd efgh jklm npqr stuv")
    assert (done.code, done.said) == (0, "File được tạo lúc 17:05 ngày 20/12/2026.\n")
    assert query(done.target, "SELECT count(*) FROM students") == [(0,)]


@pytest.mark.parametrize("options", [(), ("--open-only",)])
def test_a_wrong_password_is_told_from_a_bad_file(file, server, options):
    done = server.run(file, *options, password="ABCD-EFGH-JKLM-NPQR-STUW")
    assert (done.code, done.said) == (3, "Mật khẩu không đúng.\n")


@pytest.mark.parametrize("spoil, said", [
    (lambda content: content[:-5000], "chép chưa hết"),
    (lambda content: content[:-5000] + bytes([content[-5000] ^ 1]) + content[-4999:], "bị hỏng"),
    (lambda content: b"PK" + content, "không phải file chuyển dữ liệu"),
    (lambda content: b"", "không phải file chuyển dữ liệu"),
])
def test_a_bad_file_is_refused(file, server, spoil, said):
    file.write_bytes(spoil(file.read_bytes()))
    done = server.run(file, "--open-only")
    assert done.code == 1 and said in done.said


def test_a_file_newer_than_the_server_asks_for_an_update(app, server, tmp_path):
    done = server.run(make_file(app, tmp_path / "x.cmdata", revision="from_the_future"), "--open-only")
    assert done.code == 1 and "nâng cấp máy chủ trước" in done.said


def test_rows_that_the_server_would_refuse_are_named_without_their_values(app, server, tmp_path):
    old_app.change(app, "UPDATE incomes SET student_id = 999 WHERE id = 1")
    done = server.run(make_file(app, tmp_path / "x.cmdata"))
    assert done.code == 1 and "Có 1 chỗ" in done.said
    assert "- incomes (student_id), số 1" in (done.reports / "du-lieu-loi.txt").read_text(encoding="utf-8")
    assert query(done.target, "SELECT count(*) FROM students") == [(0,)]


CHANGE_MONEY = """
    CREATE FUNCTION spoil() RETURNS trigger LANGUAGE plpgsql AS
        $$ BEGIN NEW.amount := NEW.amount + 1; RETURN NEW; END $$;
    CREATE TRIGGER spoil BEFORE INSERT ON incomes FOR EACH ROW EXECUTE FUNCTION spoil();
"""


def test_a_difference_is_shown_and_refused(file, server):
    done = server.run(file, prepare=CHANGE_MONEY)
    assert done.code == 1 and "KHÔNG khớp" in done.said and "LỆCH" in done.said
    assert figures(done.said)["Tổng thu tiền mặt"] == ("250,001", "250,003", "2")
    report = json.loads((done.reports / "reconcile-report.json").read_text())
    assert report["status"] == "MISMATCHED"
    assert "LỆCH" in (done.reports / "bao-cao.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("statement", [
    "UPDATE users SET is_active = 0",
    "UPDATE users SET password_hash = 'x'",
    "UPDATE users SET role_id = NULL",
    "UPDATE roles SET name = 'teacher'; DELETE FROM role_permissions",
    "DELETE FROM users",
])
def test_data_without_an_administrator_is_refused(app, server, tmp_path, statement):
    old_app.change(app, *statement.split(";"))
    done = server.run(make_file(app, tmp_path / "x.cmdata"))
    assert done.code == 1 and "không có quản trị viên nào đăng nhập được" in done.said
    assert "bật lại một tài khoản quản trị" in done.said


def test_a_locked_administrator_can_sign_in_later(app, server, tmp_path):
    old_app.change(app, "UPDATE users SET locked_until = '2099-01-01 00:00:00.000000', login_attempts = 5",
                   "UPDATE roles SET name = 'owner'")
    assert server.run(make_file(app, tmp_path / "x.cmdata")).code == 0


def test_what_people_entered_on_the_server_is_counted(file, server, app, tmp_path):
    # Never imported before: everything there was entered there, except what the server writes.
    query(server.live, """
        INSERT INTO students (student_code, full_name, status) VALUES ('T1', 'x', 'ACTIVE'), ('T2', 'x', 'ACTIVE');
        INSERT INTO classes (name, status) VALUES ('T', 'ACTIVE');
        INSERT INTO audit_logs (action, module, summary, result, created_at) VALUES ('LOGIN', 'auth', 'x', 'success', now())""")
    first = server.run(file)
    assert first.code == 0, first.said + first.errors
    assert "SẼ MẤT 3 DÒNG đã nhập hoặc sửa trên máy chủ:\n  Học sinh: 2; Lớp: 1\n" in first.said

    # The second time only what came after the first import counts, not the imported rows.
    server.use(first.target)
    query(first.target, "UPDATE users SET last_login = now(), updated_at = localtimestamp")
    newer = make_file(app, tmp_path / "newer.cmdata", created_at="2026-12-21T08:00:00+07:00")
    again = server.run(newer)
    assert "không có dòng nào do người dùng nhập từ lần nhập trước" in again.said
    query(first.target, """
        INSERT INTO students (student_code, full_name, status) VALUES ('T3', 'x', 'ACTIVE');
        INSERT INTO finance_attachments (entity_type, entity_id, stored_path, sha256,
            original_filename, mime_type, size_bytes, uploaded_at)
            VALUES ('INCOME', 1, 'x', 'x', 'x', 'x', 1, localtimestamp);
        UPDATE incomes SET note = 'x', updated_at = localtimestamp WHERE id = 1""")
    again = server.run(newer)
    assert "SẼ MẤT 3 DÒNG" in again.said and "Học sinh: 1; Khoản thu: 1; Tài liệu và chứng từ: 1" in again.said
    assert "CŨ HƠN" not in again.said
    server.use(again.target)
    assert "CŨ HƠN file đã nhập lần trước (tạo lúc 08:00 ngày 21/12/2026)" in server.run(file).said


def test_the_database_in_use_is_never_the_target(file, server, monkeypatch):
    monkeypatch.setattr(server, "_new_database", lambda: server.live)
    done = server.run(file)
    assert done.code == 1 and "trùng" in done.said


def test_a_full_disk_and_an_unknown_failure_show_no_detail(file, server, monkeypatch):
    def full(*_arguments):
        raise OSError(28, "No space left on device", "/srv/secret")

    monkeypatch.setattr(import_data, "unpack", full)
    assert "không đủ chỗ" in server.run(file).said

    def unknown(*_arguments):
        raise RuntimeError(old_app.SECRETS[0])

    monkeypatch.setattr(import_data, "unpack", unknown)
    done = server.run(file)
    assert done.code == 1 and "RuntimeError" in done.said and "import_data.py:" in done.errors
