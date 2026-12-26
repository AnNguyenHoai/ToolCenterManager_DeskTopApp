"""Bounded, query-only tuition attribution diagnostics (Phase 0B)."""
from __future__ import annotations

import csv
import io
import logging
from datetime import date, datetime, timezone
from decimal import Decimal

from centermanager.core.permission_guard import require_permission
from centermanager.dto.finance_diagnostics_dto import (
    FinanceFinding, FinanceFindingsExport, FinanceFindingsPage,
)
from centermanager.repositories.provider import (
    RepositoryProvider,
    create_default_repository_provider,
)
from centermanager.services.opening_balance import ChainProblem, chain_problems


_LOGGER = logging.getLogger(__name__)
_INCOME_RULES = ("D01", "D02")
# Enrollments as they are now, whatever the as-of date (Issues #96 and #109). Only
# listed: the PO decides what to do with each one.
_ENROLLMENT_RULES = ("D11", "D12", "D13")
# Completed sessions as they are now: their actual date decides when tuition accrues (#123).
_SESSION_RULES = ("D14",)
# Closed periods that do not continue the closed period before (FEAT-013).
_SETTLEMENT_RULES = ("D15", "D16")
_RULES = _INCOME_RULES + _ENROLLMENT_RULES + _SESSION_RULES + _SETTLEMENT_RULES
_SOURCE_VERSION = "finance-diagnostics-attribution-v1"
_EXPORT_COLUMNS = (
    "rule_id", "severity", "entity_type", "entity_id", "student_id",
    "class_id", "enrollment_id", "linked_student_id", "linked_class_id",
    "canonical_enrollment_id", "candidate_count", "observed_amount",
    "payment_date", "as_of_date", "detected_at", "source_version",
    "evidence", "review_guidance", "false_positive_note",
)


def _csv_cell(value) -> str:
    """Keep spreadsheet viewers from interpreting untrusted text as a formula."""
    if value is None:
        return ""
    cell = value.isoformat() if isinstance(value, (date, datetime)) else str(value)
    return "'" + cell if cell and (cell[0].isspace() or cell[0] in "=+-@") else cell


