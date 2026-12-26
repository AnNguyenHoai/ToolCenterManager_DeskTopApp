# -*- coding: utf-8 -*-
"""Move the center's money between its Cash and Bank wallets (FEAT-014).

Not to be confused with EnrollmentTransferService, which moves a student to another class.
"""
from __future__ import annotations

import csv
import io
import logging
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, List, Optional, Tuple

from centermanager.core.clock import get_clock
from centermanager.core.current_user import get_current_user
from centermanager.core.permission_guard import require_permission
from centermanager.core.spreadsheet_text import text_cell
from centermanager.core.wallet import Wallet
from centermanager.events.event_bus import EventBus
from centermanager.events.finance_events import FinanceDataChanged
from centermanager.models.finance_period import FinancePeriodDefinition
from centermanager.models.wallet_transfer import WalletTransfer
from centermanager.repositories.provider import (
    RepositoryProvider,
    create_default_repository_provider,
)
from centermanager.services.audit_service import AuditService
from centermanager.services.expense_service import ExpenseService
from centermanager.services.finance_ledger_guard import FinanceLedgerGuard, FinancePeriodClosedError
from centermanager.services.recovery_change_outbox import (
    mirror_after_successful_commit,
    record_for_active_write,
)
from centermanager.services.wallet_service import WalletService

logger = logging.getLogger(__name__)

_MONEY_QUANTUM = Decimal("0.01")
_MAX_AMOUNT = Decimal("999999999999.99")  # Numeric(14, 2)
_MAX_KEY_LENGTH = 120


class WalletTransferValidationError(Exception):
    pass


class WalletTransferNotFoundError(Exception):
    pass


