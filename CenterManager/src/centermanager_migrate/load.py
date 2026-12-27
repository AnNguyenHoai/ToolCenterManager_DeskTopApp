"""Atomic loader for a frozen legacy SQLite/SQLCipher copy into PostgreSQL."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from alembic.script import ScriptDirectory
from sqlalchemy import Integer, String, cast, create_engine, func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.sql.sqltypes import Numeric

from centermanager.core.paths import get_paths
from centermanager.database.base import Base
from centermanager.database.encryption import DatabaseKeyStore
from centermanager.database.engine import create_engine_for_path
from centermanager.database.mutation_authority import is_runtime_path
from centermanager_migrate.preflight import (
    MigrationArgumentParser,
    _money_value_violation,
    inspect_source_database,
    validate_report_directory,
)
import centermanager.models  # noqa: F401 — register all 49 desktop tables


SKIPPED_TABLES = frozenset({"recovery_change_outbox"})
SELF_REFERENTIAL_TABLE = "tuition_adjustments"
SELF_REFERENCE_COLUMN = "origin_adjustment_id"
ADVISORY_LOCK_KEY = 0x434D4D4947524154  # stable "CMMIGRAT" namespace


class MigrationLoadError(RuntimeError):
    """Safe-to-display migration error; never includes URLs or row values."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _assert_frozen_source(source: Path) -> Path:
    path = Path(source).expanduser().resolve()
    if not path.is_file():
        raise MigrationLoadError("Frozen source database file does not exist.")
    paths = get_paths()
    runtime_root = paths.runtime_root.resolve()
    try:
        path.relative_to(runtime_root)
    except ValueError:
        pass
    else:
        raise MigrationLoadError("Source must be a frozen copy outside the application runtime.")
    if is_runtime_path(path):
        raise MigrationLoadError("Source must be a frozen copy outside the application runtime.")
    return path


def _server_head() -> str:
    root = get_paths().project_root
    migration_dir = root / "src" / "centermanager_server" / "migrations"
    if not migration_dir.is_dir():
        raise MigrationLoadError("Bundled PostgreSQL migration directory is unavailable.")
    return ScriptDirectory(str(migration_dir)).get_current_head()


def _source_engine(path: Path, *, plain: bool, encryption_key: bytes | None = None):
    key = None if plain else encryption_key or DatabaseKeyStore().load()
    return create_engine_for_path(
        path,
        allow_create=False,
        encrypted=not plain,
        encryption_key=key,
        readonly=True,
    )


def _money_select(table):
    columns = []
    for column in table.columns:
        if isinstance(column.type, Numeric):
            columns.append(cast(table.c[column.name], String).label(column.name))
        else:
            columns.append(table.c[column.name])
    return select(*columns).select_from(table)


def _convert_row(table, row: dict[str, Any]) -> dict[str, Any]:
    converted = dict(row)
    for column in table.columns:
        if not isinstance(column.type, Numeric):
            continue
        raw = converted[column.name]
        if raw is None:
            if _money_value_violation(None, column) is not None:
                raise MigrationLoadError("Source contains NULL in a required money column.")
            continue
        try:
            value = Decimal(str(raw))
        except (InvalidOperation, ValueError):
            raise MigrationLoadError("Source contains an invalid money value.") from None
        violation = _money_value_violation(value, column)
        if violation is not None:
            raise MigrationLoadError("Source contains a money value outside its column definition.")
        scale = column.type.scale
        if scale is not None:
            quantum = Decimal(1).scaleb(-scale)
            quantized = value.quantize(quantum, rounding=ROUND_HALF_UP)
            if quantized != value:
                raise MigrationLoadError("Source money value would change during target quantization.")
            value = quantized
        converted[column.name] = value
    return converted


