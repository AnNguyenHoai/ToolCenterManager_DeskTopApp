"""TECH-114 (a): taking the data out of the old app, only by reading it."""
from __future__ import annotations

import base64
import errno
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import old_app

from centermanager.database.engine import create_engine_for_path
from centermanager.database.migration import get_head_revision, upgrade_encrypted_copy_to_head
from centermanager_migrate import export, old_installation, transfer_file
from centermanager_migrate.export import DataNotClean, ExportError, prepare_export
from centermanager_migrate.old_installation import OldInstallation, SyncState, read_sync_state
from centermanager_migrate.preflight import inspect_source_database

NOT_KNOWN = SyncState(None, None)


@pytest.fixture(autouse=True)
def windows_opens_the_key(monkeypatch):
    # DPAPI itself is used by the check of the real EXE on Windows.
    monkeypatch.setattr(
        "centermanager.database.encryption.unprotect_secret",
        lambda bundle: base64.b64encode(old_app.KEY).decode(),
    )


@pytest.fixture
def app(tmp_path):
    return old_app.make(tmp_path / "Trung tâm cũ")


@pytest.fixture
def work(tmp_path):
    return tmp_path / "work"


@pytest.fixture
def usb(tmp_path):
    folder = tmp_path / "usb"
    folder.mkdir()
    return folder


@pytest.fixture
def prepare(work):
    def run(folder, **options):
        options.setdefault("sync_state", lambda *_args, **_kwargs: NOT_KNOWN)
        return prepare_export(folder, work_root=work, **options)
    return run


def files_in(folder: Path) -> list[Path]:
    return [path for path in folder.rglob("*") if path.is_file()]


def change(app: Path, *statements) -> None:
    connection = export.open_encrypted(app / "runtime" / "Database" / "center.db", old_app.KEY)
    connection.execute("PRAGMA foreign_keys = OFF")
    for statement in statements:
        connection.execute(statement)
    connection.close()


def open_file(path: Path, password: str, target: Path):
    header = transfer_file.unpack(path, target)
    return header, transfer_file.derive_key(password, header.salt)


@pytest.mark.parametrize("chosen", [".", "runtime"])
def test_the_file_holds_all_rows_and_the_old_app_is_untouched(app, prepare, work, usb, tmp_path, chosen):
    before = old_app.snapshot(app)
    prepared = prepare(app / chosen)

    counts = {item.label: (item.current, item.others) for item in prepared.summary.counts}
    assert counts == {"Học sinh": (1, 1), "Lớp": (1, 0), "Khoản thu": (2, 1), "Khoản chi": (1, 0)}
    assert f"{prepared.summary.newest:%H:%M %d/%m/%Y}" == "10:15 20/12/2026"

    written = prepared.write(usb)
    prepared.discard()

    assert old_app.snapshot(app) == before
    assert files_in(work) == []
    assert files_in(usb) == [written.path]
    header, key = open_file(written.path, written.password, tmp_path / "moved.db")
    assert header.revision == get_head_revision(tmp_path / "moved.db")
    assert export._contents(tmp_path / "moved.db", key) == export._contents(
        app / "runtime" / "Database" / "center.db", old_app.KEY
    )
    # What the server does next accepts it.
    assert inspect_source_database(tmp_path / "moved.db", encryption_key=key)["status"] == "CLEAN"


def test_an_older_database_is_brought_up_to_date_in_the_copy_only(tmp_path, prepare, usb):
    app = old_app.make(tmp_path / "old", old_app.OLDER)
    before = old_app.snapshot(app)
    since = datetime.now(timezone.utc)
    written = prepare(app).write(usb)
    assert old_app.snapshot(app) == before
    header, key = open_file(written.path, written.password, tmp_path / "moved.db")
    assert header.revision == get_head_revision(tmp_path / "moved.db") != old_app.OLDER
    report = inspect_source_database(tmp_path / "moved.db", encryption_key=key)
    assert report["status"] == "CLEAN"
    assert report["table_row_counts"]["students"] == report["table_row_counts"]["incomes"] == 2
    # The same as if the app had upgraded its own database.
    database = app / "runtime" / "Database" / "center.db"
    upgrade_encrypted_copy_to_head(database, old_app.KEY)
    assert old_app.contents(tmp_path / "moved.db", key, upgraded_since=since) == old_app.contents(
        database, old_app.KEY, upgraded_since=since
    )


