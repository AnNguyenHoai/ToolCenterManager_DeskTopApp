"""Read-only reconciliation of a frozen source database against PostgreSQL.

Every figure is produced by the same application code on both sides; this
module only collects the results and compares them. It never writes to either
database, and reports carry values for money and status columns only.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, Iterator

from sqlalchemy import Boolean, Integer, func, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql.sqltypes import Numeric

from centermanager.core.clock import get_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.core.invoice import UNCLASSIFIED
from centermanager.database.base import Base
from centermanager.models import (
    Enrollment,
    Expense,
    FinancialSettlement,
    Income,
    Permission,
    Role,
    User,
    WalletTransfer,
)
from centermanager.repositories.provider import create_default_repository_provider
from centermanager.services.finance_period_service import FinancePeriodService
from centermanager.services.opening_balance import resolve_opening
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.wallet_service import WalletService
from centermanager_migrate.files import PRESENT, check_files
from centermanager_migrate.load import (
    SKIPPED_TABLES,
    MigrationLoadError,
    _assert_frozen_source,
    _money_select,
    _server_head,
    _sha256,
    _source_engine,
    _target_engine,
    _target_url,
    _verify_target_schema,
    prepare_load_report_directory,
)
from centermanager_migrate.preflight import (
    MigrationArgumentParser,
    inspect_source_database,
    validate_report_directory,
)


BATCH_SIZE = 500
WHOLE_CHECK = "*"  # identifies a check that failed before producing any item

# Whole-unit money columns that predate Numeric storage.
INTEGER_MONEY_COLUMNS = frozenset({
    ("classes", "fee"),
    ("classes", "course_fee"),
    ("class_fee_history", "fee"),
})

Figures = dict[Any, dict[str, Any]]


class MigrationReconcileError(MigrationLoadError):
    """Safe-to-display reconciliation error; never includes URLs or row values."""


# --- Canonical figures, computed identically on each side -------------------


def _read_only_user() -> User:
    """Transient principal: never attached to a session, finance.view only."""
    role = Role(
        name="migration_reconcile",
        display_name="Migration reconcile",
        permissions=[Permission(name="finance.view")],
    )
    return User(username="migration-reconcile", is_active=True, role=role)


def _figures(compute: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Run one canonical calculation; a domain refusal is itself a finding.

    Only the exception class is kept: domain messages can quote stored values.
    Database errors are not caught, so they abort the reconciliation.
    """
    try:
        return compute()
    except (ValueError, ArithmeticError) as exc:
        return {"error": type(exc).__name__}


def _period_id(period) -> str:
    return f"{period.period_start.isoformat()}..{period.period_end.isoformat()}"


def _resolved_periods(session_factory, as_of: date) -> list:
    """Every period the app lists as of the date, plus any later one in use."""
    service = FinancePeriodService(session_factory)
    periods = {_period_id(item): item for item in service.list_resolved_periods(as_of)}
    covered_until = max((item.period_end for item in periods.values()), default=as_of)
    with session_factory() as session:
        later_dates = {
            value
            for column in (
                Income.payment_date,
                Expense.payment_date,
                WalletTransfer.transfer_date,
                FinancialSettlement.finance_period_start,
            )
            for value in session.scalars(
                select(column).where(column > covered_until).distinct()
            )
        }
    for target in sorted(later_dates):
        period = service.resolve_period(target)
        if period is not None:
            periods[_period_id(period)] = period
    return sorted(periods.values(), key=lambda item: item.period_start)


def _ledger_by_wallet(session, date_from: date, date_to: date) -> dict[str, Any]:
    provider = create_default_repository_provider()
    income = WalletService.split_income_by_invoice(
        provider.incomes(session).aggregate_active_amounts_by_invoice(
            date_from=date_from, date_to=date_to
        )
    )
    expense = WalletService.aggregate_wallet_rows(
        provider.expenses(session).aggregate_realized_amounts_by_payment_method(
            date_from=date_from, date_to=date_to
        ),
        source="Expense ledger",
    )
    received, _ = WalletService.aggregate_transfer_rows(
        provider.wallet_transfers(session).aggregate_active_amounts(
            date_from=date_from, date_to=date_to
        )
    )
    return {
        **{f"income.{wallet.value}": sum(parts.values()) for wallet, parts in income.items()},
        **{
            f"income.{wallet.value}.{status or UNCLASSIFIED}": amount
            for wallet, parts in income.items() for status, amount in parts.items()
        },
        **{f"expense.{wallet.value}": amount for wallet, amount in expense.items()},
        **{f"transfer_in.{wallet.value}": amount for wallet, amount in received.items()},
    }


