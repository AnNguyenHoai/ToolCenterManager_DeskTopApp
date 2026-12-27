"""Bring a transfer file of the old app into a new database of the server (AD-12).

``cm.sh import`` runs this in a container, first with ``--open-only`` and then without.
The password comes from standard input. The target (``CM_MIGRATE_TARGET_URL``) is a second
database that nobody uses yet; the one in use (``CM_SERVER_DATABASE_URL``) is only read.
Nothing here puts the new data in use: that is the last step of cm.sh.

What is written to standard output is for the person who moves the data, in Vietnamese and
without a value of a row. Exit codes: 0 done, 1 failed, 3 wrong password.
"""
from __future__ import annotations

import errno
import json
import re
import sys
import traceback
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from alembic.script import ScriptDirectory
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from centermanager.core.clock import get_clock
from centermanager.database.base import Base
from centermanager.database.migration import get_alembic_config, upgrade_encrypted_copy_to_head
from centermanager.models import User
from centermanager.security.password import is_bcrypt_hash
from centermanager_migrate.export import describe_problems, open_encrypted
from centermanager_migrate.load import (
    MigrationLoadError,
    _target_engine,
    _target_url,
    load_source_database,
)
from centermanager_migrate.preflight import MigrationArgumentParser, inspect_source_database
from centermanager_migrate.reconcile import (
    WHOLE_CHECK,
    Reconciliation,
    compare_databases,
    write_reconcile_report,
)
from centermanager_migrate.transfer_file import (
    TransferFileError,
    TransferHeader,
    derive_key,
    unpack,
)

TARGET, LIVE = "CM_MIGRATE_TARGET_URL", "CM_SERVER_DATABASE_URL"
WRONG_PASSWORD = 3
REPORT_NAME = "bao-cao.txt"

_KINDS = {
    "Học sinh": ("students",),
    "Phụ huynh": ("parents",),
    "Lớp": ("classes",),
    "Buổi học": ("sessions",),
    "Ghi danh": ("enrollments",),
    "Điểm danh": ("attendances",),
    "Giáo viên": ("teachers",),
    "Nhân viên": ("employees",),
    "Khoản thu": ("incomes",),
    "Khoản chi": ("expenses",),
    "Chuyển ví": ("wallet_transfers",),
    "Điều chỉnh học phí": ("tuition_adjustments",),
    "Chốt kỳ": ("financial_settlements",),
    "Tài liệu và chứng từ": (
        "documents", "teacher_documents", "employee_documents", "finance_attachments",
    ),
    "Tài khoản": ("users",),
}
_OTHER_KINDS = "Các loại khác"
_WALLETS = {"CASH": "tiền mặt", "BANK": "ngân hàng"}
# Written by the server itself, or only links of rows that are counted.
_NOT_ENTERED_BY_PEOPLE = {
    "audit_logs", "timeline_events", "class_timeline_events", "teacher_timeline_events",
    "expense_timeline_events", "recovery_change_outbox", "report_cache", "permissions",
    "role_permissions",
}


class ImportRefused(RuntimeError):
    """Says what is wrong and what to do; safe to display."""


class WrongPassword(ImportRefused):
    pass


# --- The file ---------------------------------------------------------------


def open_transfer(file: Path, database: Path, password: str) -> tuple[TransferHeader, bytes]:
    """The database of the file, still encrypted, and its key."""
    try:
        header = unpack(file, database)
    except TransferFileError as exc:
        raise ImportRefused(str(exc)) from None
    key = derive_key(password, header.salt)
    try:
        open_encrypted(database, key).close()
    except Exception:  # noqa: BLE001 - the content is as it was written, so it is the key
        raise WrongPassword("Mật khẩu không đúng.") from None
    known = ScriptDirectory.from_config(get_alembic_config(database)).walk_revisions()
    if header.revision not in {item.revision for item in known}:
        raise ImportRefused(
            "File này được tạo bằng công cụ mới hơn máy chủ. Hãy nâng cấp máy chủ trước "
            "(git pull, rồi sudo deploy/cm.sh update <bản>), sau đó làm lại."
        )
    return header, key


def _prepare(database: Path, key: bytes, revision: str, reports: Path) -> None:
    try:
        upgrade_encrypted_copy_to_head(database, key)
    except Exception as exc:  # noqa: BLE001 - the text can quote rows
        raise ImportRefused(
            "Không nâng cấp được dữ liệu trong file. "
            f"Hãy báo Developer mã lỗi: {type(exc).__name__}, {revision}."
        ) from None
    preflight = inspect_source_database(database, encryption_key=key)
    if preflight["status"] != "CLEAN":
        _write(reports / "du-lieu-loi.txt", describe_problems(preflight))
        raise ImportRefused(
            f"Có {preflight['blocking_issue_count']} chỗ trong dữ liệu mà máy chủ không nhận "
            "được. Hãy gửi file du-lieu-loi.txt cho Developer; file chỉ có loại và số của bản "
            "ghi, không có tên người."
        )


