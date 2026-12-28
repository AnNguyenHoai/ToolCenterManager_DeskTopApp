"""An invented installation of the old app, with an encrypted database and its key."""
from __future__ import annotations

import hashlib
import re
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from alembic import command
from sqlalchemy import inspect, select, update
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
import sample_rows  # noqa: E402

from centermanager.database.encryption import DatabaseKeyStore  # noqa: E402
from centermanager.database.engine import create_engine_for_path  # noqa: E402
from centermanager.database.migration import get_alembic_config, get_head_revision  # noqa: E402
from centermanager.models import Class, Expense, Income, Permission, Role, Student, User  # noqa: E402
from centermanager.security.password import hash_password  # noqa: E402
from centermanager_migrate.export import open_encrypted  # noqa: E402
from centermanager_migrate.transfer_file import derive_key, new_salt, pack  # noqa: E402

KEY = hashlib.sha256(b"key of the invented app").digest()
# Values that must not be readable in any file, log or report.
SECRETS = ("Nguyen Van Mau", "0900000123", "Lop bi mat")
OLDER = "1e10a044"  # before money became Numeric, wallets, invoices and enrollment.manage
ADMIN, PASSWORD = "quanly.cu", "Mat-Khau-Cu-114"  # who signs in to the old app
NEWEST = datetime(2026, 12, 20, 3, 15)  # 10:15 at the center


def make(folder: Path, revision: str = "head", *, windows: bool = False) -> Path:
    """Returns the folder that the user would choose; ``windows`` protects the key as the app does."""
    database = folder / "runtime" / "Database" / "center.db"
    config = folder / "runtime" / "Config"
    database.parent.mkdir(parents=True)
    config.mkdir()
    (folder / "CenterManager.exe").write_bytes(b"MZ")
    bundle = config / "database_key.dpapi"
    if windows:
        DatabaseKeyStore(bundle).provision(KEY)
    else:
        bundle.write_text("DBKEY:v1:DPAPI:v2:", encoding="utf-8")
    engine = create_engine_for_path(database, encrypted=True, encryption_key=KEY)
    alembic = get_alembic_config(database)
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode = WAL")  # as the app creates it
        connection.commit()
        alembic.attributes["connection"] = connection
        command.upgrade(alembic, revision)
        connection.commit()
    with engine.begin() as connection:
        if revision == "head":
            _fill(Session(connection))
        else:
            sample_rows.add_sample_rows(connection)
            connection.exec_driver_sql("UPDATE students SET full_name = ?", (SECRETS[0],))
            connection.exec_driver_sql("UPDATE roles SET name = 'admin' WHERE id = ?", (sample_rows.FIRST,))
            connection.exec_driver_sql(
                "UPDATE users SET username = ?, password_hash = ?, locked_until = NULL, "
                "login_attempts = 0 WHERE id = ?",
                (ADMIN, hash_password(PASSWORD), sample_rows.FIRST),
            )
    engine.dispose()
    return folder


def _fill(session: Session) -> None:
    manage = session.scalar(select(Permission).where(Permission.name == "user.manage"))
    session.add_all([
        User(
            username=ADMIN, password_hash=hash_password(PASSWORD), full_name=SECRETS[0],
            force_password_change=False,
            role=Role(
                name="admin", display_name="Admin",
                permissions=[manage or Permission(name="user.manage")],
            ),
        ),
        Student(student_code="S1", full_name=SECRETS[0], notes=SECRETS[1]),
        Student(student_code="S2", full_name=SECRETS[0], status="ARCHIVED"),
        Class(name=SECRETS[2]),
        *(
            Income(
                amount=Decimal("125000.5"), income_type="Khac", payment_method="CASH",
                payment_date=date(2026, 12, 1), status=status,
            )
            for status in ("ACTIVE", "ACTIVE", "VOIDED")
        ),
        Expense(
            amount=Decimal("99000"), category="Khac", payment_method="BANK",
            payment_date=date(2026, 12, 2), status="Completed",
        ),
    ])
    session.flush()
    for model in (Student, Class, Income, Expense):
        session.execute(update(model).values(created_at=NEWEST, updated_at=NEWEST))
    session.flush()


def snapshot(folder: Path) -> dict[str, tuple]:
    """Name, time and content of everything below a folder, folders included."""
    return {
        path.relative_to(folder).as_posix(): (
            path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None
        )
        for path in sorted(folder.rglob("*"))
    }


def contents(path: Path, key: bytes, *, upgraded_since: datetime) -> dict[str, list[tuple]]:
    """All rows; "now" stands for the times (UTC) that an upgrade wrote since then."""
    start = upgraded_since.strftime("%Y-%m-%d %H:%M:%S")

    def plain(value):
        is_time = isinstance(value, str) and re.match(r"\d{4}-\d\d-\d\d[ T]\d\d:", value)
        return "now" if is_time and value.replace("T", " ") >= start else value

    engine = create_engine_for_path(path, encrypted=True, encryption_key=key, readonly=True)
    try:
        with engine.connect() as connection:
            return {
                name: [
                    tuple(map(plain, row))
                    for row in connection.exec_driver_sql(f'SELECT * FROM "{name}" ORDER BY rowid')
                ]
                for name in sorted(inspect(connection).get_table_names())
            }
    finally:
        engine.dispose()


def make_transfer_file(
    folder: Path, target: Path, password: str, *, revision: str | None = None,
    created_at: str = "2026-12-20T17:05:00+07:00",
) -> Path:
    """The file as the tool makes it, also of a revision that the tool would have upgraded."""
    encrypted, salt = target.with_suffix(".db"), new_salt()
    key = derive_key(password, salt)
    connection = open_encrypted(folder / "runtime" / "Database" / "center.db", KEY)
    connection.execute("ATTACH DATABASE ? AS transfer KEY ?", (str(encrypted), f"x'{key.hex()}'"))
    connection.execute("SELECT sqlcipher_export('transfer')").fetchone()
    connection.close()
    pack(
        encrypted, target, salt=salt, created_at=created_at,
        revision=revision or get_head_revision(encrypted),
    )
    encrypted.unlink()
    return target


def change(folder: Path, *statements: str) -> None:
    connection = open_encrypted(folder / "runtime" / "Database" / "center.db", KEY)
    connection.execute("PRAGMA foreign_keys = OFF")
    for statement in statements:
        connection.execute(statement)
    connection.close()