def test_a_change_that_is_still_in_the_log_is_taken_along(app, tmp_path, prepare, usb):
    database = app / "runtime" / "Database" / "center.db"
    engine = create_engine_for_path(database, encrypted=True, encryption_key=old_app.KEY)
    with engine.connect() as open_connection:
        open_connection.exec_driver_sql("UPDATE classes SET name = 'Tu nhat ky'")
        open_connection.commit()
        # A computer that lost its power: the log stays beside the database.
        crashed = tmp_path / "crashed"
        for path in files_in(app):
            target = crashed / path.relative_to(app)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    engine.dispose()
    assert (crashed / "runtime" / "Database" / "center.db-wal").stat().st_size
    before = old_app.snapshot(crashed)
    seen = {}

    def sync(*_args, **state):
        seen.update(state)
        return NOT_KNOWN

    written = prepare(crashed, sync_state=sync).write(usb)
    assert seen["pending_log"] is True
    assert old_app.snapshot(crashed) == before
    _, key = open_file(written.path, written.password, tmp_path / "moved.db")
    connection = export.open_encrypted(tmp_path / "moved.db", key)
    assert connection.execute("SELECT name FROM classes").fetchall() == [("Tu nhat ky",)]
    connection.close()


def refused(prepare, app, work, words: str) -> ExportError:
    before = old_app.snapshot(app)
    with pytest.raises(ExportError, match=words) as caught:
        prepare(app)
    assert old_app.snapshot(app) == before
    assert files_in(work) == [] if work.exists() else True
    shown = str(caught.value) + getattr(caught.value, "report", "")
    assert caught.value.__cause__ is None
    for secret in (*old_app.SECRETS, old_app.KEY.hex(), str(app)):
        assert secret not in shown
    return caught.value


def test_a_lock_left_by_a_crash_is_no_open_app(app, prepare):
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    (app / "runtime" / old_installation.INSTANCE_LOCK).write_text(f"{ended.pid}\nCenterManager\npc\n")
    prepare(app).discard()


def test_an_app_that_starts_or_saves_meanwhile_is_noticed(app, prepare, work, monkeypatch):
    answers = iter([False, True])
    monkeypatch.setattr(export, "is_running", lambda _app: next(answers))
    refused(prepare, app, work, "đang mở")

    monkeypatch.setattr(export, "is_running", lambda _app: False)
    copy = export._copy

    def copy_while_someone_saves(source, target):
        found = copy(source, target)
        change(app, "UPDATE classes SET name = 'x'")
        return found

    monkeypatch.setattr(export, "_copy", copy_while_someone_saves)
    with pytest.raises(ExportError, match="thay đổi trong lúc"):
        prepare(app)
    assert files_in(work) == []


def test_what_is_wrong_with_the_folder_or_the_key_is_said(app, prepare, work, tmp_path, monkeypatch):
    with pytest.raises(ExportError, match="Không thấy dữ liệu"):
        prepare(tmp_path)

    monkeypatch.setattr("centermanager.database.encryption.unprotect_secret", _other_account)
    refused(prepare, app, work, "đúng tài khoản")

    monkeypatch.setattr(
        "centermanager.database.encryption.unprotect_secret",
        lambda _: base64.b64encode(b"x" * 32).decode(),
    )
    refused(prepare, app, work, "Khóa của app không mở được")

    (app / "runtime" / "Config" / "database_key.dpapi").unlink()
    refused(prepare, app, work, "không có khóa dữ liệu")


def _other_account(_bundle):
    raise ValueError("DPAPI could not decrypt this secret")


