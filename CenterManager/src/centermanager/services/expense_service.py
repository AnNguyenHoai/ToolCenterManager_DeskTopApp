# -*- coding: utf-8 -*-
import csv
import io
import logging
import os
import tempfile
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Optional, List, Tuple

from centermanager.core.clock import get_clock
from centermanager.core.spreadsheet_text import text_cell
from centermanager.core.wallet import WalletMappingError, canonical_wallet_value
from centermanager.models.expense import Expense
from centermanager.repositories.provider import RepositoryProvider, create_default_repository_provider
from centermanager.services.expense_timeline_service import ExpenseTimelineService
from centermanager.services.finance_csv_vouchers import VoucherExport, voucher_csv_fields, write_voucher_zip
from centermanager.services.finance_ledger_guard import FinanceLedgerGuard, FinancePeriodClosedError
from centermanager.services.permission_service import PermissionService
from centermanager.services.audit_service import AuditService
from centermanager.services.recovery_change_outbox import mirror_after_successful_commit
from centermanager.core.permission_guard import require_permission
from centermanager.core.current_user import get_current_user
from centermanager.events.event_bus import EventBus
from centermanager.events.finance_events import FinanceDataChanged

logger = logging.getLogger(__name__)


class ExpenseValidationError(Exception):
    pass


class ExpenseNotFoundError(Exception):
    pass