# --- The database in use ----------------------------------------------------


def _entered_by_people() -> list:
    return [
        table for table in Base.metadata.sorted_tables if table.name not in _NOT_ENTERED_BY_PEOPLE
    ]


@dataclass(frozen=True)
class LastImport:
    """Kept as a comment in the database, so it goes along with a backup of it."""

    imported_at: datetime  # by the clock of the database, like created_at of its rows
    created_at: datetime  # of the file
    last_ids: dict[str, int]  # of the tables whose rows have no created_at

    @classmethod
    def read(cls, connection) -> Optional[LastImport]:
        noted = connection.scalar(text("SELECT obj_description('alembic_version'::regclass)"))
        if noted is None:
            return None
        found = json.loads(noted)
        return cls(
            datetime.fromisoformat(found["imported_at"]),
            datetime.fromisoformat(found["created_at"]), found["last_ids"],
        )

    @staticmethod
    def note(connection, created_at: str) -> None:
        now = connection.scalar(text("SELECT localtimestamp"))
        last_ids = {
            table.name: connection.scalar(select(func.max(table.c.id))) or 0
            for table in _entered_by_people() if "created_at" not in table.c
        }
        noted = json.dumps({
            "imported_at": now.isoformat(), "created_at": created_at, "last_ids": last_ids,
        })
        # COMMENT takes no parameters; format(%L) quotes.
        statement = connection.scalar(
            text("SELECT format('COMMENT ON TABLE alembic_version IS %L', CAST(:noted AS text))"),
            {"noted": noted},
        )
        connection.exec_driver_sql(statement)


def rows_entered_on_server(connection, last: Optional[LastImport]) -> dict[str, int]:
    """By kind, the rows that people added or changed since the last import, if any."""
    found: dict[str, int] = {}
    for table in _entered_by_people():
        query = select(func.count()).select_from(table)
        if last is not None and "created_at" not in table.c:
            query = query.where(table.c.id > last.last_ids.get(table.name, 0))
        elif last is not None:
            changed = table.c.created_at > last.imported_at
            if table.name != "users":  # signing in changes the row of the account
                changed |= table.c.updated_at > last.imported_at
            query = query.where(changed)
        if count := connection.scalar(query):
            kind = _kind_of(table.name)
            found[kind] = found.get(kind, 0) + count
    return {kind: found[kind] for kind in (*_KINDS, _OTHER_KINDS) if kind in found}


def _keep_center_settings(live, target) -> None:
    """The old app keeps them in no database, so the file has none to put in their place."""
    row = live.execute(text("SELECT * FROM center_settings")).mappings().one_or_none()
    if row is not None:
        columns = ", ".join(row)
        values = ", ".join(f":{name}" for name in row)
        target.execute(text(f"INSERT INTO center_settings ({columns}) VALUES ({values})"), dict(row))


# --- The new database -------------------------------------------------------


def administrators_who_can_sign_in(connection) -> int:
    with Session(connection) as session:
        return sum(
            user.is_active
            and (user.is_admin or user.has_permission("user.manage"))
            # What verify_password accepts: bcrypt, or the SHA-256 of an early version.
            and (
                (is_bcrypt_hash(user.password_hash) and len(user.password_hash) == 60)
                or re.fullmatch("[0-9a-f]{64}", user.password_hash or "") is not None
            )
            for user in session.scalars(select(User)).unique()
        )


# --- What the person reads --------------------------------------------------


def _kind_of(table: str) -> str:
    return next((kind for kind, tables in _KINDS.items() if table in tables), _OTHER_KINDS)


def _write(path: Path, content: str) -> None:
    path.write_text(content.rstrip("\n") + "\n", encoding="utf-8")


def _moment(value: datetime) -> str:
    return f"{get_clock().to_local(value):%H:%M ngày %d/%m/%Y}"


def _number(value: Any) -> str:
    if value is None:
        return "chưa có"
    if isinstance(value, Decimal) and value != value.to_integral_value():
        return f"{value:,.4f}".rstrip("0")
    return f"{value:,.0f}"