def test_a_damaged_page_is_found(app, prepare, work):
    database = app / "runtime" / "Database" / "center.db"
    content = bytearray(database.read_bytes())
    content[len(content) // 2] ^= 1
    database.write_bytes(content)
    refused(prepare, app, work, "bị hỏng")


def test_data_of_a_newer_app_is_refused(app, prepare, work):
    change(app, "UPDATE alembic_version SET version_num = '9z99'")
    refused(prepare, app, work, "mới hơn công cụ")


def test_rows_that_the_server_would_refuse_stop_it_with_table_and_id_only(app, prepare, work):
    change(
        app, "UPDATE incomes SET student_id = 777 WHERE id = 1",
        "UPDATE incomes SET amount = 'Nguyen Van Mau' WHERE id = 3",
    )
    error = refused(prepare, app, work, "2 chỗ")
    assert isinstance(error, DataNotClean)
    assert "- incomes (amount), số 3: NOT_DECIMAL" in error.report
    assert "Trỏ tới bản ghi không còn: 1" in error.report


def test_too_little_space_is_said_before_and_during_the_work(app, prepare, work, monkeypatch):
    usage = namedtuple("usage", "free")
    with monkeypatch.context() as patch:
        patch.setattr(export.shutil, "disk_usage", lambda _: usage(1000))
        refused(prepare, app, work, "không đủ chỗ")

    def full(*_):
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(export, "_copy", full)
    refused(prepare, app, work, "không đủ chỗ")


@pytest.mark.parametrize("fault", ["write", "read back"])
def test_a_file_that_was_not_written_well_does_not_stay(app, prepare, usb, monkeypatch, fault):
    prepared = prepare(app)
    with monkeypatch.context() as patch:
        if fault == "write":
            patch.setattr(transfer_file.os, "fsync", _broken_disk)
        else:
            patch.setattr(export, "_contents", lambda path, _key: path)
        with pytest.raises(ExportError, match="Không ghi được file"):
            prepared.write(usb)
    assert files_in(usb) == []
    # The user puts in another USB drive and goes on without reading everything again.
    assert prepared.write(usb).path.is_file()


def _broken_disk(_):
    raise OSError(errno.EIO, "USB gone")


@pytest.mark.parametrize("inside", [".", "runtime/Export"])
def test_the_file_is_never_put_into_the_old_app(app, prepare, inside):
    (app / inside).mkdir(exist_ok=True)
    before = old_app.snapshot(app)
    with pytest.raises(ExportError, match="ngoài thư mục của app cũ"):
        prepare(app).write(app / inside)
    assert old_app.snapshot(app) == before


def assert_nothing_readable(folder: Path, *more: str) -> int:
    # Windows lets nobody read the lock file of a running tool, which is always empty.
    paths = [path for path in files_in(folder) if path.stat().st_size]
    for path in paths:
        content = path.read_bytes()
        assert b"SQLite format 3" not in content, path
        for secret in (*old_app.SECRETS, old_app.KEY.hex(), *more):
            for encoded in (secret.encode(), secret.encode("utf-16-le")):
                assert encoded not in content, path
        assert old_app.KEY not in content
    return len(paths)


def test_neither_the_file_nor_a_log_shows_a_password_a_key_or_a_person(app, prepare, usb, work, caplog, capfd):
    caplog.set_level("DEBUG")
    prepared = prepare(app)
    assert assert_nothing_readable(work)  # the copy
    written = prepared.write(usb)
    assert re.fullmatch(r"([A-HJ-NP-Z2-9]{4}-){4}[A-HJ-NP-Z2-9]{4}", written.password)
    plain = written.password.replace("-", "")
    assert assert_nothing_readable(usb, written.password, plain) == 1
    output = capfd.readouterr()
    for secret in (*old_app.SECRETS, old_app.KEY.hex(), written.password, plain):
        assert secret not in caplog.text + output.out + output.err
    assert transfer_file.new_password() != transfer_file.new_password()


STAGES = ["_copy_unchanged", "_check_copy", "_upgrade", "_summary", "pack", "unpack"]


@pytest.mark.skipif(os.name == "nt", reason="the EXE is ended like this in the check on Windows")
@pytest.mark.parametrize("stage", STAGES)
def test_ended_at_any_stage_it_leaves_nothing_readable_and_the_next_run_cleans_up(
    app, prepare, work, usb, tmp_path, stage
):
    before = old_app.snapshot(app)
    script = tmp_path / "run.py"
    script.write_text(f"""
import base64, sys, time
sys.path[:0] = [{str(old_app.ROOT / 'src')!r}]
from pathlib import Path
from centermanager.database import encryption
from centermanager_migrate import export
encryption.unprotect_secret = lambda _: {base64.b64encode(old_app.KEY).decode()!r}
original = export.{stage}
def stop(*args, **kwargs):
    result = original(*args, **kwargs)
    print("reached", flush=True)
    time.sleep(60)
export.{stage} = stop
export.prepare_export(Path({str(app)!r}), work_root=Path({str(work)!r})).write(Path({str(usb)!r}))
""", encoding="utf-8")
    process = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True)
    assert process.stdout.readline() == "reached\n"
    process.send_signal(signal.SIGKILL)
    process.wait()

    assert old_app.snapshot(app) == before
    assert assert_nothing_readable(work) > 0
    assert_nothing_readable(usb)
    prepare(app).discard()
    assert files_in(work) == []