class ExpenseService:
    """Expense application service.

    Funding source (FEAT-001, PO decision 2026-11-04):

    * COMPANY (CASH/BANK company wallet): realized immediately (``Completed``).
    * PERSONAL (employee advance): ``Pending`` ("CHƯA HOÀN TRẢ") and not a
      company outflow until :meth:`reimburse_expense` posts it from a company
      wallet on the reimbursement date ("ĐÃ HOÀN TRẢ").
    * Legacy rows with no ``funding_source`` keep their previous behavior.

    Completed records are realized ledger postings and therefore require a
    unique canonical FinancePeriod, may not be future-dated, and cannot mutate
    a closed period.
    """

    PERSONAL_METHOD_ALIASES = ("PERSONAL", "TÀI KHOẢN CÁ NHÂN", "TK CÁ NHÂN")

    def __init__(self, session_factory: Any, timeline_service: ExpenseTimelineService,
                 permission_service: PermissionService,
                 repository_provider: Optional[RepositoryProvider] = None,
                 event_bus: Optional[EventBus] = None,
                 audit_service: Optional[AuditService] = None):
        self._session_factory = session_factory
        self._timeline_service = timeline_service
        self._permission_service = permission_service
        self._repository_provider = repository_provider or create_default_repository_provider()
        self._event_bus = event_bus
        self._audit_service = audit_service or AuditService(
            session_factory,
            repository_provider=self._repository_provider,
        )

    def set_event_bus(self, event_bus: EventBus) -> None:
        self._event_bus = event_bus

    def _publish_finance_change(self, action: str, expense_id: int) -> None:
        if self._event_bus is not None:
            try:
                self._event_bus.publish(FinanceDataChanged(entity="expense", action=action, entity_id=expense_id))
            except Exception:
                logger.exception("Expense %s committed but FinanceDataChanged publish failed", expense_id)

    def _log_timeline_best_effort(self, **kwargs) -> None:
        try:
            self._timeline_service.log_event(**kwargs)
        except Exception:
            logger.exception("Expense committed but timeline projection failed")

    @staticmethod
    def _audit_snapshot(expense: Expense) -> dict:
        return {
            "category": expense.category,
            "description": expense.description,
            "amount": str(expense.amount),
            "payment_method": expense.payment_method,
            "payment_date": expense.payment_date.isoformat() if expense.payment_date else None,
            "finance_period_id": expense.finance_period_id,
            "paid_by": expense.paid_by,
            "status": expense.status,
            "note": expense.note,
            "funding_source": expense.funding_source,
            "incurred_date": expense.incurred_date.isoformat() if expense.incurred_date else None,
            "deleted_at": expense.deleted_at.isoformat() if expense.deleted_at else None,
        }

    def _record_audit(
        self,
        session,
        expense: Expense,
        action: str,
        *,
        old_values: Optional[dict] = None,
        new_values: Optional[dict] = None,
    ) -> None:
        self._audit_service.record_in_session(
            session,
            action=action,
            module="finance",
            target_type="expense",
            target_id=expense.id,
            target_name=f"Expense #{expense.id}",
            details={"old_values": old_values, "new_values": new_values},
            actor=get_current_user(),
            entity_type="Expense",
            entity_id=expense.id,
            summary=f"{action}: Expense#{expense.id}",
        )
        from centermanager.services.recovery_change_outbox import record_for_active_write
        record_for_active_write(
            session, module="finance", action=action,
            entity_type="Expense", entity_id=expense.id,
            summary_args={"expense_id": expense.id},
        )

    def _normalize_text(self, text: Optional[str]) -> Optional[str]:
        if text is None:
            return None
        stripped = text.strip()
        return stripped if stripped else None

    def _validate_amount(self, amount: Decimal | float | int | str) -> Decimal:
        try:
            normalized = Decimal(str(amount))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ExpenseValidationError("Amount must be a valid number") from exc
        if not normalized.is_finite() or normalized <= 0:
            raise ExpenseValidationError("Amount must be greater than 0")
        return normalized

    @staticmethod
    def _submission_key(value):
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 120:
            raise ExpenseValidationError("Invalid expense submission key")
        return value.strip()

    @staticmethod
    def _same_expense(existing, *, category, description, amount, payment_method,
                      payment_date, paid_by, status, note, funding_source):
        from decimal import Decimal
        return (
            existing.deleted_at is None
            and existing.category == category
            and existing.description == description
            and Decimal(str(existing.amount)) == Decimal(str(amount))
            and existing.payment_method == payment_method
            and existing.payment_date == payment_date
            and existing.paid_by == paid_by
            and existing.status == status
            and existing.note == note
            and existing.funding_source == funding_source
        )


    def _validate_category(self, category: str) -> str:
        valid = ["Teacher Salary", "Office Rent", "Electricity", "Water", "Internet", "Equipment", "Marketing", "Office Supply", "Maintenance", "Transportation", "Other"]
        if category not in valid:
            raise ExpenseValidationError(f"Category must be one of: {', '.join(valid)}")
        return category

    def _validate_payment_date(self, payment_date):
        if payment_date is None:
            raise ExpenseValidationError("Payment date is required.")
        return payment_date

    def _validate_payment_method(self, method: str) -> str:
        try:
            return canonical_wallet_value(method)
        except WalletMappingError as exc:
            raise ExpenseValidationError(str(exc)) from exc

    def _validate_status(self, status: str) -> str:
        mapping = {"ĐÃ HOÀN TRẢ": "Completed", "CHƯA HOÀN TRẢ": "Pending", "Completed": "Completed", "Pending": "Pending"}
        value = mapping.get(status, status)
        if value not in {"Completed", "Pending"}:
            raise ExpenseValidationError("Invalid expense status.")
        return value

    @classmethod
    def is_personal_method(cls, method: Optional[str]) -> bool:
        if not isinstance(method, str):
            return False
        normalized = method.strip().casefold()
        return normalized in {alias.casefold() for alias in cls.PERSONAL_METHOD_ALIASES}

    def _classify_new_expense(self, payment_method: str, status: Optional[str]):
        """Return (funding_source, payment_method, status) for a new Expense."""
        if self.is_personal_method(payment_method):
            if status is not None and self._validate_status(status) != "Pending":
                raise ExpenseValidationError(
                    "Khoản chi bằng TK cá nhân được ghi là CHƯA HOÀN TRẢ; "
                    "dùng thao tác Hoàn trả khi công ty trả lại tiền."
                )
            return Expense.FUNDING_PERSONAL, Expense.PERSONAL_PAYMENT_METHOD, "Pending"
        wallet = self._validate_payment_method(payment_method)
        if status is not None and self._validate_status(status) != "Completed":
            raise ExpenseValidationError(
                "Khoản chi bằng ví công ty luôn được tính là đã chi (Completed)."
            )
        return Expense.FUNDING_COMPANY, wallet, "Completed"

    def _validate_funding_update(self, expense: Expense) -> None:
        """Enforce the funding-source state machine after field updates."""
        if expense.funding_source == Expense.FUNDING_COMPANY:
            if self.is_personal_method(expense.payment_method):
                raise ExpenseValidationError("Không thể đổi khoản chi ví công ty sang TK cá nhân.")
            if expense.status != "Completed":
                raise ExpenseValidationError("Khoản chi bằng ví công ty luôn được tính là đã chi (Completed).")
        elif expense.funding_source == Expense.FUNDING_PERSONAL:
            if expense.status == "Pending":
                if expense.payment_method != Expense.PERSONAL_PAYMENT_METHOD:
                    raise ExpenseValidationError(
                        "Khoản chi TK cá nhân chưa hoàn trả không có ví công ty; dùng thao tác Hoàn trả."
                    )
            elif self.is_personal_method(expense.payment_method):
                raise ExpenseValidationError("Khoản chi đã hoàn trả phải có ví công ty (CASH/BANK).")
        elif self.is_personal_method(expense.payment_method):
            raise ExpenseValidationError("Không thể đổi khoản chi cũ sang TK cá nhân.")

    def _validate_update_payment_method(self, method: str) -> str:
        if self.is_personal_method(method):
            return Expense.PERSONAL_PAYMENT_METHOD
        return self._validate_payment_method(method)

    def _resolve_posting_period_id(self, session, payment_date: date, status: str) -> Optional[int]:
        if status == "Completed" and payment_date > get_clock().today():
            raise ExpenseValidationError("Completed expense cannot have a future payment date.")
        repo = self._repository_provider.finance_periods(session)
        try:
            period = repo.get_unique_effective(payment_date)
        except ValueError as exc:
            raise ExpenseValidationError(str(exc)) from exc
        if status == "Completed" and period is None:
            raise ExpenseValidationError(
                f"No FinancePeriod configuration covers {payment_date.isoformat()}."
            )
        return period.id if period is not None else None

    def _lock_ledger(self, session, dates) -> None:
        """Keep the periods of these dates from being closed until this transaction ends."""
        self._repository_provider.finance_periods(session).lock_ledger(dates)

    def _lock_for_change(
        self, session, repo, expense: Optional[Expense], new_date: Optional[date] = None
    ) -> None:
        """Lock the periods the change touches, then the row as it is now."""
        if expense is None:
            return
        posted = expense.payment_date
        self._lock_ledger(session, {posted, new_date} - {None})
        repo.lock_current(expense)
        if expense.payment_date != posted:
            # Its new period is not locked; the user has not seen the change either.
            raise ExpenseValidationError(
                "Another user has just moved this expense to another date. Reload and try again."
            )

    def _ensure_date_mutable(self, session, payment_date: date) -> None:
        try:
            FinanceLedgerGuard.ensure_date_mutable(
                session, self._repository_provider, payment_date
            )
        except (FinancePeriodClosedError, ValueError) as exc:
            raise ExpenseValidationError(str(exc)) from exc

    @require_permission("finance.expense.create")
    def create_expense(self, category: str, description: str, amount: Decimal | float, payment_method: str,
                       payment_date: date, paid_by: Optional[str] = None, status: Optional[str] = None,
                       note: Optional[str] = None, idempotency_key: Optional[str] = None) -> Expense:
        idempotency_key = self._submission_key(idempotency_key)
        category = self._validate_category(category)
        description = self._normalize_text(description)
        if not description:
            raise ExpenseValidationError("Description is required")
        amount = self._validate_amount(amount)
        funding_source, payment_method, status = self._classify_new_expense(payment_method, status)
        payment_date = self._validate_payment_date(payment_date)
        if funding_source == Expense.FUNDING_PERSONAL and payment_date > get_clock().today():
            raise ExpenseValidationError("Ngày chi bằng TK cá nhân không được ở tương lai.")
        paid_by = self._normalize_text(paid_by) or (get_current_user().full_name if get_current_user() else "System")
        note = self._normalize_text(note)
        with self._session_factory() as session:
            repo = self._repository_provider.expenses(session)
            if idempotency_key is not None:
                repo.lock_submission(idempotency_key)
                previous = repo.get_by_idempotency_key(idempotency_key)
                if previous is not None:
                    if not self._same_expense(
                        previous, category=category, description=description,
                        amount=amount, payment_method=payment_method,
                        payment_date=payment_date, paid_by=paid_by,
                        status=status, note=note, funding_source=funding_source,
                    ):
                        raise ExpenseValidationError(
                            "Expense submission key was already used with different details"
                        )
                    return previous
            self._lock_ledger(session, [payment_date])
            period_id = self._resolve_posting_period_id(session, payment_date, status)
            if status == "Completed":
                self._ensure_date_mutable(session, payment_date)
            repo = self._repository_provider.expenses(session)
            expense = Expense(category=category, description=description, amount=amount, payment_method=payment_method,
                              payment_date=payment_date, finance_period_id=period_id,
                              paid_by=paid_by, status=status, note=note,
                              funding_source=funding_source,
                              idempotency_key=idempotency_key,
                              incurred_date=payment_date if funding_source == Expense.FUNDING_PERSONAL else None)
            repo.add(expense)
            repo.flush()
            self._record_audit(
                session,
                expense,
                "CREATE",
                new_values=self._audit_snapshot(expense),
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(expense)
            expense_id = expense.id
            self._log_timeline_best_effort(expense_id=expense_id, event_type="ExpenseCreated", title=f"Expense Created: {category}",
                                           description=f"Amount: {amount:,.0f} VND, Method: {payment_method}", metadata={"category": category, "amount": str(amount)})
            self._publish_finance_change("created", expense_id)
            return expense

    @require_permission("finance.view")
    def get_expense(self, expense_id: int) -> Expense:
        with self._session_factory() as session:
            expense = self._repository_provider.expenses(session).get_by_id(expense_id)
            if not expense:
                raise ExpenseNotFoundError(f"Expense {expense_id} not found")
            return expense

    @require_permission("finance.view")
    def list_expenses(self, category: Optional[str] = None, payment_method: Optional[str] = None,
                      status: Optional[str] = None, date_from: Optional[date] = None,
                      date_to: Optional[date] = None, search_text: Optional[str] = None,
                      page: int = 1, per_page: int = 20,
                      finance_period_start: Optional[date] = None,
                      sort_by: str = "payment_date", ascending: bool = False,
                      realized_only: bool = False) -> Tuple[List[Expense], int]:
        page = max(1, int(page)); per_page = max(1, int(per_page)); offset = (page - 1) * per_page
        with self._session_factory() as session:
            repo = self._repository_provider.expenses(session)
            kwargs = dict(category=category, payment_method=payment_method, status=status,
                          date_from=date_from, date_to=date_to, search_text=search_text,
                          finance_period_start=finance_period_start, realized_only=realized_only)
            return (repo.list_active(offset=offset, limit=per_page, sort_by=sort_by, ascending=ascending, **kwargs),
                    repo.count_active(**kwargs))

    @require_permission("finance.view")
    def sum_expenses(
        self,
        category: Optional[str] = None,
        payment_method: Optional[str] = None,
        status: Optional[str] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        search_text: Optional[str] = None,
        finance_period_start: Optional[date] = None,
        realized_only: bool = False,
    ):
        with self._session_factory() as session:
            repo = self._repository_provider.expenses(session)
            return repo.sum_filtered_amount(
                category=category,
                payment_method=payment_method,
                status=status,
                date_from=date_from,
                date_to=date_to,
                search_text=search_text,
                finance_period_start=finance_period_start,
                realized_only=realized_only,
            )

    @require_permission("finance.view")
    def aggregate_by_payment_method(
        self, *, date_from: date, date_to: date,
        finance_period_start: Optional[date] = None,
    ):
        """Complete realized Expense totals for an exact reporting range."""
        with self._session_factory() as session:
            return self._repository_provider.expenses(
                session
            ).aggregate_realized_amounts_by_payment_method(
                date_from=date_from, date_to=date_to,
                finance_period_start=finance_period_start,
                realized_only=True,
            )

    @require_permission("finance.view")
    def export_expenses_csv(self, destination: str, **filters) -> int:
        """Write the filtered expenses to a file on this computer; return their number."""
        csv_text, count = self.export_expenses_csv_text(**filters)
        self.write_csv_file(destination, csv_text)
        return count

    @require_permission("finance.view")
    def read_voucher_export(self, category: Optional[str] = None,
                            payment_method: Optional[str] = None, status: Optional[str] = None,
                            date_from: Optional[date] = None, date_to: Optional[date] = None,
                            search_text: Optional[str] = None, finance_period_start: Optional[date] = None,
                            sort_by: str = "payment_date", ascending: bool = False) -> VoucherExport:
        """The filtered expenses as CSV with their vouchers, from one read."""
        with self._session_factory() as session:
            repo = self._repository_provider.expenses(session)
            kwargs = dict(category=category, payment_method=payment_method, status=status,
                          date_from=date_from, date_to=date_to, search_text=search_text,
                          finance_period_start=finance_period_start, realized_only=False)
            total = repo.count_active(**kwargs)
            rows = repo.list_active(offset=0, limit=max(total, 1), sort_by=sort_by,
                                    ascending=ascending, **kwargs) if total else []
            vouchers_by_id = self._repository_provider.finance_attachments(
                session
            ).list_active_for("EXPENSE", (row.id for row in rows))
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["Transaction ID", "Date", "Category", "Description", "Amount", "Payment Method", "Paid By", "Status", "Note", "Voucher Count", "Voucher Filenames", "Voucher SHA256"])
        for expense in rows:
            writer.writerow([expense.id, expense.payment_date.isoformat(), text_cell(expense.category),
                             text_cell(expense.description or ""),
                             f"{expense.amount:.2f}", text_cell(expense.payment_method),
                             text_cell(expense.paid_by or ""),
                             expense.status, text_cell(expense.note or ""),
                             *voucher_csv_fields(vouchers_by_id.get(expense.id, []))])
        return VoucherExport("EXPENSE", output.getvalue(), total, vouchers_by_id)

    @require_permission("finance.view")
    def export_expenses_csv_text(self, **filters) -> Tuple[str, int]:
        """Content of the CSV export and its number of expenses, without any file."""
        export = self.read_voucher_export(**filters)
        return export.csv_text, export.count

    @staticmethod
    def write_csv_file(destination: str, csv_text: str) -> None:
        """Replace the file only once the whole content is written."""
        if not destination.lower().endswith(".csv"):
            destination += ".csv"
        directory = os.path.dirname(os.path.abspath(destination))
        fd, temp_path = tempfile.mkstemp(prefix=".expense_export_", suffix=".csv", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as handle:
                handle.write(csv_text)
            os.replace(temp_path, destination)
        except Exception:
            try: os.unlink(temp_path)
            except OSError: pass
            raise

    @require_permission("finance.view")
    def export_expenses_zip(self, destination: str, **filters) -> int:
        """Export Expense CSV and verified original vouchers into one portable ZIP."""
        export = self.read_voucher_export(**filters)
        write_voucher_zip(destination, export.csv_text, export.entity_type, export.vouchers)
        return export.count

    @require_permission("finance.expense.update")
    def update_expense(self, expense_id: int, category: Optional[str] = None, description: Optional[str] = None,
                       amount: Optional[Decimal | float] = None, payment_method: Optional[str] = None,
                       payment_date: Optional[date] = None, paid_by: Optional[str] = None,
                       status: Optional[str] = None, note: Optional[str] = None) -> Expense:
        with self._session_factory() as session:
            repo = self._repository_provider.expenses(session)
            expense = repo.get_by_id_including_deleted(expense_id)
            self._lock_for_change(session, repo, expense, payment_date)
            if not expense or expense.deleted_at is not None:
                raise ExpenseNotFoundError(f"Expense {expense_id} not found or deleted")

            before = self._audit_snapshot(expense)
            original_date = expense.payment_date
            original_status = expense.status
            # EXP-01: an already reimbursed personal advance has a realized
            # company-wallet posting. Ordinary Edit may not reverse it back to
            # a Pending/Personal advance; reversal requires a dedicated,
            # audited accounting operation.
            if (expense.funding_source == Expense.FUNDING_PERSONAL
                    and original_status == "Completed"
                    and status is not None and self._validate_status(status) != "Completed"):
                raise ExpenseValidationError(
                    "A reimbursed personal advance cannot be made Pending by Edit"
                )
            if original_status == "Completed":
                self._ensure_date_mutable(session, original_date)

            changes = []
            updates = [("category", category, self._validate_category), ("description", description, self._normalize_text),
                       ("amount", amount, self._validate_amount), ("payment_method", payment_method, self._validate_update_payment_method),
                       ("payment_date", payment_date, self._validate_payment_date), ("paid_by", paid_by, self._normalize_text),
                       ("status", status, self._validate_status), ("note", note, self._normalize_text)]
            for field, value, validator in updates:
                if value is None: continue
                new_value = validator(value)
                if field == "description" and not new_value:
                    raise ExpenseValidationError("Description cannot be empty")
                old_value = getattr(expense, field)
                if old_value != new_value:
                    changes.append(f"{field}: {old_value} -> {new_value}")
                    setattr(expense, field, new_value)
            if not changes:
                return expense

            self._validate_funding_update(expense)
            if expense.funding_source == Expense.FUNDING_PERSONAL and expense.status == "Pending":
                if expense.payment_date > get_clock().today():
                    raise ExpenseValidationError("Ngày chi bằng TK cá nhân không được ở tương lai.")
                expense.incurred_date = expense.payment_date
            new_period_id = self._resolve_posting_period_id(session, expense.payment_date, expense.status)
            if expense.status == "Completed":
                self._ensure_date_mutable(session, expense.payment_date)
            if expense.finance_period_id != new_period_id:
                changes.append(f"finance_period_id: {expense.finance_period_id} -> {new_period_id}")
                expense.finance_period_id = new_period_id
            self._record_audit(
                session,
                expense,
                "UPDATE",
                old_values=before,
                new_values=self._audit_snapshot(expense),
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(expense)
            self._log_timeline_best_effort(expense_id=expense.id, event_type="ExpenseUpdated", title="Expense Updated",
                                           description="; ".join(changes), metadata={"changes": changes})
            self._publish_finance_change("updated", expense.id)
            return expense

    @require_permission("finance.expense.update")
    def reimburse_expense(self, expense_id: int, wallet: str, reimbursement_date: date) -> Expense:
        """Post a personal advance as a company outflow ("ĐÃ HOÀN TRẢ").

        The company wallet used to repay the employee becomes the Expense
        wallet and the reimbursement date becomes the realized payment date;
        the original spend date stays in ``incurred_date``.
        """
        if self.is_personal_method(wallet):
            raise ExpenseValidationError("Hoàn trả phải chọn ví công ty (CASH hoặc BANK).")
        wallet = self._validate_payment_method(wallet)
        reimbursement_date = self._validate_payment_date(reimbursement_date)
        with self._session_factory() as session:
            repo = self._repository_provider.expenses(session)
            expense = repo.get_by_id_including_deleted(expense_id)
            self._lock_for_change(session, repo, expense, reimbursement_date)
            if not expense or expense.deleted_at is not None:
                raise ExpenseNotFoundError(f"Expense {expense_id} not found or deleted")
            if expense.funding_source != Expense.FUNDING_PERSONAL or expense.status != "Pending":
                raise ExpenseValidationError("Chỉ khoản chi TK cá nhân ở trạng thái CHƯA HOÀN TRẢ mới được hoàn trả.")
            incurred = expense.incurred_date or expense.payment_date
            if reimbursement_date < incurred:
                raise ExpenseValidationError("Ngày hoàn trả không được trước ngày chi.")
            before = self._audit_snapshot(expense)
            period_id = self._resolve_posting_period_id(session, reimbursement_date, "Completed")
            self._ensure_date_mutable(session, reimbursement_date)
            expense.incurred_date = incurred
            expense.payment_method = wallet
            expense.payment_date = reimbursement_date
            expense.status = "Completed"
            expense.finance_period_id = period_id
            self._record_audit(
                session,
                expense,
                "REIMBURSE",
                old_values=before,
                new_values=self._audit_snapshot(expense),
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(expense)
            self._log_timeline_best_effort(
                expense_id=expense.id, event_type="ExpenseReimbursed", title="Expense Reimbursed",
                description=f"Hoàn trả {expense.amount:,.0f} VND từ {wallet} ngày {reimbursement_date.isoformat()}",
                metadata={"wallet": wallet, "reimbursement_date": reimbursement_date.isoformat(),
                          "incurred_date": incurred.isoformat()},
            )
            self._publish_finance_change("reimbursed", expense.id)
            return expense

    @require_permission("finance.expense.delete")
    def delete_expense(self, expense_id: int) -> None:
        with self._session_factory() as session:
            repo = self._repository_provider.expenses(session)
            expense = repo.get_by_id_including_deleted(expense_id)
            self._lock_for_change(session, repo, expense)
            if not expense or expense.deleted_at is not None:
                raise ExpenseNotFoundError(f"Expense {expense_id} not found or already deleted")
            if expense.status == "Completed":
                self._ensure_date_mutable(session, expense.payment_date)
            category, amount = expense.category, expense.amount
            before = self._audit_snapshot(expense)
            repo.soft_delete(expense)
            self._record_audit(
                session,
                expense,
                "DELETE",
                old_values=before,
                new_values=self._audit_snapshot(expense),
            )
            session.commit()
            mirror_after_successful_commit(session)
            self._log_timeline_best_effort(expense_id=expense_id, event_type="ExpenseDeleted", title="Expense Deleted",
                                           description=f"Expense {category} amount {amount:,.0f} VND deleted")
            self._publish_finance_change("deleted", expense_id)