class WalletTransferService:
    """Record, void, list and export the transfers between the two wallets.

    A transfer changes the expected balance of each wallet and nothing else: it is
    in no total of income, expense or profit. It follows the period rules of income
    and expense. There is no edit and no delete: a wrong transfer is voided.
    """

    def __init__(
        self,
        session_factory: Any,
        repository_provider: Optional[RepositoryProvider] = None,
        event_bus: Optional[EventBus] = None,
        audit_service: Optional[AuditService] = None,
        *,
        wallet_service: WalletService,
    ) -> None:
        self._session_factory = session_factory
        self._repository_provider = repository_provider or create_default_repository_provider()
        self._event_bus = event_bus
        self._audit_service = audit_service or AuditService(
            session_factory, repository_provider=self._repository_provider
        )
        self._wallet_service = wallet_service

    # ---- Validation ----

    @staticmethod
    def _text(value: Optional[str]) -> Optional[str]:
        return (value or "").strip() or None

    @staticmethod
    def _wallet(value: Any) -> str:
        """Only the canonical names: an older alias of Income or Expense is no wallet here."""
        try:
            return Wallet(value).value
        except ValueError as exc:
            raise WalletTransferValidationError("Ví phải là CASH hoặc BANK.") from exc

    @staticmethod
    def _amount(value: Any) -> Decimal:
        if isinstance(value, (bool, float)):
            raise WalletTransferValidationError("Số tiền phải là số thập phân chính xác.")
        try:
            amount = Decimal(str(value))
        except InvalidOperation as exc:
            raise WalletTransferValidationError("Số tiền không hợp lệ.") from exc
        if not amount.is_finite() or amount <= 0:
            raise WalletTransferValidationError("Số tiền phải lớn hơn 0.")
        if amount > _MAX_AMOUNT:
            raise WalletTransferValidationError("Số tiền quá lớn.")
        rounded = amount.quantize(_MONEY_QUANTUM)
        if rounded != amount:
            raise WalletTransferValidationError("Số tiền chỉ được có tối đa 2 chữ số thập phân.")
        return rounded

    @staticmethod
    def _date(value: Any) -> date:
        if not isinstance(value, date) or isinstance(value, datetime):
            raise WalletTransferValidationError("Cần có ngày chuyển.")
        return value

    @staticmethod
    def _submission_key(value: Any) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str) or not 0 < len(value.strip()) <= _MAX_KEY_LENGTH:
            raise WalletTransferValidationError("Mã lần gửi không hợp lệ.")
        return value.strip()

    @staticmethod
    def _status(value: Optional[str]) -> Optional[str]:
        if value not in (None, WalletTransfer.STATUS_ACTIVE, WalletTransfer.STATUS_VOIDED):
            raise WalletTransferValidationError("Trạng thái không hợp lệ.")
        return value

    # ---- Writing ----

    @staticmethod
    def _actor_name() -> str:
        return getattr(get_current_user(), "full_name", None) or "System"

    @staticmethod
    def _snapshot(transfer: WalletTransfer) -> dict:
        return {
            "transfer_date": transfer.transfer_date.isoformat(),
            "from_wallet": transfer.from_wallet,
            "to_wallet": transfer.to_wallet,
            "amount": str(transfer.amount),
            "note": transfer.note,
            "status": transfer.status,
            "created_by": transfer.created_by,
            "voided_at": transfer.voided_at.isoformat() if transfer.voided_at else None,
            "voided_by": transfer.voided_by,
            "void_reason": transfer.void_reason,
        }

    def _record_audit(
        self, session, transfer: WalletTransfer, action: str, *,
        old_values: Optional[dict], new_values: dict,
    ) -> None:
        self._audit_service.record_in_session(
            session,
            action=action,
            module="finance",
            target_type="wallet_transfer",
            target_id=transfer.id,
            target_name=f"Wallet transfer #{transfer.id}",
            details={"old_values": old_values, "new_values": new_values},
            actor=get_current_user(),
            entity_type="WalletTransfer",
            entity_id=transfer.id,
            summary=f"{action}: WalletTransfer#{transfer.id}",
        )
        record_for_active_write(
            session, module="finance", action=action,
            entity_type="WalletTransfer", entity_id=transfer.id,
            summary_args={"wallet_transfer_id": transfer.id},
        )

    def _publish(self, action: str, transfer_id: int) -> None:
        if self._event_bus is None:
            return
        try:
            self._event_bus.publish(FinanceDataChanged(
                entity="wallet_transfer", action=action, entity_id=transfer_id
            ))
        except Exception:
            logger.exception(
                "Wallet transfer %s committed but FinanceDataChanged publish failed", transfer_id
            )

    def _period_id(self, session, transfer_date: date) -> int:
        try:
            period = self._repository_provider.finance_periods(session).get_unique_effective(
                transfer_date
            )
        except ValueError as exc:
            raise WalletTransferValidationError(str(exc)) from exc
        if period is None:
            raise WalletTransferValidationError(
                f"Chưa cấu hình kỳ tài chính cho ngày {transfer_date:%d/%m/%Y}."
            )
        return period.id

    def _ensure_period_open(self, session, transfer_date: date) -> None:
        try:
            FinanceLedgerGuard.ensure_date_mutable(
                session, self._repository_provider, transfer_date
            )
        except (FinancePeriodClosedError, ValueError) as exc:
            raise WalletTransferValidationError(str(exc)) from exc

    @require_permission("finance.expense.create")
    def create_transfer(
        self,
        transfer_date: date,
        from_wallet: str,
        to_wallet: str,
        amount: Decimal,
        note: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> WalletTransfer:
        """Record one transfer. The same key sent again returns the first result."""
        key = self._submission_key(idempotency_key)
        content = {
            "transfer_date": self._date(transfer_date),
            "from_wallet": self._wallet(from_wallet),
            "to_wallet": self._wallet(to_wallet),
            "amount": self._amount(amount),
            "note": self._text(note),
        }
        if content["from_wallet"] == content["to_wallet"]:
            raise WalletTransferValidationError("Ví nguồn và ví đích phải khác nhau.")
        with self._session_factory() as session:
            repo = self._repository_provider.wallet_transfers(session)
            if key is not None:
                repo.lock_submission(key)
                previous = repo.get_by_idempotency_key(key)
                if previous is not None:
                    return self._previous_result(previous, content)
            self._repository_provider.finance_periods(session).lock_ledger([transfer_date])
            if transfer_date > get_clock().today():
                raise WalletTransferValidationError("Ngày chuyển không được ở tương lai.")
            period_id = self._period_id(session, transfer_date)
            self._ensure_period_open(session, transfer_date)
            transfer = WalletTransfer(
                **content,
                finance_period_id=period_id,
                idempotency_key=key,
                status=WalletTransfer.STATUS_ACTIVE,
                created_by=self._actor_name(),
            )
            repo.add(transfer)
            repo.flush()
            self._record_audit(
                session, transfer, "CREATE", old_values=None, new_values=self._snapshot(transfer)
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(transfer)
            self._publish("created", transfer.id)
            return transfer

    @staticmethod
    def _previous_result(previous: WalletTransfer, content: dict) -> WalletTransfer:
        if any(getattr(previous, name) != value for name, value in content.items()):
            raise WalletTransferValidationError(
                "Lần gửi này đã được ghi với nội dung khác. Tải lại danh sách để kiểm tra."
            )
        if not previous.is_active:
            raise WalletTransferValidationError(
                f"Khoản chuyển này đã được ghi (số {previous.id}) và sau đó đã bị hủy."
            )
        return previous

    @require_permission("finance.expense.delete")
    def void_transfer(self, transfer_id: int, reason: str) -> WalletTransfer:
        """Cancel a transfer; the row stays in the list with the reason."""
        reason = self._text(reason)
        if reason is None:
            raise WalletTransferValidationError("Cần nhập lý do hủy.")
        with self._session_factory() as session:
            repo = self._repository_provider.wallet_transfers(session)
            transfer = repo.get_by_id(transfer_id)
            if transfer is None:
                raise WalletTransferNotFoundError(
                    f"Không tìm thấy khoản chuyển số {transfer_id}."
                )
            # Its date never changes, so the locked period is the right one.
            self._repository_provider.finance_periods(session).lock_ledger(
                [transfer.transfer_date]
            )
            repo.lock_current(transfer)
            if not transfer.is_active:
                raise WalletTransferValidationError(
                    f"Khoản chuyển số {transfer.id} đã bị hủy trước đó."
                )
            self._ensure_period_open(session, transfer.transfer_date)
            before = self._snapshot(transfer)
            transfer.status = WalletTransfer.STATUS_VOIDED
            transfer.voided_at = get_clock().now()
            transfer.voided_by = self._actor_name()
            transfer.void_reason = reason
            self._record_audit(
                session, transfer, "VOID", old_values=before, new_values=self._snapshot(transfer)
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(transfer)
            self._publish("voided", transfer.id)
            return transfer

    # ---- Reading ----

    @require_permission("finance.view")
    def list_transfers(
        self,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        status: Optional[str] = WalletTransfer.STATUS_ACTIVE,
        page: int = 1,
        per_page: int = 20,
        sort_by: str = "transfer_date",
        ascending: bool = False,
    ) -> Tuple[List[WalletTransfer], int]:
        page, per_page = max(1, int(page)), max(1, int(per_page))
        filters = {"date_from": date_from, "date_to": date_to, "status": self._status(status)}
        with self._session_factory() as session:
            repo = self._repository_provider.wallet_transfers(session)
            return (
                repo.list_filtered(
                    **filters, sort_by=sort_by, ascending=ascending,
                    offset=(page - 1) * per_page, limit=per_page,
                ),
                repo.count_filtered(**filters),
            )

    @require_permission("finance.view")
    def sum_by_direction(self, date_from: date, date_to: date) -> dict[str, Decimal]:
        """Complete totals of the valid transfers, by the wallet that received the money."""
        with self._session_factory() as session:
            received, _ = WalletService.aggregate_transfer_rows(
                self._repository_provider.wallet_transfers(session).aggregate_active_amounts(
                    date_from=date_from, date_to=date_to
                )
            )
        return {wallet.value: amount for wallet, amount in received.items()}

    @require_permission("finance.view")
    def get_expected_balance(self, wallet: str, on_date: date) -> Optional[Decimal]:
        """The expected balance of a wallet in the period of a date.

        None when it is unknown (the period before is not closed) or not for this user.
        """
        wallet_value = Wallet(self._wallet(wallet))
        on_date = self._date(on_date)
        with self._session_factory() as session:
            try:
                config = self._repository_provider.finance_periods(session).get_unique_effective(
                    on_date
                )
            except ValueError as exc:
                raise WalletTransferValidationError(str(exc)) from exc
            if config is None:
                return None
            period = FinancePeriodDefinition.resolved_for_configuration(config, on_date)
        return self._wallet_service.get_period_position(
            period_start=period.period_start, period_end=period.period_end
        ).for_wallet(wallet_value).expected_closing

    @require_permission("finance.view")
    def export_transfers_csv_text(
        self,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        status: Optional[str] = WalletTransfer.STATUS_ACTIVE,
        sort_by: str = "transfer_date",
        ascending: bool = False,
    ) -> Tuple[str, int]:
        """Content of the CSV export and its number of transfers, without any file."""
        with self._session_factory() as session:
            rows = self._repository_provider.wallet_transfers(session).list_filtered(
                date_from=date_from, date_to=date_to, status=self._status(status),
                sort_by=sort_by, ascending=ascending,
            )
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow([
            "Transfer ID", "Date", "From Wallet", "To Wallet", "Amount", "Note", "Status",
            "Created By", "Voided By", "Voided At", "Void Reason",
        ])
        for row in rows:
            writer.writerow([
                row.id, row.transfer_date.isoformat(), row.from_wallet, row.to_wallet,
                f"{row.amount:.2f}", text_cell(row.note or ""), row.status,
                text_cell(row.created_by or ""), text_cell(row.voided_by or ""),
                row.voided_at.isoformat(sep=" ", timespec="seconds") if row.voided_at else "",
                text_cell(row.void_reason or ""),
            ])
        return output.getvalue(), len(rows)

    @require_permission("finance.view")
    def export_transfers_csv(self, destination: str, **filters) -> int:
        """Write the filtered transfers to a file on this computer; return their number."""
        csv_text, count = self.export_transfers_csv_text(**filters)
        ExpenseService.write_csv_file(destination, csv_text)
        return count
