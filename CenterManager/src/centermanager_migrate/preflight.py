"""Read-only preflight inspection for legacy SQLite/SQLCipher databases."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sys
from typing import Any

from alembic.script import ScriptDirectory
from sqlalchemy import String, and_, cast, func, inspect, select
from sqlalchemy.sql.schema import UniqueConstraint
from sqlalchemy.sql.sqltypes import Date, DateTime, Numeric

from centermanager.core.paths import get_paths
from centermanager.database.base import Base
from centermanager.database.encryption import DatabaseKeyStore
from centermanager.database.engine import create_engine_for_path
from centermanager.database.migration import get_alembic_config
import centermanager.models  # noqa: F401 — register the complete ORM metadata


class MigrationArgumentParser(argparse.ArgumentParser):
    """Exit 1 on bad arguments; argparse's default 2 means "findings" here."""

    def error(self, message: str):
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def _within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def validate_report_directory(report_dir: Path) -> Path:
    target = Path(report_dir).expanduser().resolve()
    paths = get_paths()
    repository_root = paths.project_root.parent.resolve()
    project_root = paths.project_root.resolve()
    runtime_root = paths.runtime_root.resolve()
    if any(
        _within(target, protected)
        for protected in (repository_root, project_root, runtime_root)
    ):
        raise ValueError("Report directory must be outside the application repository and runtime.")
    return target


def _primary_key_columns(table):
    columns = list(table.primary_key.columns)
    if not columns:
        raise RuntimeError(f"Table {table.name} has no primary key; safe row identification is impossible.")
    return columns


def _row_id(mapping, columns):
    values = {column.name: mapping[f"pk_{index}"] for index, column in enumerate(columns)}
    return values[columns[0].name] if len(values) == 1 else values


def _current_revision(connection) -> str | None:
    if "alembic_version" not in inspect(connection).get_table_names():
        return None
    return connection.exec_driver_sql(
        "SELECT version_num FROM alembic_version LIMIT 1"
    ).scalar_one_or_none()


def _expected_revision(source_path: Path) -> str:
    config = get_alembic_config(source_path)
    return ScriptDirectory.from_config(config).get_current_head()


def _foreign_key_violations(connection) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    for table in Base.metadata.sorted_tables:
        primary_keys = _primary_key_columns(table)
        for constraint in table.foreign_key_constraints:
            elements = list(constraint.elements)
            if not elements:
                continue
            parent = elements[0].column.table.alias(f"parent_{table.name}_{constraint.name or 'fk'}")
            join_terms = [
                table.c[element.parent.name] == parent.c[element.column.name]
                for element in elements
            ]
            non_null_terms = [
                table.c[element.parent.name].is_not(None) for element in elements
            ]
            missing_terms = [
                parent.c[element.column.name].is_(None) for element in elements
            ]
            selected = [
                table.c[column.name].label(f"pk_{index}")
                for index, column in enumerate(primary_keys)
            ]
            selected.extend(
                table.c[element.parent.name].label(f"fk_{index}")
                for index, element in enumerate(elements)
            )
            statement = (
                select(*selected)
                .select_from(table.outerjoin(parent, and_(*join_terms)))
                .where(and_(*non_null_terms, *missing_terms))
            )
            for row in connection.execute(statement).mappings().yield_per(500):
                violations.append({
                    "table": table.name,
                    "columns": [element.parent.name for element in elements],
                    "id": _row_id(row, primary_keys),
                    "references": [
                        row[f"fk_{index}"] for index in range(len(elements))
                    ],
                })
    return violations


def _unique_definitions(table):
    definitions = []
    seen = set()
    for constraint in table.constraints:
        if isinstance(constraint, UniqueConstraint):
            columns = tuple(column.name for column in constraint.columns)
            if columns and columns not in seen:
                definitions.append((constraint.name or "unique_constraint", columns, None))
                seen.add(columns)
    for index in table.indexes:
        if not index.unique:
            continue
        columns = tuple(column.name for column in index.columns)
        if not columns or columns in seen:
            continue
        partial = index.dialect_options["sqlite"].get("where")
        definitions.append((index.name or "unique_index", columns, partial))
        seen.add(columns)
    return definitions


