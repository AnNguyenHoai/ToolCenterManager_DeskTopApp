"""Bring the file of the export tool into a new database of the server (AD-12, #134).

``cm.sh import`` runs three commands, each in a container of the server, because it works
in between; they share one folder:

``unpack``  takes the still encrypted database out of the file
``open``    opens it with the transfer password, brings it up to date and checks it
``load``    loads it into the new, empty database, compares both and writes the report

The password comes on standard input only. What is printed there is for the person who
runs ``cm.sh``, in Vietnamese and without a value of a row; standard error goes to the log.
The database in use is only read. On the disk the data stay encrypted all the time.

Exit codes: 0 done, 1 not possible, 2 both sides differ, 3 wrong password.
"""
from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from alembic.script import ScriptDirectory
from sqlalchemy import func, or_, select, text

from centermanager.database.base import Base
from centermanager.database.encryption import apply_sqlcipher_key, load_sqlcipher_driver
from centermanager.database.migration import get_alembic_config, upgrade_encrypted_copy_to_head
from centermanager.models import Role, User
from centermanager.security.password import is_bcrypt_hash
from centermanager_migrate.load import (
    SKIPPED_TABLES,
    MigrationLoadError,
    _source_engine,
    _target_engine,
    _target_url,
    load_source_database,
)
from centermanager_migrate.preflight import (
    MigrationArgumentParser,
    inspect_source_database,
    write_report,
)
from centermanager_migrate.reconcile import Figures, reconcile_databases, write_reconcile_report
from centermanager_migrate.transfer_file import (
    TransferFileError,
    TransferHeader,
    derive_key,
    read_header,
    unpack,
)

FILE, DATABASE, REPORTS = "data.cmdata", "center.db", "reports"
PAGE = "doi-chieu.txt"
LIVE_URL_ENV, NEW_URL_ENV = "CM_SERVER_DATABASE_URL", "CM_MIGRATE_TARGET_URL"

_DAMAGED = "File chuyển dữ liệu bị hỏng hoặc chép chưa hết. Hãy chép lại từ bản gốc."
_CALL_DEVELOPER = "Hãy gửi báo cáo cho Developer; báo cáo chỉ có loại và số của bản ghi, không có tên người."

_KINDS = {
    "students": "Học sinh", "parents": "Phụ huynh", "classes": "Lớp",
    "enrollments": "Ghi danh", "sessions": "Buổi học", "attendances": "Điểm danh",
    "assessments": "Nhận xét", "incomes": "Khoản thu", "expenses": "Khoản chi",
    "wallet_transfers": "Chuyển giữa hai ví", "tuition_adjustments": "Điều chỉnh học phí",
    "financial_settlements": "Kỳ tài chính đã chốt hoặc đang chốt",
    "teachers": "Giáo viên", "employees": "Nhân viên", "users": "Tài khoản",
    **dict.fromkeys(
        ("attachments", "documents", "teacher_documents", "employee_documents",
         "finance_attachments"),
        "Tài liệu và chứng từ",
    ),
}
_OTHER_KINDS = "Các loại khác"
# Written by the app itself; nobody would miss them.
_NOT_ENTERED_BY_PEOPLE = SKIPPED_TABLES | {"audit_logs", "report_cache"}


class ImportFileError(RuntimeError):
    """Says what is wrong and what to do; safe to display."""


class WrongPassword(ImportFileError):
    pass


class DifferentData(ImportFileError):
    pass


# --- The file ---------------------------------------------------------------


def _made_at(header: TransferHeader) -> datetime:
    try:
        made = datetime.fromisoformat(header.created_at)
    except ValueError:
        made = None
    if made is None or made.tzinfo is None:
        raise ImportFileError(_DAMAGED)
    return made


def _at(moment: datetime) -> str:
    return f"{moment.astimezone():%H:%M ngày %d/%m/%Y}"