def _figure(figures: dict[str, Any], check: str, item: str, field: str) -> Any:
    """KeyError if the app could not compute it, which is a mismatch as well."""
    items = figures[check]
    return items[WHOLE_CHECK if WHOLE_CHECK in items else item][field]


class _Lines:
    """Rows with the figure of each side; both come from the same code of the app."""

    def __init__(self, result: Reconciliation) -> None:
        self._sides = (result.source_figures, result.target_figures)
        self.rows: list[tuple[str, ...]] = []

    def title(self, title: str) -> None:
        self.rows.append((title,))

    def add(self, label: str, compute, *, unless_zero: bool = False) -> None:
        found = []
        for figures in self._sides:
            try:
                found.append(compute(figures))
            except KeyError:
                found.append("không tính được")
        old, new = found
        if unless_zero and old == new == 0:
            return
        if isinstance(old, str) or isinstance(new, str) or (old is None) != (new is None):
            difference = "XEM LẠI"
        else:
            difference = _number(0 if old is None else new - old)
        self.rows.append((
            label, *(side if isinstance(side, str) else _number(side) for side in found), difference,
        ))

    def text(self) -> Iterator[str]:
        table = [("", "App cũ", "Máy chủ", "Chênh lệch"), *(row for row in self.rows if len(row) > 1)]
        widths = [max(len(row[column]) for row in table) for column in range(4)]
        for row in (table[0], *self.rows):
            if len(row) == 1:
                yield from ("", row[0])
            else:
                yield "  ".join((
                    f"  {row[0]:<{widths[0]}}", *(f"{row[n]:>{widths[n]}}" for n in (1, 2, 3)),
                ))


def _period_label(period: str) -> str:
    start, end = (date.fromisoformat(part) for part in period.split(".."))
    return f"Kỳ {start:%d/%m/%Y} - {end:%d/%m/%Y}"


def report_for_person(
    result: Reconciliation, header: TransferHeader, administrators: int
) -> str:
    lines = _Lines(result)
    as_of = result.report["as_of"]

    lines.title("SỐ DÒNG")
    tables = result.source_figures["row_count"]
    for kind in (*_KINDS, _OTHER_KINDS):
        names = [name for name in tables if _kind_of(name) == kind]
        lines.add(kind, lambda side, names=names: sum(side["row_count"][name]["rows"] for name in names))
    lines.add("Ghi danh đang học", lambda side: side["enrollment_status"].get("ACTIVE", {"count": 0})["count"])

    def amount(check, item, field):
        return lambda side: _figure(side, check, item, field)

    lines.title("TỔNG TIỀN, MỌI NGÀY (đồng)")
    for wallet, name in _WALLETS.items():
        lines.add(f"Tổng thu {name}", amount("ledger_total", "ALL_DATES", f"income.{wallet}"))
        lines.add(f"Tổng chi {name}", amount("ledger_total", "ALL_DATES", f"expense.{wallet}"))
    lines.add("Tổng công nợ", amount("outstanding_total", "ALL", "debt"))

    periods = [period for period in result.source_figures["wallet_shown"] if period != WHOLE_CHECK]
    current = next(
        (period for period in periods if period.split("..")[0] <= as_of <= period.split("..")[1]), None
    )
    if current is None:
        lines.title("SỐ DƯ VÍ: chưa cấu hình kỳ tài chính cho ngày hôm nay")
    else:
        lines.title(f"SỐ DƯ VÍ, {_period_label(current).lower()} (đồng)")
        for wallet, name in _WALLETS.items():
            lines.add(f"Số dư {name}", amount("wallet_shown", current, wallet))

    for period in reversed(periods):
        lines.title(f"{_period_label(period).upper()} (đồng)")
        before = len(lines.rows)
        for wallet, name in _WALLETS.items():
            for label, field in (
                ("Thu", "realized_income"), ("Chi", "realized_expense"), ("Chuyển vào", "transfer_in"),
            ):
                lines.add(
                    f"{label} {name}", amount("wallet_period", period, f"{wallet}.{field}"),
                    unless_zero=True,
                )
        if len(lines.rows) == before:
            lines.rows.pop()  # nothing happened in it

    count = result.report["mismatch_count"]
    return "\n".join((
        "ĐỐI CHIẾU DỮ LIỆU APP CŨ VÀ MÁY CHỦ",
        f"File tạo lúc {_moment(datetime.fromisoformat(header.created_at))}. "
        f"Đối chiếu lúc {_moment(datetime.fromisoformat(result.report['generated_at']))}.",
        "Kết quả: "
        + ("KHỚP, mọi dòng và mọi số tiền giống nhau." if not count else f"LỆCH {count} chỗ."),
        f"Quản trị viên đăng nhập được: {administrators}",
        *lines.text(),
    ))