def _self_reference_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Topologically order tuition adjustments by origin_adjustment_id, not ID."""
    pending = {row["id"]: row for row in rows}
    ordered: list[dict[str, Any]] = []
    inserted: set[Any] = set()
    while pending:
        ready = [
            row for row in pending.values()
            if row.get(SELF_REFERENCE_COLUMN) is None
            or row.get(SELF_REFERENCE_COLUMN) in inserted
        ]
        if not ready:
            raise MigrationLoadError("Tuition adjustment origin relationships contain a cycle or missing parent.")
        ready.sort(key=lambda item: str(item["id"]))
        for row in ready:
            ordered.append(row)
            inserted.add(row["id"])
            pending.pop(row["id"])
    return ordered


def _target_url(env_name: str) -> str:
    if not env_name or not env_name.replace("_", "").isalnum():
        raise MigrationLoadError("Target URL environment-variable name is invalid.")
    value = os.environ.get(env_name)
    if not value:
        raise MigrationLoadError("Target URL environment variable is not set.")
    try:
        parsed = make_url(value)
    except Exception:
        raise MigrationLoadError("Target database URL is invalid.") from None
    if parsed.get_backend_name() != "postgresql":
        raise MigrationLoadError("Target database must be PostgreSQL.")
    return value


def _target_engine(url: str):
    # hide_parameters prevents SQLAlchemy exception strings from exposing row data.
    return create_engine(url, pool_pre_ping=True, hide_parameters=True)


def _verify_target_schema(connection, expected_head: str) -> list[str]:
    """Check revision and tables; return the target table names."""
    inspector = inspect(connection)
    if "alembic_version" not in inspector.get_table_names():
        raise MigrationLoadError("Target PostgreSQL database is not migrated to server head.")
    revision = connection.execute(
        text("SELECT version_num FROM alembic_version")
    ).scalar_one_or_none()
    if revision != expected_head:
        raise MigrationLoadError("Target PostgreSQL database is not at the expected server Alembic head.")
    table_names = inspector.get_table_names()
    if set(Base.metadata.tables) - set(table_names):
        raise MigrationLoadError("Target PostgreSQL schema is missing required application tables.")
    return table_names


def _verify_target(connection, expected_head: str) -> None:
    table_names = _verify_target_schema(connection, expected_head)
    preparer = connection.dialect.identifier_preparer
    for table_name in table_names:
        if table_name == "alembic_version":
            continue
        quoted_table = preparer.quote(table_name)
        count = connection.exec_driver_sql(
            f"SELECT COUNT(*) FROM {quoted_table}"
        ).scalar_one()
        if count:
            raise MigrationLoadError("Target PostgreSQL database is not empty.")


def _reset_sequences(connection) -> None:
    for table in Base.metadata.sorted_tables:
        if table.name in SKIPPED_TABLES:
            continue
        for column in table.columns:
            if not column.primary_key or not isinstance(column.type, Integer):
                continue
            maximum = connection.execute(
                select(func.max(table.c[column.name]))
            ).scalar_one()
            sequence_name = connection.execute(
                text("SELECT pg_get_serial_sequence(:table_name, :column_name)"),
                {"table_name": table.name, "column_name": column.name},
            ).scalar_one_or_none()
            if not sequence_name:
                continue
            # ALTER SEQUENCE ... RESTART is transactional (unlike setval),
            # so a later source-hash failure rolls back both rows and sequence.
            schema_name, local_name = sequence_name.split(".", 1)
            preparer = connection.dialect.identifier_preparer
            qualified_name = (
                f"{preparer.quote_schema(schema_name.strip(chr(34)))}."
                f"{preparer.quote(local_name.strip(chr(34)))}"
            )
            next_value = 1 if maximum is None else int(maximum) + 1
            connection.exec_driver_sql(
                f"ALTER SEQUENCE {qualified_name} RESTART WITH {next_value}"
            )


def load_source_database(
    source: Path,
    *,
    target_url_env: str = "CM_MIGRATE_TARGET_URL",
    plain: bool = False,
    encryption_key: bytes | None = None,
) -> dict[str, Any]:
    """Without ``encryption_key`` the source has the key of this installation."""
    source_path = _assert_frozen_source(source)
    source_hash_before = _sha256(source_path)
    preflight = inspect_source_database(source_path, plain=plain, encryption_key=encryption_key)
    if preflight["status"] != "CLEAN":
        raise MigrationLoadError("Source preflight is blocked; no rows were loaded. Run `python -m centermanager_migrate preflight --source <frozen-db> --report <report-dir>` to inspect the blocking details.")
    if _sha256(source_path) != source_hash_before:
        raise MigrationLoadError("Frozen source changed during preflight.")

    target_url = _target_url(target_url_env)
    expected_head = _server_head()
    source_engine = _source_engine(source_path, plain=plain, encryption_key=encryption_key)
    target_engine = _target_engine(target_url)
    counts: dict[str, int] = {}
    skipped_rows = 0
    try:
        with source_engine.connect() as source_connection:
            source_tables = set(inspect(source_connection).get_table_names())
            allowed_source_tables = set(Base.metadata.tables) | {"alembic_version"}
            if source_tables - allowed_source_tables:
                raise MigrationLoadError("Source contains unsupported tables; no rows were loaded.")
            missing = {
                table.name for table in Base.metadata.sorted_tables
                if table.name not in source_tables
            }
            if missing:
                raise MigrationLoadError("Source is missing one or more required application tables.")
            skipped_rows = (
                int(source_connection.execute(
                    select(func.count()).select_from(
                        Base.metadata.tables["recovery_change_outbox"]
                    )
                ).scalar_one())
                if "recovery_change_outbox" in source_tables else 0
            )

            with target_engine.begin() as target_connection:
                target_connection.execute(
                    text("SELECT pg_advisory_xact_lock(:lock_key)"),
                    {"lock_key": ADVISORY_LOCK_KEY},
                )
                _verify_target(target_connection, expected_head)

                for table in Base.metadata.sorted_tables:
                    if table.name in SKIPPED_TABLES:
                        continue
                    try:
                        rows = [
                            _convert_row(table, dict(row))
                            for row in source_connection.execute(_money_select(table)).mappings()
                        ]
                        if table.name == SELF_REFERENTIAL_TABLE:
                            rows = _self_reference_order(rows)
                        if rows:
                            target_connection.execute(table.insert(), rows)
                        counts[table.name] = len(rows)
                    except Exception as exc:
                        # Exception class is safe diagnostic context; never include
                        # driver text, SQL, bound parameters, or source row values.
                        raise MigrationLoadError(
                            f"Migration load failed for table {table.name} "
                            f"({type(exc).__name__}); target transaction was rolled back."
                        ) from None

                _reset_sequences(target_connection)
                source_hash_after = _sha256(source_path)
                if source_hash_after != source_hash_before:
                    raise MigrationLoadError("Frozen source hash changed during load; transaction rolled back.")
    except MigrationLoadError:
        raise
    except Exception:
        # Do not chain database exceptions: SQLAlchemy/driver errors can include
        # connection URLs, bound values, or customer data.
        raise MigrationLoadError("Migration load failed; target transaction was rolled back.") from None
    finally:
        source_engine.dispose()
        target_engine.dispose()

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "schema": "centermanager-migration-load/v1",
        "status": "LOADED",
        "source_sha256": source_hash_before,
        "source_revision": preflight["source_revision"],
        "target_revision": expected_head,
        "table_row_counts": counts,
        "skipped_tables": {name: skipped_rows for name in SKIPPED_TABLES},
        "attachment_files_copied": False,
        "attachment_metadata_rows_loaded": sum(
            counts.get(name, 0)
            for name in (
                "attachments",
                "documents",
                "employee_documents",
                "teacher_documents",
                "finance_attachments",
            )
        ),
    }


def prepare_load_report_directory(report_dir: Path) -> Path:
    """Create and test the report destination before any target transaction."""
    target = validate_report_directory(report_dir)
    target.mkdir(parents=True, exist_ok=True)
    probe = target / f".centermanager-write-test-{uuid.uuid4().hex}"
    try:
        with probe.open("xb") as stream:
            stream.write(b"report directory write test")
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        try:
            probe.unlink()
        except FileNotFoundError:
            pass
    return target


def write_load_report(report: dict[str, Any], report_dir: Path) -> tuple[Path, Path]:
    target = validate_report_directory(report_dir)
    target.mkdir(parents=True, exist_ok=True)
    json_path = target / "load-report.json"
    markdown_path = target / "load-report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        "# PostgreSQL migration load",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Status: **{report['status']}**",
        f"- Source SHA-256: `{report['source_sha256']}`",
        f"- Source revision: `{report['source_revision']}`",
        f"- Target revision: `{report['target_revision']}`",
        "",
        "## Loaded row counts",
        "",
        "| Table | Rows |",
        "|---|---:|",
    ]
    lines.extend(f"| {name} | {count} |" for name, count in sorted(report["table_row_counts"].items()))
    lines.extend(["", "## Skipped tables", ""])
    lines.extend(f"- `{name}`: {count} row(s)" for name, count in report["skipped_tables"].items())
    lines.extend(["", f"- Attachment metadata rows loaded: {report['attachment_metadata_rows_loaded']}", "- Attachment files copied: no"])
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, markdown_path


def load_main(argv: list[str] | None = None) -> int:
    # Imported here because reconcile builds on this module, and before any
    # work so that an import failure can never follow a committed load.
    from centermanager_migrate.reconcile import reconcile_after_load

    parser = MigrationArgumentParser(prog="python -m centermanager_migrate load")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--plain", action="store_true", help="plain SQLite only; reserved for automated tests")
    parser.add_argument("--target-url-env", default="CM_MIGRATE_TARGET_URL")
    parser.add_argument("--as-of", type=date.fromisoformat, metavar="YYYY-MM-DD", help="reconciliation cut-off date (default: today)")
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.plain and "PYTEST_CURRENT_TEST" not in os.environ:
            raise MigrationLoadError("--plain is reserved for automated fixture tests.")
        try:
            report_dir = prepare_load_report_directory(args.report)
        except Exception as exc:
            raise MigrationLoadError(
                "Report directory is invalid or not writable; nothing was loaded."
            ) from exc
        report = load_source_database(
            args.source,
            target_url_env=args.target_url_env,
            plain=args.plain,
        )
        try:
            json_path, markdown_path = write_load_report(report, report_dir)
        except Exception:
            print(
                "Migration data WAS LOADED successfully, but writing the report failed. "
                "Do not rerun the load against this non-empty target; repair the report "
                "destination and retain the database contents. Reconciliation has NOT run: "
                "run `reconcile` and use this target only if it exits 0.",
                file=sys.stderr,
            )
            return 3
        print(f"Migration load {report['status']}: {sum(report['table_row_counts'].values())} row(s)")
        print(f"JSON report: {json_path}")
        print(f"Markdown report: {markdown_path}")
    except Exception as exc:
        if isinstance(exc, MigrationLoadError):
            message = str(exc)
        else:
            message = "Migration load failed; no sensitive details were displayed."
        print(message, file=sys.stderr)
        return 1
    # The load has committed: from here on, no outcome may report exit 1.
    return reconcile_after_load(
        args.source,
        report_dir,
        target_url_env=args.target_url_env,
        plain=args.plain,
        as_of=args.as_of,
        source_sha256=report["source_sha256"],
    )