def unpack_file(work: Path) -> None:
    header = unpack(work / FILE, work / DATABASE)
    print(f"  File được tạo lúc {_at(_made_at(header))}.")
    scripts = ScriptDirectory.from_config(get_alembic_config(work / DATABASE))
    if header.revision not in {item.revision for item in scripts.walk_revisions()}:
        raise ImportFileError(
            "File này do công cụ mới hơn server tạo ra. Hãy nâng cấp server trước "
            "(sudo deploy/cm.sh update ...), rồi nhập lại."
        )


def _check_key(database: Path, key: bytes) -> None:
    driver = load_sqlcipher_driver()
    connection = driver.connect(str(database), isolation_level=None)
    try:
        apply_sqlcipher_key(connection, key)
        try:
            connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except driver.DatabaseError:
            # The hash of the file was right, so it is not a damaged file.
            raise WrongPassword("Mật khẩu không đúng với file này.") from None
        options = {row[0] for row in connection.execute("PRAGMA compile_options")}
        if not options & {"TEMP_STORE=2", "TEMP_STORE=3"}:
            raise ImportFileError("SQLCipher của bản server này có thể ghi file tạm không mã hóa.")
        if connection.execute("PRAGMA cipher_integrity_check").fetchall():
            raise ImportFileError(_DAMAGED)
    finally:
        connection.close()


def _can_sign_in(password_hash: str) -> bool:
    # As verify_password takes it: bcrypt, or the SHA-256 of early versions.
    return is_bcrypt_hash(password_hash) or bool(re.fullmatch(r"[0-9a-f]{64}", password_hash or ""))


def _require_administrator(database: Path, key: bytes) -> None:
    engine = _source_engine(database, plain=False, encryption_key=key)
    try:
        with engine.connect() as connection:
            hashes = connection.scalars(
                select(User.password_hash).join(Role, User.role_id == Role.id)
                .where(Role.name == "admin", User.is_active.is_(True))
            ).all()
    finally:
        engine.dispose()
    if not any(map(_can_sign_in, hashes)):
        raise ImportFileError(
            "Trong file không có tài khoản quản trị (Admin) nào đăng nhập được, nên sau khi "
            "nhập sẽ không ai quản lý được server. Hãy mở app cũ, bật lại hoặc tạo một tài "
            "khoản Admin, rồi xuất file mới."
        )


def open_file(work: Path, password: str) -> None:
    database = work / DATABASE
    key = derive_key(password, read_header(work / FILE).salt)
    _check_key(database, key)
    try:
        upgrade_encrypted_copy_to_head(database, key)
    except Exception as exc:  # noqa: BLE001 - the text can quote rows
        raise ImportFileError(
            "Không nâng dữ liệu trong file lên phiên bản của server được. "
            f"Hãy báo Developer mã lỗi: {type(exc).__name__}."
        ) from None
    found = inspect_source_database(database, encryption_key=key)
    if found["status"] != "CLEAN":
        write_report(found, work / REPORTS)
        raise ImportFileError(
            f"Có {found['blocking_issue_count']} chỗ trong dữ liệu mà server không nhận được. "
            + _CALL_DEVELOPER
        )
    _require_administrator(database, key)


# --- What the database in use would lose ------------------------------------


def _last_import(connection) -> Any:
    return connection.execute(text(
        "SELECT file_made_at, imported_at FROM data_imports ORDER BY id DESC LIMIT 1"
    )).one_or_none()


def _entered_since(connection, table, since: datetime | None) -> int:
    statement = select(func.count()).select_from(table)
    if since is not None:
        # Rows keep UTC, except the vouchers, which have the time of the center.
        moment = since.astimezone(None if table.name == "finance_attachments" else timezone.utc)
        columns = ("created_at", "updated_at", "uploaded_at", "deleted_at")
        if table.name == "users":
            columns = ("created_at",)  # signing in changes the rest
        statement = statement.where(or_(*(
            table.c[name] > moment.replace(tzinfo=None) for name in columns if name in table.c
        )))
    return connection.scalar(statement)


def _by_kind(rows: dict[str, int]) -> dict[str, int]:
    kinds = dict.fromkeys([*_KINDS.values(), _OTHER_KINDS], 0)
    for table, count in rows.items():
        kinds[_KINDS.get(table, _OTHER_KINDS)] += count
    return kinds


