"""Take the data out of the old app, on the Windows computer that can open it (AD-12).

The folder of the app is only read: its database is copied as it is, still encrypted,
and everything else happens to the copy. The copy keeps the key of the old app until the
finished file gets one of its own, so no readable copy is ever on a disk. SQLCipher
keeps its temporary tables in memory, which is checked before anything is read.

``prepare_export`` does all that can fail because of the data, ``PreparedExport.write``
makes the file. Errors are safe to display; they never quote a value, a key or a path.
"""
from __future__ import annotations

import errno
import hashlib
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from alembic.script import ScriptDirectory
from sqlalchemy import func, select

from centermanager.core.private_files import PrivateFiles
from centermanager.database.base import Base
from centermanager.database.encryption import (
    DatabaseKeyStore,
    DatabaseKeyUnavailable,
    apply_sqlcipher_key,
    is_plaintext_sqlite_file,
    load_sqlcipher_driver,
)
from centermanager.database.engine import create_engine_for_path
from centermanager.database.migration import get_alembic_config, upgrade_encrypted_copy_to_head
from centermanager.models import Class, Expense, Income, Student
from centermanager_migrate.load import _sha256
from centermanager_migrate.old_installation import (
    OldInstallation,
    SyncState,
    find_installation,
    is_running,
    read_sync_state,
)
from centermanager_migrate.preflight import inspect_source_database
from centermanager_migrate.transfer_file import (
    SUFFIX,
    derive_key,
    new_password,
    new_salt,
    pack,
    unpack,
)

_RESERVE = 200 * 1024 * 1024
# The app stores these moments in UTC, and the center has one time zone.
_CENTER = timezone(timedelta(hours=7))
# Signing in, or only starting the app, changes these; they say nothing about the data.
_NOT_ENTERED_BY_PEOPLE = {"users", "roles", "permissions", "role_permissions", "report_cache"}


class ExportError(RuntimeError):
    """Says what is wrong and what to do; safe to display."""


class DataNotClean(ExportError):
    """The server would refuse some rows; ``report`` names them by table and id."""

    def __init__(self, preflight: dict[str, Any]) -> None:
        self.report = describe_problems(preflight)
        super().__init__(
            f"Có {preflight['blocking_issue_count']} chỗ trong dữ liệu mà server không nhận được, "
            "nên chưa tạo file. App cũ không bị thay đổi. Hãy gửi báo cáo dưới đây cho Developer; "
            "báo cáo chỉ có loại và số của bản ghi, không có tên người."
        )


_CHANGED = (
    "Dữ liệu của app cũ thay đổi trong lúc đang đọc. Hãy đóng app CenterManager rồi làm lại."
)
_RUNNING = "App CenterManager cũ đang mở. Hãy đóng app rồi làm lại."
_NO_SPACE = "Ổ đĩa không đủ chỗ. Hãy giải phóng thêm chỗ trống rồi làm lại."


# --- Reading the old app ----------------------------------------------------


def open_encrypted(path: Path, key: bytes):
    connection = load_sqlcipher_driver().connect(str(path), isolation_level=None)
    try:
        apply_sqlcipher_key(connection, key)
        connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except Exception:
        connection.close()
        raise
    return connection


def _load_key(installation: OldInstallation) -> bytes:
    if not installation.key_bundle.is_file():
        raise ExportError(
            "Thư mục này không có khóa dữ liệu, nên không mở được. Hãy chọn thư mục của app "
            "đang dùng hằng ngày, không phải bản sao lưu hay bản chép."
        )
    try:
        return DatabaseKeyStore(installation.key_bundle).load()
    except DatabaseKeyUnavailable:
        raise ExportError(
            "Không mở được khóa dữ liệu. Khóa chỉ mở được trên đúng máy tính và đúng tài khoản "
            "Windows vẫn dùng app này. Hãy đăng nhập Windows bằng tài khoản đó rồi làm lại."
        ) from None


def _copy(source: Path, target: Path) -> str:
    digest = hashlib.sha256()
    with open(source, "rb") as stream, open(target, "wb") as output:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
            output.write(block)
    return digest.hexdigest()


def _parts(database: Path) -> list[Path]:
    """The database and what SQLite needs to finish or undo the last change."""
    logs = (database.with_name(database.name + suffix) for suffix in ("-wal", "-journal"))
    return [database, *(path for path in logs if path.is_file() and path.stat().st_size)]


def _require_space(folder: Path, needed: int) -> None:
    if shutil.disk_usage(folder).free < needed + _RESERVE:
        raise ExportError(_NO_SPACE)


def _copy_unchanged(installation: OldInstallation, copy: Path) -> tuple[str, bool]:
    """Returns the hash of the database, and whether a log was beside it."""
    if is_running(installation):
        raise ExportError(_RUNNING)
    database = installation.database
    parts = _parts(database)
    # The copy, its rollback journal while it is upgraded, and the new file.
    _require_space(copy.parent, 4 * sum(path.stat().st_size for path in parts))
    hashes = {
        path: _copy(path, copy.with_name(copy.name + path.name.removeprefix(database.name)))
        for path in parts
    }
    if is_running(installation):
        raise ExportError(_RUNNING)
    if _parts(database) != parts or any(_sha256(path) != found for path, found in hashes.items()):
        raise ExportError(_CHANGED)
    return hashes[database], len(parts) > 1