# ----- The format of the file -----


@pytest.fixture
def written(app, prepare, usb):
    return prepare(app).write(usb)


def test_a_wrong_password_is_told_from_a_damaged_file(written, tmp_path):
    header, _ = open_file(written.path, written.password, tmp_path / "1.db")
    typed = written.password.lower().replace("-", " ")
    export.open_encrypted(tmp_path / "1.db", transfer_file.derive_key(typed, header.salt)).close()
    with pytest.raises(Exception, match="not a database"):
        export.open_encrypted(tmp_path / "1.db", transfer_file.derive_key("AAAA", header.salt))

    content = written.path.read_bytes()
    middle = len(content) // 2
    for number, damaged in enumerate((
        content[:-1], content[:middle], content[:40], content + b"x",
        content[:middle] + bytes([content[middle] ^ 1]) + content[middle + 1:],
    )):
        written.path.write_bytes(damaged)
        target = tmp_path / f"damaged{number}.db"
        with pytest.raises(transfer_file.TransferFileError, match="chép chưa hết"):
            transfer_file.unpack(written.path, target)
        assert not target.exists()
    written.path.write_bytes(b"PK\x03\x04 something else")
    with pytest.raises(transfer_file.TransferFileError, match="không phải file"):
        transfer_file.unpack(written.path, tmp_path / "other.db")


# ----- Is this the newest data? -----

LOCAL, OTHER = "a" * 40, "b" * 40
DATABASE = hashlib.sha256(b"database").hexdigest()