def _describe_present_data(connection, made: datetime) -> list[str]:
    """What somebody has to know before these data are replaced."""
    last = _last_import(connection)
    lines = []
    if last is not None:
        lines.append(f"Lần nhập trước: {_at(last.imported_at)}, từ file tạo lúc {_at(last.file_made_at)}.")
        if made < last.file_made_at:
            lines.append(
                "CẢNH BÁO: file này CŨ HƠN file của lần nhập trước. Có thể bạn đã chọn nhầm file."
            )
    lost = _by_kind({
        table.name: _entered_since(connection, table, last and last.imported_at)
        for table in Base.metadata.sorted_tables
        if table.name not in _NOT_ENTERED_BY_PEOPLE
    })
    since = "từ lần nhập trước" if last is not None else "trên server"
    total = sum(lost.values())
    if total:
        lines.append(f"SẼ MẤT {total} dòng đã thêm hoặc sửa {since}:")
        lines += [f"  {kind}: {count}" for kind, count in lost.items() if count]
    else:
        lines.append(f"Không có dòng nào được thêm hoặc sửa {since}, nên không mất gì.")
    return lines


# --- The page for the PO ----------------------------------------------------


def _number(value: Any) -> str:
    if value is None:
        return "chưa có"
    whole = value == int(value)
    return f"{value:,.0f}" if whole else f"{value:,.2f}"


def _line(label: str, source: Any, target: Any) -> str:
    known = source is not None and target is not None
    if known:
        difference = _number(target - source)
    else:
        difference = "0" if source is target else "KHÁC"
    return f"{label:<42}{_number(source):>17}{_number(target):>17}{difference:>14}"


def _amount(figures: dict[str, Figures], check: str, item: str, field: str) -> Any:
    return figures[check].get(item, {}).get(field)


def _total_debt(figures: dict[str, Figures]) -> Any:
    rows = figures["outstanding_open_receivables"].values()
    if any("error" in row for row in rows):
        return None
    return sum((row["outstanding"] for row in rows), Decimal(0))


def _period_title(item: str) -> str:
    if item == "ALL_DATES":
        return "Tất cả các ngày"
    first, last = (datetime.fromisoformat(day) for day in item.split(".."))
    return f"Kỳ {first:%d/%m/%Y} - {last:%d/%m/%Y}"


def describe(
    source: dict[str, Figures], target: dict[str, Figures], *,
    made: datetime, as_of: str, mismatches: int,
) -> str:
    """The comparison on one page: money and numbers, no name."""
    def lines(rows) -> list[str]:
        return [
            _line(label, _amount(source, *where), _amount(target, *where)) for label, where in rows
        ]

    counts = [
        _by_kind({table: row["rows"] for table, row in side["row_count"].items()})
        for side in (source, target)
    ]
    result = "KHỚP, không có chênh lệch." if not mismatches else f"KHÔNG KHỚP, {mismatches} chỗ khác nhau."
    page = [
        "ĐỐI CHIẾU DỮ LIỆU APP CŨ VÀ SERVER",
        f"File của app cũ tạo lúc {_at(made)}. Đối chiếu lúc {_at(datetime.now(timezone.utc))}.",
        f"Kết quả: {result}",
        "",
        f"{'':<42}{'App cũ':>17}{'Server':>17}{'Chênh lệch':>14}",
        "SỐ DÒNG, kể cả đã lưu trữ hoặc đã hủy",
        *(_line(kind, counts[0][kind], counts[1][kind]) for kind in counts[0]),
        "",
        f"HIỆN NAY, tính đến {datetime.fromisoformat(as_of):%d/%m/%Y}",
        *lines([
            ("Ghi danh đang học", ("current_position", "ALL", "active_enrollments")),
            ("Số dư ví tiền mặt", ("current_position", "ALL", "CASH.balance")),
            ("Số dư ví ngân hàng", ("current_position", "ALL", "BANK.balance")),
        ]),
        _line("Tổng công nợ học phí", _total_debt(source), _total_debt(target)),
        "",
        "THU VÀ CHI",
    ]
    ledgers = source["ledger_total"].keys() | target["ledger_total"].keys()
    periods = sorted(ledgers - {"ALL_STATUSES", "ALL_DATES"}, reverse=True)
    for item in ["ALL_DATES", *periods]:
        page += [_period_title(item), *lines(
            (f"  {label}", ("ledger_total", item, field)) for label, field in (
                ("Thu tiền mặt", "income.CASH"), ("Thu ngân hàng", "income.BANK"),
                ("Chi tiền mặt", "expense.CASH"), ("Chi ngân hàng", "expense.BANK"),
            )
        )]
    balances = [_amount(side, "current_position", "ALL", "CASH.balance") for side in (source, target)]
    if None in balances:
        page += ["", 'Số dư "chưa có": app cũng không hiện số dư khi chưa đặt kỳ tài chính',
                 "hoặc khi kỳ trước chưa chốt."]
    return "\n".join(page) + "\n"