def _unique_violations(connection) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    for table in Base.metadata.sorted_tables:
        primary_keys = _primary_key_columns(table)
        for name, column_names, partial_where in _unique_definitions(table):
            columns = [table.c[column_name] for column_name in column_names]
            conditions = [column.is_not(None) for column in columns]
            if partial_where is not None:
                conditions.append(partial_where)
            duplicate_groups = (
                select(*columns, func.count().label("duplicate_count"))
                .where(and_(*conditions))
                .group_by(*columns)
                .having(func.count() > 1)
            )
            for group in connection.execute(duplicate_groups).mappings().yield_per(250):
                group_conditions = [
                    column == group[column.name] for column in columns
                ]
                id_conditions = list(group_conditions)
                if partial_where is not None:
                    id_conditions.append(partial_where)
                id_query = select(*primary_keys).where(and_(*id_conditions))
                ids = [
                    row[0] if len(primary_keys) == 1 else {
                        column.name: row[index]
                        for index, column in enumerate(primary_keys)
                    }
                    for row in connection.execute(id_query).yield_per(500)
                ]
                violations.append({
                    "table": table.name,
                    "constraint": name,
                    "columns": list(column_names),
                    "ids": ids,
                    "duplicate_count": int(group["duplicate_count"]),
                })
    return violations


def _money_value_violation(raw: Any, column) -> str | None:
    if raw is None:
        return "NULL" if not column.nullable else None
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return "NOT_DECIMAL"
    if not value.is_finite():
        return "NON_FINITE"

    precision = column.type.precision
    scale = column.type.scale
    if precision is not None and scale is not None:
        upper_bound = Decimal(10) ** (precision - scale)
        if abs(value) >= upper_bound:
            return "OUT_OF_RANGE"
        quantum = Decimal(1).scaleb(-scale)
        if value != value.quantize(quantum):
            return "SCALE_EXCEEDED"
    return None


def _money_violations(connection) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    for table in Base.metadata.sorted_tables:
        primary_keys = _primary_key_columns(table)
        for column in table.columns:
            if not isinstance(column.type, Numeric):
                continue
            scale = column.type.scale
            selected = [
                table.c[key.name].label(f"pk_{index}")
                for index, key in enumerate(primary_keys)
            ]
            # Cast to text so SQLAlchemy's Numeric result processor does not
            # round a legacy SQLite REAL value before Decimal(str(value)).
            selected.append(cast(table.c[column.name], String).label("money_value"))
            statement = select(*selected).select_from(table)
            for row in connection.execute(statement).mappings().yield_per(500):
                reason = _money_value_violation(row["money_value"], column)
                if reason is not None:
                    violations.append({
                        "table": table.name,
                        "column": column.name,
                        "id": _row_id(row, primary_keys),
                        "reason": reason,
                        "scale": scale,
                    })
    return violations


def _value_violations(connection) -> list[dict[str, Any]]:
    """Detect SQLite values PostgreSQL would reject, without exposing values."""
    violations: list[dict[str, Any]] = []
    for table in Base.metadata.sorted_tables:
        primary_keys = _primary_key_columns(table)
        for column in table.columns:
            # Numeric values are validated by _money_violations, which casts
            # them to text before Decimal parsing. Reading them here through
            # SQLAlchemy's Numeric result processor can raise on legacy text
            # such as 'abc' and duplicate NULL findings.
            if isinstance(column.type, Numeric):
                continue
            if not (
                isinstance(column.type, String)
                or isinstance(column.type, (Date, DateTime))
                or not column.nullable
            ):
                continue
            selected = [
                table.c[key.name].label(f"pk_{index}")
                for index, key in enumerate(primary_keys)
            ]
            # Text conversion avoids SQLite/SQLAlchemy date processors raising
            # before we can report the offending row safely.
            if isinstance(column.type, (Date, DateTime)):
                selected.append(cast(table.c[column.name], String).label("value"))
            else:
                selected.append(table.c[column.name].label("value"))
            statement = select(*selected).select_from(table)
            for row in connection.execute(statement).mappings().yield_per(500):
                raw = row["value"]
                reason = None
                if raw is None and not column.nullable:
                    reason = "NULL_NOT_ALLOWED"
                elif isinstance(raw, str) and isinstance(column.type, String):
                    if "\x00" in raw:
                        reason = "NUL_CHARACTER"
                    elif column.type.length is not None and len(raw) > column.type.length:
                        reason = "STRING_TOO_LONG"
                elif raw is not None and isinstance(column.type, Date):
                    try:
                        date.fromisoformat(str(raw))
                    except (TypeError, ValueError):
                        reason = "UNREADABLE_DATE"
                elif raw is not None and isinstance(column.type, DateTime):
                    try:
                        datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                    except (TypeError, ValueError):
                        reason = "UNREADABLE_DATETIME"
                if reason is not None:
                    violations.append({
                        "table": table.name,
                        "column": column.name,
                        "id": _row_id(row, primary_keys),
                        "reason": reason,
                    })
    return violations