def _describe_entered(entered: dict[str, int], last: Optional[LastImport]) -> str:
    since = "" if last is None else f" từ lần nhập trước (lúc {_moment(last.imported_at.replace(tzinfo=timezone.utc))})"
    if not entered:
        return f"Trên máy chủ không có dòng nào do người dùng nhập{since}."
    kinds = "; ".join(f"{kind}: {_number(count)}" for kind, count in entered.items())
    return (
        f"SẼ MẤT {_number(sum(entered.values()))} DÒNG đã nhập hoặc sửa trên máy chủ{since}:\n"
        f"  {kinds}"
    )


# --- Orchestration ----------------------------------------------------------


def import_file(file: Path, work: Path, reports: Path, password: str) -> str:
    """Load and compare; returns what the person has to know before the data is used."""
    if _target_url(TARGET) == _target_url(LIVE):
        raise ImportRefused("Database tạm trùng với database đang dùng. Chưa thay đổi gì.")
    database = work / "transfer.db"
    try:
        header, key = open_transfer(file, database, password)
        _prepare(database, key, header.revision, reports)
        load_source_database(database, target_url_env=TARGET, encryption_key=key)
        result = compare_databases(database, target_url_env=TARGET, encryption_key=key)
    finally:
        database.unlink(missing_ok=True)
    write_reconcile_report(result.report, reports)

    live_engine, target_engine = (_target_engine(_target_url(name)) for name in (LIVE, TARGET))
    try:
        with live_engine.connect() as live, target_engine.begin() as target:
            administrators = administrators_who_can_sign_in(target)
            report = report_for_person(result, header, administrators)
            _write(reports / REPORT_NAME, report)
            if result.report["mismatches"]:
                raise ImportRefused(
                    f"{report}\n\nDữ liệu nhập vào KHÔNG khớp với app cũ, nên không dùng. "
                    "Hãy gửi cả thư mục báo cáo cho Developer; trong đó không có tên người."
                )
            if not administrators:
                raise ImportRefused(
                    f"{report}\n\nTrong dữ liệu này không có quản trị viên nào đăng nhập được, nên "
                    "không dùng: sau khi nhập sẽ không ai quản lý được. Hãy mở app cũ, bật lại một "
                    "tài khoản quản trị, rồi xuất file mới."
                )
            last = LastImport.read(live)
            entered = _describe_entered(rows_entered_on_server(live, last), last)
            _keep_center_settings(live, target)
            LastImport.note(target, header.created_at)
    finally:
        live_engine.dispose()
        target_engine.dispose()
    older = last is not None and datetime.fromisoformat(header.created_at) < last.created_at
    return "\n".join((
        report, "", entered,
        *([f"CHÚ Ý: file này CŨ HƠN file đã nhập lần trước (tạo lúc {_moment(last.created_at)})."]
          if older else []),
    ))


def import_main(argv: list[str] | None = None) -> int:
    parser = MigrationArgumentParser(prog="python -m centermanager_migrate import")
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path, help="an empty folder; what is in it stays encrypted")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--open-only", action="store_true", help="only check the file and the password")
    args = parser.parse_args(argv)
    if not args.open_only and args.report is None:
        parser.error("--report is required")
    password = sys.stdin.readline()
    try:
        if args.open_only:
            database = args.work / "transfer.db"
            try:
                header, _ = open_transfer(args.file, database, password)
            finally:
                database.unlink(missing_ok=True)
            print(f"File được tạo lúc {_moment(datetime.fromisoformat(header.created_at))}.")
        else:
            print(import_file(args.file, args.work, args.report, password))
        return 0
    except ImportRefused as exc:
        print(exc)
        return WRONG_PASSWORD if isinstance(exc, WrongPassword) else 1
    except Exception as exc:  # noqa: BLE001 - only the kind of an error is safe to show
        if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            print("Ổ đĩa không đủ chỗ. Hãy giải phóng thêm chỗ trống rồi làm lại.")
            return 1
        detail = str(exc) if isinstance(exc, MigrationLoadError) else type(exc).__name__
        print(f"Import failed: {detail}", file=sys.stderr)
        for frame in traceback.extract_tb(exc.__traceback__):
            print(f"  {Path(frame.filename).name}:{frame.lineno} {frame.name}", file=sys.stderr)
        print("Không nhập được dữ liệu vào chỗ tạm. Hãy báo Developer mã lỗi: "
              f"{type(exc).__name__}.")
        return 1