# --- Loading ----------------------------------------------------------------


def _finish(new, live, made: datetime) -> None:
    """What the new database needs besides the data of the old app."""
    settings = live.execute(text("SELECT * FROM center_settings")).mappings().one_or_none()
    if settings is not None:
        # Entered on the server; the old app has no such settings.
        names = ", ".join(settings)
        values = ", ".join(f":{name}" for name in settings)
        new.execute(text(f"INSERT INTO center_settings ({names}) VALUES ({values})"), dict(settings))
    new.execute(
        text("INSERT INTO data_imports (file_made_at, imported_at) VALUES (:made, :now)"),
        {"made": made, "now": datetime.now(timezone.utc)},
    )


def load_file(work: Path, password: str) -> None:
    database, reports = work / DATABASE, work / REPORTS
    header = read_header(work / FILE)
    made, key = _made_at(header), derive_key(password, header.salt)
    figures = []
    try:
        loaded = load_source_database(database, target_url_env=NEW_URL_ENV, encryption_key=key)
        report = reconcile_databases(
            database, target_url_env=NEW_URL_ENV, encryption_key=key,
            expected_source_sha256=loaded["source_sha256"],
            show_figures=lambda *sides: figures.extend(sides),
        )
    except MigrationLoadError as exc:
        print(exc, file=sys.stderr)
        raise ImportFileError("Không nạp hoặc không đối chiếu được dữ liệu.") from None
    write_reconcile_report(report, reports)
    page = describe(
        *figures, made=made, as_of=report["as_of"], mismatches=report["mismatch_count"]
    )
    (reports / PAGE).write_text(page, encoding="utf-8")
    print(f"\n{page}")
    if report["mismatches"]:
        raise DifferentData("Dữ liệu trên server khác với app cũ. " + _CALL_DEVELOPER)

    live_engine, new_engine = _target_engine(_target_url(LIVE_URL_ENV)), _target_engine(_target_url(NEW_URL_ENV))
    try:
        with live_engine.connect() as live, new_engine.begin() as new:
            _finish(new, live, made)
            print("DỮ LIỆU ĐANG CÓ TRÊN SERVER")
            print("\n".join(_describe_present_data(live, made)))
    finally:
        live_engine.dispose()
        new_engine.dispose()


def import_main(argv: list[str] | None = None) -> int:
    parser = MigrationArgumentParser(prog="python -m centermanager_migrate import")
    parser.add_argument("step", choices=("unpack", "open", "load"))
    parser.add_argument("--work", required=True, type=Path)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        if args.step == "unpack":
            unpack_file(args.work)
        else:
            password = sys.stdin.readline()
            (open_file if args.step == "open" else load_file)(args.work, password)
    except (ImportFileError, TransferFileError) as exc:
        print(f"  {exc}")
        return {WrongPassword: 3, DifferentData: 2}.get(type(exc), 1)
    except Exception as exc:  # noqa: BLE001 - errors can quote a URL or a row
        print(f"Import stopped: {type(exc).__name__}", file=sys.stderr)
        print(f"  Có lỗi khi đọc hoặc ghi dữ liệu. Mã lỗi cho Developer: {type(exc).__name__}.")
        return 1
    return 0