def inspect_source_database(
    source: Path, *, plain: bool = False, encryption_key: bytes | None = None
) -> dict[str, Any]:
    """Without ``encryption_key`` the source has the key of this installation."""
    source_path = Path(source).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError(source_path)

    expected_revision = _expected_revision(source_path)
    key = None if plain else encryption_key or DatabaseKeyStore().load()
    engine = create_engine_for_path(
        source_path,
        allow_create=False,
        encrypted=not plain,
        encryption_key=key,
        readonly=True,
    )
    try:
        with engine.connect() as connection:
            current_revision = _current_revision(connection)
            report: dict[str, Any] = {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "schema": "centermanager-migration-preflight/v1",
                "source_revision": current_revision,
                "expected_revision": expected_revision,
                "table_row_counts": {},
                "foreign_key_violations": [],
                "unique_violations": [],
                "money_violations": [],
                "value_violations": [],
            }
            if current_revision != expected_revision:
                report["revision_blocker"] = {
                    "reason": "SOURCE_NOT_AT_SQLITE_ALEMBIC_HEAD",
                    "instruction": "Open the source database with the current app and complete its SQLite migration before retrying preflight.",
                }
            else:
                inspector = inspect(connection)
                existing_tables = set(inspector.get_table_names())
                for table in Base.metadata.sorted_tables:
                    if table.name not in existing_tables:
                        raise RuntimeError(
                            f"Source is at Alembic head but required table {table.name} is missing."
                        )
                    report["table_row_counts"][table.name] = int(
                        connection.execute(
                            select(func.count()).select_from(table)
                        ).scalar_one()
                    )
                report["foreign_key_violations"] = _foreign_key_violations(connection)
                report["unique_violations"] = _unique_violations(connection)
                report["money_violations"] = _money_violations(connection)
                report["value_violations"] = _value_violations(connection)

            blocking = (
                int("revision_blocker" in report)
                + len(report["foreign_key_violations"])
                + len(report["unique_violations"])
                + len(report["money_violations"])
                + len(report["value_violations"])
            )
            report["blocking_issue_count"] = blocking
            report["status"] = "CLEAN" if blocking == 0 else "BLOCKED"
            return report
    finally:
        engine.dispose()


def write_report(report: dict[str, Any], report_dir: Path) -> tuple[Path, Path]:
    target = validate_report_directory(report_dir)
    target.mkdir(parents=True, exist_ok=True)
    json_path = target / "preflight-report.json"
    markdown_path = target / "preflight-report.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# Database migration preflight",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Status: **{report['status']}**",
        f"- Blocking issues: {report['blocking_issue_count']}",
        f"- Source SQLite Alembic revision: `{report['source_revision']}`",
        f"- Expected SQLite Alembic head: `{report['expected_revision']}`",
        "",
        "## Table row counts",
        "",
        "| Table | Rows |",
        "|---|---:|",
    ]
    lines.extend(
        f"| {table} | {count} |"
        for table, count in sorted(report["table_row_counts"].items())
    )
    for key, title in (
        ("foreign_key_violations", "Foreign-key violations"),
        ("unique_violations", "Unique violations"),
        ("money_violations", "Money precision/range violations"),
        ("value_violations", "Value compatibility violations"),
    ):
        lines.extend(["", f"## {title}", ""])
        entries = report.get(key, [])
        if not entries:
            lines.append("None.")
        else:
            lines.extend(
                f"- `{json.dumps(entry, ensure_ascii=False, sort_keys=True)}`"
                for entry in entries
            )
    if "revision_blocker" in report:
        lines.extend(["", "## Revision blocker", "", report["revision_blocker"]["instruction"]])
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, markdown_path


def main(argv: list[str] | None = None) -> int:
    parser = MigrationArgumentParser(prog="python -m centermanager_migrate")
    subparsers = parser.add_subparsers(dest="command", required=True)
    preflight = subparsers.add_parser("preflight", help="inspect a source DB without modifying it")
    preflight.add_argument("--source", required=True, type=Path)
    preflight.add_argument("--plain", action="store_true", help="plain SQLite only; intended for tests")
    preflight.add_argument("--report", required=True, type=Path)
    args = parser.parse_args(argv)

    try:
        if args.plain and "PYTEST_CURRENT_TEST" not in os.environ:
            raise ValueError("--plain is reserved for automated SQLite fixture tests.")
        report = inspect_source_database(args.source, plain=args.plain)
        json_path, markdown_path = write_report(report, args.report)
        print(f"Preflight {report['status']}: {report['blocking_issue_count']} blocking issue(s)")
        print(f"JSON report: {json_path}")
        print(f"Markdown report: {markdown_path}")
        return 0 if report["status"] == "CLEAN" else 2
    except Exception as exc:
        print(f"Preflight failed: {exc}", file=sys.stderr)
        return 1