@pytest.fixture
def installation(tmp_path):
    runtime = tmp_path / "app" / "runtime"
    (runtime / "repository" / ".git" / "refs" / "heads").mkdir(parents=True)
    (runtime / "repository" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (runtime / "repository" / ".git" / "refs" / "heads" / "main").write_text(LOCAL + "\n")
    (runtime / "repository" / "database").mkdir()
    (runtime / "repository" / "database" / "center.db").write_bytes(b"other content")
    (runtime / "Config").mkdir()
    return OldInstallation(runtime)


def state(installation, *, sha=DATABASE, pending=False, remote=LOCAL):
    return read_sync_state(
        installation, old_app.KEY, database_sha256=sha, pending_log=pending,
        remote_commit=lambda _: remote,
    )


def journal(installation, **content):
    folder = installation.runtime.with_name("runtime.write-recovery")
    folder.mkdir(exist_ok=True)
    (folder / "journal.json").write_text(json.dumps(content))


def test_changes_that_did_not_reach_github_are_reported(installation):
    assert state(installation).unsynced is True  # differs from the repository
    assert state(installation, pending=True).unsynced is True
    (installation.repository / "database" / "center.db").write_bytes(b"database")
    assert state(installation).unsynced is False
    assert state(installation, pending=True).unsynced is True
    for status in ("PREPARING", "OPEN", "PUBLISHING", "POST_PUBLISH_PENDING"):
        journal(installation, status=status)
        assert state(installation).unsynced is True
    journal(installation, status="CLEAN", mutation_authority_lost=True)
    assert state(installation).unsynced is True
    (installation.repository / "database" / "center.db").write_bytes(b"other content")
    journal(installation, status="CLEAN", published_runtime_sha256=DATABASE)
    assert state(installation).unsynced is False
    journal(installation, status="CANCELLED", published_runtime_sha256=DATABASE)
    assert state(installation).unsynced is True
    (installation.repository / "database" / "center.db").unlink()
    assert state(installation).unsynced is None


def test_the_receipt_of_the_app_is_believed_only_with_its_signature(installation, temp_runtime, monkeypatch):
    # Written by the app itself, so that the two cannot drift apart.
    from centermanager.platform.sync import offline_main_receipt

    database = installation.database
    database.parent.mkdir()
    database.write_bytes(b"database")

    class Provider:
        get_local_main_commit = observe_remote_main_commit = lambda self: LOCAL

    Paths = namedtuple("Paths", "runtime_root database_dir")
    monkeypatch.setattr(offline_main_receipt, "_secret", lambda: old_app.KEY)
    offline_main_receipt.record_authenticated_main(
        Provider(), Paths(installation.runtime, database.parent)
    )
    assert state(installation).unsynced is False
    receipt = installation.runtime.with_name("runtime.accepted-main") / "read-cache.json"
    receipt.write_text(receipt.read_text().replace(LOCAL, OTHER))
    assert state(installation).unsynced is True


def test_another_version_on_github_is_reported(installation):
    assert state(installation).behind is False
    assert state(installation, remote=OTHER).behind is True
    assert state(installation, remote=None).behind is None
    git = installation.repository / ".git"
    (git / "refs" / "heads" / "main").unlink()
    (git / "packed-refs").write_text(f"# pack-refs\n{OTHER} refs/heads/lock-main\n{LOCAL} refs/heads/main\n")
    assert state(installation).behind is False
    (git / "packed-refs").unlink()
    assert state(installation).behind is None


def test_github_is_asked_with_the_token_only_at_its_own_address(installation, monkeypatch):
    config = installation.runtime / "Config" / "config.json"
    asked = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self, _limit):
            return (
                b"001e# service=git-upload-pack\n0000"
                b"0059" + OTHER.encode() + b" HEAD\0symref=HEAD:refs/heads/main\n"
                b"0042" + OTHER.encode() + b" refs/heads/main-old\n"
                b"003d" + LOCAL.encode() + b" refs/heads/main\n0000"
            )

    def urlopen(request, timeout):
        asked.append(request)
        return Answer()

    monkeypatch.setattr(old_installation.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(old_installation, "unprotect_secret", lambda bundle: "secret-token")
    git = {"repository_url": "https://github.com/center/data", "username": "u", "token_secret": "x"}
    config.write_text(json.dumps({"git": git}))
    assert old_installation._remote_commit(installation) == LOCAL
    assert asked[0].full_url == "https://github.com/center/data/info/refs?service=git-upload-pack"
    assert "Authorization" not in asked[0].headers  # these are sent on after a redirection
    assert asked[0].unredirected_hdrs["Authorization"] == "Basic " + base64.b64encode(b"u:secret-token").decode()

    # Without a usable setting nobody is asked, and nothing is claimed.
    for wrong in ({}, {"git": []}, {"git": {**git, "repository_url": "http://github.com/center/data"}}):
        config.write_text(json.dumps(wrong))
        assert old_installation._remote_commit(installation) is None
    assert len(asked) == 1
    config.write_text(json.dumps({"git": git}))
    monkeypatch.setattr(old_installation, "unprotect_secret", _other_account)
    assert old_installation._remote_commit(installation) is None


# ----- What is packed into the EXE -----


def test_the_exe_brings_the_migrations_and_no_data():
    from scripts.verify_server_release import verify_export_tool

    good = ["alembic.ini", "migrations\\env.py", "migrations\\versions\\1.py", "certifi/cacert.pem",
            *(f"centermanager/ui/assets/{name}" for name in (
                "logo-antechkids.png", "logo-mark.png", "app-icon.ico"))]

    def verify(names):
        verify_export_tool(Path("x.exe"), ["1.py"], names=lambda _: names)

    verify(good)
    for name in (*good[:3], *good[4:]):
        with pytest.raises(RuntimeError, match="missing"):
            verify([other for other in good if other != name])
    for extra in ("runtime/Config/config.json", "center.db", "migrations/key.dpapi", "git/cmd/git.exe"):
        with pytest.raises(RuntimeError, match="Forbidden"):
            verify([*good, extra])