def _ledger_figures(session_factory, periods) -> Figures:
    provider = create_default_repository_provider()
    with session_factory() as session:
        figures = {
            _period_id(period): _figures(
                lambda period=period: _ledger_by_wallet(
                    session, period.period_start, period.period_end
                )
            )
            for period in periods
        }
        # Rows dated outside every configured period still have to reconcile.
        figures["ALL_DATES"] = _figures(
            lambda: _ledger_by_wallet(session, date.min, date.max)
        )
        figures["ALL_STATUSES"] = {
            "income": provider.incomes(session).sum_records(status=None),
            "expense": provider.expenses(session).sum_filtered_amount(),
        }
    return figures


def _wallet_period(session_factory, period) -> dict[str, Any]:
    # The opening balances as stored, or zero without a settlement: a draft must
    # keep its figures, also where the app would show the carried ones.
    with session_factory() as session:
        settlement = create_default_repository_provider().financial_settlements(
            session
        ).get_by_period_start(period.period_start)
        opening_cash = settlement.opening_cash if settlement is not None else 0
        opening_bank = settlement.opening_bank if settlement is not None else 0
    summary = WalletService(session_factory).get_period_summary(
        period_start=period.period_start,
        period_end=period.period_end,
        opening_cash=opening_cash,
        opening_bank=opening_bank,
    )
    return {
        f"{balance.wallet.value}.{field}": getattr(balance, field)
        for balance in (summary.cash, summary.bank)
        for field in (
            "opening_balance", "realized_income", "realized_expense",
            "transfer_in", "transfer_out", "expected_closing",
        )
    }


def _wallet_shown(session_factory, period) -> dict[str, Any]:
    """The closing balances that the Wallet page shows; None while they are not known."""
    with session_factory() as session:
        opening = resolve_opening(
            session, create_default_repository_provider(), period.period_start
        )
    if opening.cash is None or opening.bank is None:
        return {"CASH": None, "BANK": None}
    summary = WalletService(session_factory).get_period_summary(
        period_start=period.period_start,
        period_end=period.period_end,
        opening_cash=opening.cash,
        opening_bank=opening.bank,
    )
    return {
        balance.wallet.value: balance.expected_closing
        for balance in (summary.cash, summary.bank)
    }


def _settlement_figures(session_factory) -> Figures:
    with session_factory() as session:
        rows = session.execute(select(
            FinancialSettlement.status,
            FinancialSettlement.finance_period_start,
            FinancialSettlement.confirmed_at,
        )).all()
    counts = Counter(
        f"{status} period={start.isoformat()} "
        f"confirmed={confirmed.date().isoformat() if confirmed else '-'}"
        for status, start, confirmed in rows
    )
    return {key: {"count": count} for key, count in counts.items()}


def _outstanding_figures(session_factory, view: str, as_of: date) -> Figures:
    rows, total = OutstandingService(session_factory).get_all_outstanding(
        view=view, on_date=as_of, as_of_date=as_of, limit=None
    )
    figures = {
        row.enrollment_id: {
            "expected_tuition": row.expected_tuition,
            "paid": row.paid,
            "outstanding": row.outstanding,
            "balance_state": row.balance_state,
        }
        for row in rows
    }
    if not len(figures) == len(rows) == total:
        raise MigrationReconcileError("Outstanding list is incomplete; reconciliation stopped.")
    return figures


def _enrollment_status_figures(session_factory) -> Figures:
    with session_factory() as session:
        rows = session.execute(
            select(Enrollment.status, func.count()).group_by(Enrollment.status)
        ).all()
    return {status: {"count": count} for status, count in rows}