# --- Preparing the copy -----------------------------------------------------


def _check_copy(copy: Path, key: bytes) -> Optional[str]:
    """Finish the last change, test every page, and return the schema revision."""
    if is_plaintext_sqlite_file(copy):
        raise ExportError(
            "Dữ liệu trong thư mục này không được mã hóa, nên không phải của app đang dùng thật."
        )
    try:
        connection = open_encrypted(copy, key)
    except Exception:  # noqa: BLE001 - driver errors can quote a path
        raise ExportError(
            "Khóa của app không mở được dữ liệu, hoặc file dữ liệu bị hỏng. "
            "Hãy mở thử app cũ; nếu app cũng không mở được thì chọn máy khác."
        ) from None
    try:
        options = {row[0] for row in connection.execute("PRAGMA compile_options")}
        if not options & {"TEMP_STORE=2", "TEMP_STORE=3"}:
            raise ExportError("Bản công cụ này không an toàn để dùng. Hãy tải lại bản phát hành.")
        connection.execute("PRAGMA journal_mode = DELETE").fetchone()
        if (
            connection.execute("PRAGMA cipher_integrity_check").fetchall()
            or connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
        ):
            raise ExportError(
                "File dữ liệu của app cũ bị hỏng. Hãy dùng máy khác có cùng dữ liệu."
            )
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
        if "alembic_version" not in tables:
            return None
        found = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        return found and found[0]
    finally:
        connection.close()


def _upgrade(copy: Path, key: bytes, revision: Optional[str]) -> str:
    scripts = ScriptDirectory.from_config(get_alembic_config(copy))
    if revision is not None and revision not in {item.revision for item in scripts.walk_revisions()}:
        raise ExportError(
            "App cũ trên máy này mới hơn công cụ. Hãy tải công cụ của bản phát hành mới nhất."
        )
    try:
        upgrade_encrypted_copy_to_head(copy, key)
    except Exception as exc:  # noqa: BLE001 - the text can quote rows
        raise ExportError(
            "Không nâng cấp được bản chép của dữ liệu. App cũ không bị thay đổi. "
            f"Hãy báo Developer mã lỗi: {type(exc).__name__}, {revision or 'không có phiên bản'}."
        ) from None
    return scripts.get_current_head()


# --- What the user confirms -------------------------------------------------


@dataclass(frozen=True)
class Count:
    label: str
    current: int
    others: int
    others_label: str


@dataclass(frozen=True)
class Summary:
    counts: tuple[Count, ...]
    newest: Optional[datetime]


def _summary(connection) -> Summary:
    def count(model, label, others_label, *current) -> Count:
        total = connection.scalar(select(func.count()).select_from(model))
        found = connection.scalar(select(func.count()).select_from(model).where(*current))
        return Count(label, found, total - found, others_label)

    moments = [
        connection.scalar(select(func.max(column)))
        for table in Base.metadata.sorted_tables
        if table.name not in _NOT_ENTERED_BY_PEOPLE and "updated_at" in table.c
        for column in (table.c.created_at, table.c.updated_at)
    ]
    newest = max((moment for moment in moments if moment is not None), default=None)
    return Summary(
        counts=(
            count(Student, "Học sinh", "đã lưu trữ",
                  Student.deleted_at.is_(None), Student.status != "ARCHIVED"),
            count(Class, "Lớp", "đã lưu trữ",
                  Class.deleted_at.is_(None), Class.status != "ARCHIVED"),
            count(Income, "Khoản thu", "đã hủy",
                  Income.deleted_at.is_(None), Income.status == Income.STATUS_ACTIVE),
            count(Expense, "Khoản chi", "đã xóa", Expense.deleted_at.is_(None)),
        ),
        newest=newest and newest.replace(tzinfo=timezone.utc).astimezone(_CENTER),
    )


def describe_problems(preflight: dict[str, Any]) -> str:
    lines = [f"Phiên bản dữ liệu: {preflight['source_revision']}", ""]
    for kind, title in (
        ("foreign_key_violations", "Trỏ tới bản ghi không còn"),
        ("unique_violations", "Trùng nhau"),
        ("money_violations", "Số tiền không hợp lệ"),
        ("value_violations", "Giá trị không hợp lệ"),
    ):
        found = preflight[kind]
        if not found:
            continue
        lines.append(f"{title}: {len(found)}")
        for item in found:
            columns = ", ".join(item["columns"]) if "columns" in item else item["column"]
            ids = ", ".join(map(str, item["ids"] if "ids" in item else [item["id"]]))
            reason = f": {item['reason']}" if "reason" in item else ""
            lines.append(f"- {item['table']} ({columns}), số {ids}{reason}")
        lines.append("")
    return "\n".join(lines)