class FinanceDiagnosticsService:
    def __init__(self, session_factory, repository_provider: RepositoryProvider | None = None):
        self._session_factory = session_factory
        self._repository_provider = repository_provider or create_default_repository_provider()

    @staticmethod
    def _finding(rule_id: str, row, as_of_date: date, detected_at: datetime) -> FinanceFinding:
        if rule_id == "D01":
            count = int(row.candidate_count)
            evidence = f"Tuition Income has no Enrollment attribution; {count} canonical candidate(s)."
            canonical_id = None
            guidance = "Review the existing Enrollment reconciliation workflow; never auto-assign."
            false_positive = "A legitimate legacy payment may await explicit reconciliation."
        else:
            count = None
            canonical_id = row.canonical_enrollment_id
            evidence = (
                "Linked Enrollment is missing, has different Student/Class identity, "
                "or was reconciled into another Enrollment."
            )
            guidance = "Inspect Income, linked Enrollment and reconciliation lineage before correction."
            false_positive = "Historical lineage may explain an older link; verify before changing it."
        return FinanceFinding(
            rule_id=rule_id,
            source_version=_SOURCE_VERSION,
            as_of_date=as_of_date,
            detected_at=detected_at,
            severity="REVIEW" if rule_id == "D01" else "HIGH",
            entity_type="Income",
            entity_id=int(row.income_id),
            student_id=row.student_id,
            class_id=row.class_id,
            enrollment_id=row.enrollment_id,
            observed_amount=Decimal(str(row.amount)),
            payment_date=row.payment_date,
            evidence=evidence,
            review_guidance=guidance,
            false_positive_note=false_positive,
            candidate_count=count,
            canonical_enrollment_id=canonical_id,
            linked_student_id=None if rule_id == "D01" else row.linked_student_id,
            linked_class_id=None if rule_id == "D01" else row.linked_class_id,
        )

    @staticmethod
    def _enrollment_finding(rule_id: str, row, as_of_date: date, detected_at: datetime) -> FinanceFinding:
        if rule_id == "D11":
            evidence = "Học sinh đã lưu trữ nhưng ghi danh này còn ACTIVE nên vẫn phát sinh học phí."
            guidance = (
                "Kiểm tra học sinh còn học không. Nếu đã nghỉ, kích hoạt lại rồi lưu trữ lại "
                "học sinh để kết thúc ghi danh; học phí đã phát sinh cần xem riêng."
            )
            false_positive = "Có thể lưu trữ nhầm một học sinh đang học."
        elif rule_id == "D13":
            excess = Decimal(str(row.excess)).quantize(Decimal("0.01"))
            evidence = f"Đã hoàn nhiều hơn số tiền thật đã thu {excess:,.2f} VND."
            guidance = "So các lần thu, giảm giá và hoàn của ghi danh; PO quyết định cách xử lý."
            false_positive = "Có thể một khoản thu đã bị hủy hoặc xóa sau khi hoàn."
        else:
            evidence = (
                f"Hợp đồng {row.planned_sessions} buổi, nhưng phạm vi buổi {row.first_session}–"
                f"{row.last_session} có {row.covered_sessions} buổi không bị hủy hoặc kết thúc "
                "bằng một buổi đã hủy."
            )
            guidance = "So với lịch dạy và các buổi đã hủy của lớp; PO quyết định cách xử lý."
            false_positive = "Buổi có thể đã bị hủy trước khi quy tắc buổi dạy thay được áp dụng."
        return FinanceFinding(
            rule_id=rule_id,
            source_version=_SOURCE_VERSION,
            as_of_date=as_of_date,
            detected_at=detected_at,
            severity="REVIEW" if rule_id == "D12" else "HIGH",
            entity_type="Enrollment",
            entity_id=int(row.enrollment_id),
            student_id=row.student_id,
            class_id=row.class_id,
            enrollment_id=int(row.enrollment_id),
            observed_amount=excess if rule_id == "D13" else None,
            payment_date=None,
            evidence=evidence,
            review_guidance=guidance,
            false_positive_note=false_positive,
        )

    @staticmethod
    def _session_finding(rule_id: str, row, as_of_date: date, detected_at: datetime) -> FinanceFinding:
        return FinanceFinding(
            rule_id=rule_id,
            source_version=_SOURCE_VERSION,
            as_of_date=as_of_date,
            detected_at=detected_at,
            severity="REVIEW",
            entity_type="Session",
            entity_id=int(row.session_id),
            student_id=None,
            class_id=row.class_id,
            enrollment_id=None,
            observed_amount=None,
            payment_date=None,
            evidence=(
                f"Lớp {row.class_name}, buổi #{row.session_number}: lịch ngày "
                f"{row.scheduled_date:%d/%m/%Y} nhưng ngày dạy thực tế là {row.actual_date:%d/%m/%Y}."
            ),
            review_guidance=(
                "Học phí của buổi được tính vào ngày dạy thực tế. Mở buổi học, chọn sửa và "
                "nhập đúng ngày nếu ngày này sai."
            ),
            false_positive_note="Buổi có thể đã được dạy bù cách ngày theo lịch hơn 7 ngày.",
        )

    @staticmethod
    def _settlement_finding(
        rule_id: str, problem: ChainProblem, as_of_date: date, detected_at: datetime
    ) -> FinanceFinding:
        # No amounts: this page needs only finance.view, the balances finance.settlement.view.
        if rule_id == "D15":
            evidence = (
                f"Kỳ {problem.period} đã chốt với số dư đầu kỳ ({', '.join(problem.wallets)}) "
                f"khác số thực tế cuối kỳ {problem.previous_period}."
            )
            guidance = (
                "So hai kỳ ở trang Settlement. Muốn sửa thì mở lại lần lượt từ kỳ chốt "
                "gần nhất về, rồi chốt lại theo thứ tự."
            )
            false_positive = "Có thể tiền đã được nộp hoặc rút ngoài sổ giữa hai kỳ."
        else:
            evidence = (
                f"Kỳ {problem.period} đã chốt khi kỳ liền trước chưa chốt; "
                f"kỳ đã chốt gần nhất trước đó là {problem.previous_period}."
            )
            guidance = (
                "Mở lại lần lượt từ kỳ chốt gần nhất về, chốt kỳ còn mở rồi chốt lại "
                "các kỳ sau theo thứ tự."
            )
            false_positive = "Có thể cấu hình kỳ đã đổi sau khi chốt."
        return FinanceFinding(
            rule_id=rule_id,
            source_version=_SOURCE_VERSION,
            as_of_date=as_of_date,
            detected_at=detected_at,
            severity="HIGH",
            entity_type="FinancialSettlement",
            entity_id=problem.settlement_id,
            student_id=None,
            class_id=None,
            enrollment_id=None,
            observed_amount=None,
            payment_date=None,
            evidence=evidence,
            review_guidance=guidance,
            false_positive_note=false_positive,
        )

    def _settlement_problems(self, session, rule_id: str) -> list[ChainProblem]:
        """One row per closed period is read, so this needs no page of its own."""
        confirmed = self._repository_provider.financial_settlements(session).list_confirmed()
        return [
            problem for problem in chain_problems(confirmed)
            if bool(problem.wallets) == (rule_id == "D15")
        ]

    def _count(self, session, repo, rule_id: str, as_of_date: date) -> int:
        if rule_id in _SETTLEMENT_RULES:
            return len(self._settlement_problems(session, rule_id))
        if rule_id in _ENROLLMENT_RULES:
            return self._repository_provider.enrollments(session).count_diagnostic_cases(rule_id)
        if rule_id in _SESSION_RULES:
            return self._repository_provider.sessions(session).count_suspect_actual_dates()
        return repo.count_tuition_attribution_cases(rule_id, as_of_date)

    @staticmethod
    def _validate_scope(as_of_date: date, rule_id: str | None) -> tuple[str, ...]:
        if not isinstance(as_of_date, date) or isinstance(as_of_date, datetime):
            raise ValueError("as_of_date must be a date.")
        if rule_id is not None and rule_id not in _RULES:
            raise ValueError("Unsupported diagnostics rule.")
        return (rule_id,) if rule_id else _RULES

    def _read_rows(self, session, repo, selected, counts, as_of_date, detected_at, offset, limit):
        findings = []
        for code in selected:
            count = counts[code]
            if offset >= count:
                offset -= count
                continue
            size = min(limit - len(findings), count - offset)
            if code in _ENROLLMENT_RULES:
                rows = self._repository_provider.enrollments(session).list_diagnostic_cases(
                    code, offset=offset, limit=size
                )
                finding = self._enrollment_finding
            elif code in _SESSION_RULES:
                rows = self._repository_provider.sessions(session).list_suspect_actual_dates(
                    offset=offset, limit=size
                )
                finding = self._session_finding
            elif code in _SETTLEMENT_RULES:
                rows = self._settlement_problems(session, code)[offset:offset + size]
                finding = self._settlement_finding
            else:
                rows = repo.list_tuition_attribution_cases(
                    code, as_of_date, offset=offset, limit=size
                )
                finding = self._finding
            findings.extend(finding(code, row, as_of_date, detected_at) for row in rows)
            offset = 0
            if len(findings) == limit:
                break
        return findings

    @require_permission("finance.view")
    def get_findings(
        self, *, as_of_date: date, rule_id: str | None = None,
        page: int = 1, per_page: int = 50,
    ) -> FinanceFindingsPage:
        selected = self._validate_scope(as_of_date, rule_id)
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            raise ValueError("page must be a positive integer.")
        if isinstance(per_page, bool) or not isinstance(per_page, int) or not 1 <= per_page <= 100:
            raise ValueError("per_page must be between 1 and 100.")

        detected_at = datetime.now(timezone.utc)
        try:
            with self._session_factory() as session:
                repo = self._repository_provider.incomes(session)
                with repo.query_only():
                    with session.no_autoflush:
                        counts = {
                            code: self._count(session, repo, code, as_of_date)
                            for code in selected
                        }
                        findings = self._read_rows(
                            session, repo, selected, counts, as_of_date, detected_at,
                            (page - 1) * per_page, per_page,
                        )
            return FinanceFindingsPage(
                state="OK", as_of_date=as_of_date, detected_at=detected_at,
                source_version=_SOURCE_VERSION, page=page, per_page=per_page,
                total_count=sum(counts.values()), counts_by_rule=counts,
                findings=tuple(findings),
            )
        except Exception as exc:
            # Do not log SQL parameters or student/family data. An error is never
            # presented as an empty, valid diagnostics result.
            _LOGGER.error("Finance diagnostics failed: %s", type(exc).__name__)
            return FinanceFindingsPage(
                state="ERROR", as_of_date=as_of_date, detected_at=detected_at,
                source_version=_SOURCE_VERSION, page=page, per_page=per_page,
                total_count=None, counts_by_rule={}, findings=(),
                error_code="DIAGNOSTICS_READ_FAILED",
            )

    @require_permission("finance.view")
    def export_findings_csv(
        self, *, as_of_date: date, rule_id: str | None = None, max_rows: int = 10000,
    ) -> FinanceFindingsExport:
        """Export bounded pages from one guarded session; never return a short page."""
        selected = self._validate_scope(as_of_date, rule_id)
        if isinstance(max_rows, bool) or not isinstance(max_rows, int) or not 1 <= max_rows <= 10000:
            raise ValueError("max_rows must be between 1 and 10000.")
        detected_at = datetime.now(timezone.utc)
        try:
            with self._session_factory() as session:
                repo = self._repository_provider.incomes(session)
                with repo.query_only():
                    with session.no_autoflush:
                        counts = {
                            code: self._count(session, repo, code, as_of_date)
                            for code in selected
                        }
                        total = sum(counts.values())
                        if total > max_rows:
                            return FinanceFindingsExport(
                                state="LIMIT_EXCEEDED", as_of_date=as_of_date,
                                detected_at=detected_at, source_version=_SOURCE_VERSION,
                                total_count=total, counts_by_rule=counts, csv_text=None,
                                error_code="EXPORT_ROW_LIMIT_EXCEEDED",
                            )
                        output = io.StringIO(newline="")
                        writer = csv.writer(output, lineterminator="\n")
                        writer.writerow(_EXPORT_COLUMNS)
                        for offset in range(0, total, 100):
                            findings = self._read_rows(
                                session, repo, selected, counts, as_of_date, detected_at,
                                offset, min(100, total - offset),
                            )
                            if len(findings) != min(100, total - offset):
                                raise RuntimeError("Diagnostics rows changed during export")
                            for finding in findings:
                                writer.writerow([
                                    _csv_cell(getattr(finding, column))
                                    for column in _EXPORT_COLUMNS
                                ])
            return FinanceFindingsExport(
                state="OK", as_of_date=as_of_date, detected_at=detected_at,
                source_version=_SOURCE_VERSION, total_count=total,
                counts_by_rule=counts, csv_text=output.getvalue(),
            )
        except Exception as exc:
            _LOGGER.error("Finance diagnostics export failed: %s", type(exc).__name__)
            return FinanceFindingsExport(
                state="ERROR", as_of_date=as_of_date, detected_at=detected_at,
                source_version=_SOURCE_VERSION, total_count=None,
                counts_by_rule={}, csv_text=None,
                error_code="DIAGNOSTICS_EXPORT_FAILED",
            )