def _coverage_figures(session_factory, course: Figures, receivable: Figures) -> Figures:
    """Count enrollments per view and explain those no view returns."""
    reasons = Counter()
    with session_factory() as session:
        rows = session.execute(select(
            Enrollment.id, Enrollment.class_id, Enrollment.reconciled_into_enrollment_id
        )).all()
    for enrollment_id, class_id, reconciled_into in rows:
        if enrollment_id in course or enrollment_id in receivable:
            continue
        if reconciled_into is not None:
            reasons["reconciled"] += 1
        elif class_id is None:
            reasons["no_class"] += 1
        else:
            reasons["other"] += 1
    return {"ALL": {
        "enrollments": len(rows),
        "course_balances": len(course) if WHOLE_CHECK not in course else None,
        "open_receivables": len(receivable) if WHOLE_CHECK not in receivable else None,
        "not_covered": sum(reasons.values()),
        "not_covered_reconciled": reasons["reconciled"],
        "not_covered_no_class": reasons["no_class"],
        "not_covered_other": reasons["other"],
    }}


def _table_counts(connection, tables) -> dict[str, int]:
    return {
        table.name: int(
            connection.execute(select(func.count()).select_from(table)).scalar_one()
        )
        for table in tables
    }


def _compared_tables() -> list:
    return [t for t in Base.metadata.sorted_tables if t.name not in SKIPPED_TABLES]


def collect_figures(connection, as_of: date) -> dict[str, Figures]:
    """Collect every canonical figure from one side, inside its open transaction."""
    session_factory = sessionmaker(
        bind=connection,
        expire_on_commit=False,
        # Services open and close many sessions; none may end the snapshot.
        join_transaction_mode="rollback_only",
    )

    def whole(compute: Callable[[], Figures]) -> Figures:
        result = _figures(compute)
        return {WHOLE_CHECK: result} if "error" in result else result

    with CurrentUserContext(_read_only_user()):
        try:
            periods = _resolved_periods(session_factory, as_of)
            period_error = None
        except ValueError as exc:
            periods, period_error = [], {"error": type(exc).__name__}

        def by_period(compute: Callable[..., dict[str, Any]]) -> Figures:
            if period_error:
                return {WHOLE_CHECK: period_error}
            return {
                _period_id(period): _figures(
                    lambda period=period: compute(session_factory, period)
                )
                for period in periods
            }

        course = whole(lambda: _outstanding_figures(
            session_factory, OutstandingService.VIEW_COURSE_BALANCES, as_of
        ))
        receivable = whole(lambda: _outstanding_figures(
            session_factory, OutstandingService.VIEW_OPEN_RECEIVABLES, as_of
        ))
        return {
            "row_count": {
                name: {"rows": count}
                for name, count in _table_counts(connection, _compared_tables()).items()
            },
            "ledger_total": _ledger_figures(session_factory, periods),
            "wallet_period": by_period(_wallet_period),
            "wallet_shown": by_period(_wallet_shown),
            "settlement_count": _settlement_figures(session_factory),
            "outstanding_course_balances": course,
            "outstanding_open_receivables": receivable,
            "outstanding_total": whole(lambda: {"ALL": {
                "debt": OutstandingService(session_factory).get_receivable_stats(
                    on_date=as_of
                )["total_outstanding"],
            }}),
            "enrollment_status": _enrollment_status_figures(session_factory),
            "enrollment_coverage": _coverage_figures(session_factory, course, receivable),
        }


# --- Comparison -------------------------------------------------------------