# --- Orchestration ----------------------------------------------------------


def _contents(path: Path, key: bytes) -> dict[str, str]:
    """A fingerprint of every table, to compare two databases without showing a value."""
    connection = open_encrypted(path, key)
    try:
        found = {}
        tables = connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for name, sql in tables:
            digest = hashlib.sha256(sql.encode("utf-8"))
            quoted = name.replace('"', '""')
            for row in connection.execute(f'SELECT * FROM "{quoted}" ORDER BY rowid'):
                digest.update(repr(row).encode("utf-8"))
            found[name] = digest.hexdigest()
        return found
    finally:
        connection.close()


@dataclass
class WrittenExport:
    path: Path
    password: str


class PreparedExport:
    """An upgraded, checked copy that waits for the user to say it is the right data."""

    def __init__(
        self, installation: OldInstallation, files: PrivateFiles, copy: Path, key: bytes,
        revision: str, summary: Summary, sync: SyncState,
    ) -> None:
        self.installation, self.summary, self.sync = installation, summary, sync
        self._files, self._copy, self._key, self._revision = files, copy, key, revision

    def write(self, folder: Path) -> WrittenExport:
        """Make the file and read it again before its password is shown."""
        folder = Path(folder).expanduser()
        if not folder.is_dir():
            raise ExportError("Không có thư mục này. Hãy chọn nơi lưu khác.")
        if self.installation.holds(folder):
            raise ExportError("Hãy chọn nơi lưu ở ngoài thư mục của app cũ.")
        now = datetime.now(_CENTER)
        target = folder / f"CenterManager-{now:%Y%m%d-%H%M%S}{SUFFIX}"
        password, salt = new_password(), new_salt()
        key = derive_key(password, salt)
        encrypted = self._files.new_path("transfer.db")
        again = self._files.new_path("again.db")
        written = False
        try:
            _require_space(folder, self._copy.stat().st_size)
            self._encrypt(encrypted, key)
            pack(
                encrypted, target, salt=salt, revision=self._revision,
                created_at=now.isoformat(timespec="seconds"),
            )
            header = unpack(target, again)
            if _contents(again, derive_key(password, header.salt)) != _contents(self._copy, self._key):
                raise ValueError("the file differs from the copy")
            written = True
        except ExportError:
            raise
        except Exception:  # noqa: BLE001 - errors can quote a path
            raise ExportError(
                "Không ghi được file, hoặc file ghi ra bị sai. Hãy kiểm tra ổ đĩa hay USB, "
                "chọn nơi lưu khác rồi làm lại."
            ) from None
        finally:
            encrypted.unlink(missing_ok=True)
            again.unlink(missing_ok=True)
            if not written:
                target.unlink(missing_ok=True)
        return WrittenExport(target, password)

    def _encrypt(self, target: Path, key: bytes) -> None:
        connection = open_encrypted(self._copy, self._key)
        try:
            connection.execute("ATTACH DATABASE ? AS transfer KEY ?", (str(target), f"x'{key.hex()}'"))
            # Rows only: what was deleted in the old app stays behind.
            connection.execute("SELECT sqlcipher_export('transfer')").fetchone()
            connection.execute("DETACH DATABASE transfer")
        finally:
            connection.close()

    def discard(self) -> None:
        self._files.close()


def prepare_export(
    folder: Path,
    *,
    work_root: Optional[Path] = None,
    sync_state: Callable[..., SyncState] = read_sync_state,
) -> PreparedExport:
    """Copy the data of the app in ``folder``, bring it up to date and check it.

    Starting removes what an earlier, interrupted run has left in the work folder.
    """
    installation = find_installation(folder)
    if installation is None:
        raise ExportError(
            "Không thấy dữ liệu của app cũ trong thư mục này. Hãy chọn thư mục có file "
            "CenterManager.exe và thư mục runtime."
        )
    files = PrivateFiles(work_root)
    try:
        key = _load_key(installation)
        copy = files.new_path("center.db")
        database_sha256, pending_log = _copy_unchanged(installation, copy)
        revision = _upgrade(copy, key, _check_copy(copy, key))
        preflight = inspect_source_database(copy, encryption_key=key)
        if preflight["status"] != "CLEAN":
            raise DataNotClean(preflight)
        engine = create_engine_for_path(copy, encrypted=True, encryption_key=key, readonly=True)
        try:
            with engine.connect() as connection:
                summary = _summary(connection)
        finally:
            engine.dispose()
        sync = sync_state(
            installation, key, database_sha256=database_sha256, pending_log=pending_log
        )
        return PreparedExport(installation, files, copy, key, revision, summary, sync)
    except ExportError:
        files.close()
        raise
    except Exception as exc:  # noqa: BLE001 - errors can quote a path or a row
        files.close()
        if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            raise ExportError(_NO_SPACE) from None
        raise ExportError(
            "Không đọc được dữ liệu của app cũ. App cũ không bị thay đổi. "
            f"Hãy báo Developer mã lỗi: {type(exc).__name__}."
        ) from None