def _display(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def compare_figures(
    source: dict[str, Figures], target: dict[str, Figures]
) -> list[dict[str, Any]]:
    mismatches: list[dict[str, Any]] = []
    for check, source_items in source.items():
        target_items = target[check]
        if WHOLE_CHECK in source_items or WHOLE_CHECK in target_items:
            identifiers = [WHOLE_CHECK]
        else:
            identifiers = sorted(set(source_items) | set(target_items))
        for identifier in identifiers:
            left, right = source_items.get(identifier), target_items.get(identifier)
            errors = [(side or {}).get("error") for side in (left, right)]
            if any(errors):
                mismatches.append({
                    "check": check, "id": identifier, "reason": "NOT_COMPUTABLE",
                    "source": errors[0], "target": errors[1],
                })
            elif left is None or right is None:
                mismatches.append({
                    "check": check, "id": identifier,
                    "reason": "EXTRA_IN_TARGET" if left is None else "MISSING_IN_TARGET",
                })
            else:
                mismatches.extend(
                    {
                        "check": check, "id": identifier, "reason": "DIFFERENT",
                        "field": field,
                        "source": _display(left[field]), "target": _display(right[field]),
                    }
                    for field in left if left[field] != right[field]
                )
    return mismatches


def _may_show_value(table, column) -> bool:
    return (
        isinstance(column.type, Numeric)
        or (table.name, column.name) in INTEGER_MONEY_COLUMNS
        or column.name == "status"
    )


def _normalized(column, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(column.type, Numeric):  # selected as text to avoid float rounding
        return Decimal(str(value))
    if isinstance(column.type, Boolean):
        return bool(value)
    return value


def _ordered_rows(connection, table, key) -> Iterator[Any]:
    statement = _money_select(table).order_by(key)
    result = connection.execute(
        statement, execution_options={"yield_per": BATCH_SIZE}
    )
    with result:
        yield from result.mappings()


def compare_table_rows(source, target, table) -> list[dict[str, Any]]:
    """Merge-compare one table by primary key, reading both sides in batches."""
    keys = list(table.primary_key.columns)
    if len(keys) != 1 or not isinstance(keys[0].type, Integer):
        # Text keys sort differently per database, which would break the merge.
        raise MigrationReconcileError(f"Table {table.name} has no single integer key.")
    key = keys[0].name
    mismatches: list[dict[str, Any]] = []

    def record(row_id, reason, **details):
        mismatches.append({
            "check": "row_content", "table": table.name, "id": row_id,
            "reason": reason, **details,
        })

    left_rows = _ordered_rows(source, table, table.c[key])
    right_rows = _ordered_rows(target, table, table.c[key])
    left, right = next(left_rows, None), next(right_rows, None)
    while left is not None or right is not None:
        if right is None or (left is not None and left[key] < right[key]):
            record(left[key], "MISSING_IN_TARGET")
            left = next(left_rows, None)
            continue
        if left is None or right[key] < left[key]:
            record(right[key], "EXTRA_IN_TARGET")
            right = next(right_rows, None)
            continue
        changed = []
        for column in table.columns:
            before = _normalized(column, left[column.name])
            after = _normalized(column, right[column.name])
            if before != after:
                changed.append((column, before, after))
        if changed:
            record(
                left[key], "DIFFERENT",
                columns=[column.name for column, _, _ in changed],
                values={
                    column.name: {"source": _display(before), "target": _display(after)}
                    for column, before, after in changed
                    if _may_show_value(table, column)
                },
            )
        left, right = next(left_rows, None), next(right_rows, None)
    return mismatches


# --- Orchestration ----------------------------------------------------------


@contextmanager
def _target_snapshot(engine) -> Iterator[Any]:
    """One READ ONLY, REPEATABLE READ transaction that always rolls back."""
    with engine.connect() as connection:
        connection = connection.execution_options(
            isolation_level="REPEATABLE READ", postgresql_readonly=True
        )
        transaction = connection.begin()
        try:
            mode = connection.execute(text(
                "SELECT current_setting('transaction_read_only'), "
                "current_setting('transaction_isolation')"
            )).one()
            if tuple(mode) != ("on", "repeatable read"):
                raise MigrationReconcileError("Target snapshot is not read-only.")
            yield connection
        finally:
            transaction.rollback()


@dataclass(frozen=True)
class Reconciliation:
    report: dict[str, Any]
    source_figures: dict[str, Figures]
    target_figures: dict[str, Figures]


def reconcile_databases(source: Path, **options: Any) -> dict[str, Any]:
    """The report of ``compare_databases``, which has the options."""
    return compare_databases(source, **options).report


def compare_databases(
    source: Path,
    *,
    target_url_env: str = "CM_MIGRATE_TARGET_URL",
    plain: bool = False,
    encryption_key: bytes | None = None,
    as_of: date | None = None,
    expected_source_sha256: str | None = None,
    files_dir: Path | None = None,
) -> Reconciliation:
    """Compare both databases and, with ``files_dir``, the files the target names."""
    if files_dir is not None and not Path(files_dir).is_dir():
        raise MigrationReconcileError("The files folder does not exist.")
    # Resolved once so both sides use the same cut-off even across midnight.
    as_of = as_of or get_clock().today()
    source_path = _assert_frozen_source(source)
    source_hash = _sha256(source_path)
    if expected_source_sha256 not in (None, source_hash):
        raise MigrationReconcileError("Frozen source is not the file that was loaded.")
    preflight = inspect_source_database(source_path, plain=plain, encryption_key=encryption_key)
    if preflight["status"] != "CLEAN":
        raise MigrationReconcileError("Source preflight is blocked; reconciliation did not run.")
    target_url = _target_url(target_url_env)
    expected_head = _server_head()
    skipped = [Base.metadata.tables[name] for name in sorted(SKIPPED_TABLES)]

    source_engine = _source_engine(source_path, plain=plain, encryption_key=encryption_key)
    target_engine = _target_engine(target_url)
    try:
        with (
            source_engine.connect() as source_connection,
            source_connection.begin(),
            _target_snapshot(target_engine) as target_connection,
        ):
            _verify_target_schema(target_connection, expected_head)
            source_figures = collect_figures(source_connection, as_of)
            target_figures = collect_figures(target_connection, as_of)
            mismatches = compare_figures(source_figures, target_figures)
            for table in _compared_tables():
                mismatches.extend(
                    compare_table_rows(source_connection, target_connection, table)
                )
            files = (
                None if files_dir is None
                else check_files(target_connection, Path(files_dir).resolve())
            )
            source_skipped = _table_counts(source_connection, skipped)
            target_skipped = _table_counts(target_connection, skipped)
        if _sha256(source_path) != source_hash:
            raise MigrationReconcileError("Frozen source changed during reconciliation.")
    except MigrationLoadError:
        raise
    except Exception as exc:
        # Driver errors can include connection URLs or row values.
        raise MigrationReconcileError(
            f"Reconciliation could not be completed ({type(exc).__name__})."
        ) from None
    finally:
        source_engine.dispose()
        target_engine.dispose()

    mismatches.extend(
        {
            "check": "attached_file", "kind": item.record.kind, "id": item.record.id,
            "reason": item.state,
        }
        for item in files or () if item.state != PRESENT
    )
    return Reconciliation(source_figures=source_figures, target_figures=target_figures, report={
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "schema": "centermanager-migration-reconcile/v1",
        "status": "MISMATCHED" if mismatches else "MATCHED",
        "as_of": as_of.isoformat(),
        "source_sha256": source_hash,
        "source_revision": preflight["source_revision"],
        "target_revision": expected_head,
        "items_checked": {
            **{check: len(items) for check, items in source_figures.items()},
            "row_content": sum(
                item["rows"] for item in source_figures["row_count"].values()
            ),
            "attached_file": "NOT_CHECKED" if files is None else len(files),
        },
        "enrollment_coverage": {
            "source": source_figures["enrollment_coverage"]["ALL"],
            "target": target_figures["enrollment_coverage"]["ALL"],
        },
        "skipped_tables": {
            name: {"source": source_skipped[name], "target": target_skipped[name]}
            for name in source_skipped
        },
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    })


def write_reconcile_report(report: dict[str, Any], report_dir: Path) -> tuple[Path, Path]:
    target = validate_report_directory(report_dir)
    target.mkdir(parents=True, exist_ok=True)
    json_path = target / "reconcile-report.json"
    markdown_path = target / "reconcile-report.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    coverage = report["enrollment_coverage"]
    lines = [
        "# Migration reconciliation",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Status: **{report['status']}**",
        f"- Mismatches: {report['mismatch_count']}",
        f"- As of: {report['as_of']}",
        f"- Source SHA-256: `{report['source_sha256']}`",
        f"- Source revision: `{report['source_revision']}`",
        f"- Target revision: `{report['target_revision']}`",
        "",
        "## Items checked",
        "",
        "| Check | Items |",
        "|---|---:|",
        *(f"| {name} | {count} |" for name, count in report["items_checked"].items()),
        "",
        "## Enrollment coverage",
        "",
        "| Group | Source | Target |",
        "|---|---:|---:|",
        *(
            f"| {name} | {count} | {coverage['target'][name]} |"
            for name, count in coverage["source"].items()
        ),
        "",
        "## Skipped tables",
        "",
        *(
            f"- `{name}`: {rows['source']} source row(s), {rows['target']} target row(s)"
            for name, rows in report["skipped_tables"].items()
        ),
        "",
        "## Mismatches",
        "",
        *(
            f"- `{json.dumps(entry, ensure_ascii=False, sort_keys=True)}`"
            for entry in report["mismatches"]
        ),
    ]
    if not report["mismatches"]:
        lines.append("None.")
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, markdown_path


def _finish(report: dict[str, Any], report_dir: Path, *, after_load: bool) -> int:
    """Write the report and map the outcome to an exit code."""
    try:
        paths = write_reconcile_report(report, report_dir)
    except Exception:
        paths = None
        print("Writing the reconciliation report failed.", file=sys.stderr)
    print(f"Reconciliation {report['status']}: {report['mismatch_count']} mismatch(es)")
    if report["items_checked"]["attached_file"] == "NOT_CHECKED":
        print("Attached files were NOT checked; run `files`, or give --files-dir.")
    if paths is not None:
        print(f"JSON report: {paths[0]}")
        print(f"Markdown report: {paths[1]}")
    # A mismatch outranks a report failure: the target must not be used.
    if report["mismatches"]:
        prefix = "Data WAS LOADED but reconciliation" if after_load else "Reconciliation"
        print(
            f"{prefix} found mismatches. Do not use this target database.",
            file=sys.stderr,
        )
        return 2
    return 0 if paths is not None else 3


def reconcile_after_load(
    source: Path,
    report_dir: Path,
    *,
    target_url_env: str,
    plain: bool,
    as_of: date | None,
    source_sha256: str,
) -> int:
    """Reconcile a load that has already committed."""
    try:
        report = reconcile_databases(
            source,
            target_url_env=target_url_env,
            plain=plain,
            as_of=as_of,
            expected_source_sha256=source_sha256,
        )
    except Exception as exc:
        detail = str(exc) if isinstance(exc, MigrationLoadError) else type(exc).__name__
        print(
            f"Data WAS LOADED but reconciliation did not complete: {detail} "
            "Do not use this target database until `reconcile` exits 0.",
            file=sys.stderr,
        )
        return 4
    return _finish(report, report_dir, after_load=True)


def reconcile_main(argv: list[str] | None = None) -> int:
    parser = MigrationArgumentParser(prog="python -m centermanager_migrate reconcile")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--plain", action="store_true", help="plain SQLite only; reserved for automated tests")
    parser.add_argument("--target-url-env", default="CM_MIGRATE_TARGET_URL")
    parser.add_argument("--as-of", type=date.fromisoformat, metavar="YYYY-MM-DD", help="cut-off date for both sides (default: today)")
    parser.add_argument("--files-dir", type=Path, help="folder of CM_SERVER_FILES_DIR; also check the attached files in it")
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.plain and "PYTEST_CURRENT_TEST" not in os.environ:
            raise MigrationReconcileError("--plain is reserved for automated fixture tests.")
        try:
            report_dir = prepare_load_report_directory(args.report)
        except Exception:
            raise MigrationReconcileError("Report directory is invalid or not writable.") from None
        report = reconcile_databases(
            args.source,
            target_url_env=args.target_url_env,
            plain=args.plain,
            as_of=args.as_of,
            files_dir=args.files_dir,
        )
    except Exception as exc:
        message = (
            str(exc) if isinstance(exc, MigrationLoadError)
            else f"Reconciliation failed ({type(exc).__name__}); no sensitive details were displayed."
        )
        print(message, file=sys.stderr)
        return 1
    return _finish(report, report_dir, after_load=False)
