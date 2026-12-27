from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from sqlalchemy.orm import sessionmaker

from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.current_user import get_current_user
from centermanager.core.invoice import UNCLASSIFIED
from centermanager.core.wallet import resolve_wallet
from centermanager.models.finance_period import FinancePeriodDefinition
from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.repositories.provider import RepositoryProvider, create_default_repository_provider
from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.services.audit_service import AuditService
from centermanager.services.authorization_service import AuthorizationService
from centermanager.services.opening_balance import (
    CARRIED, MANUAL, WAITING, OpeningBalance, format_bounds, format_money, resolve_opening,
)
from centermanager.services.wallet_service import WalletService


_MONEY_QUANTUM = Decimal("0.01")

# The income of each wallet by invoice (FEAT-017).
INVOICE_SPLIT_FIELDS = tuple(
    f"income_{part}_{wallet}"
    for part in ("invoiced", "not_invoiced", "unclassified")
    for wallet in ("cash", "bank")
)


class FinancialSettlementService:
    """Reconcile Finance activity against actual cash and bank balances.

    Settlement confirmation is the authoritative ledger-close transition. The
    CONFIRMED snapshot and its audit record are persisted in one database
    transaction; reopening is an explicit audited Admin command. Periods are
    closed in order and reopened in the reverse order, because each one opens
    with the actual closing balance of the one before (FEAT-013).
    """

    def __init__(
        self,
        session_factory: sessionmaker,
        repository_provider: Optional[RepositoryProvider] = None,
        audit_service: Optional[AuditService] = None,
        wallet_service: Optional[WalletService] = None,
    ) -> None:
        self._session_factory = session_factory
        self._repository_provider = repository_provider or create_default_repository_provider()
        self._audit_service = audit_service or AuditService(
            session_factory,
            repository_provider=self._repository_provider,
        )
        self._wallet_service = wallet_service or WalletService(
            session_factory,
            repository_provider=self._repository_provider,
        )

    @staticmethod
    def _money(value: Any) -> Decimal:
        if value is None:
            return Decimal("0.00")
        return Decimal(str(value)).quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP)

    @staticmethod
    def _optional_money(value: Any) -> Optional[Decimal]:
        if value is None:
            return None
        return FinancialSettlementService._money(value)

    @staticmethod
    def _method_bucket(payment_method: Optional[str]) -> str:
        """Legacy compatibility shim backed by the canonical Wallet resolver."""
        return resolve_wallet(payment_method).value.lower()

    @staticmethod
    def _require_capability(capability: Capability) -> None:
        AuthorizationService.require(get_current_user(), capability)

    @staticmethod
    def _require_admin() -> None:
        """Defense-in-depth for ledger close/reopen after capability checks."""
        user = get_current_user()
        if user is None or not getattr(user, "is_admin", False):
            raise PermissionError("Only administrators can confirm or reopen financial settlements.")

    @staticmethod
    def _require_difference_comment(
        difference_cash: Optional[Decimal],
        difference_bank: Optional[Decimal],
        comment: Optional[str],
    ) -> None:
        """Enforce the reconciliation invariant at the service boundary."""
        has_difference = any(
            difference is not None and difference != Decimal("0.00")
            for difference in (difference_cash, difference_bank)
        )
        if has_difference and not (comment or "").strip():
            raise ValueError(
                "Comment is required when actual balances differ from expected balances."
            )

    @staticmethod
    def _require_opening(opening: OpeningBalance, cash: Any, bank: Any) -> None:
        """Refuse a stated balance other than the carried one; never correct it silently."""
        if opening.source == MANUAL:
            return
        stated = [
            (FinancialSettlementService._money(value), carried)
            for value, carried in ((cash, opening.cash), (bank, opening.bank))
            if value is not None
        ]
        if opening.source == WAITING:
            if stated:
                raise ValueError(f"Chưa nhập được số dư đầu kỳ. {opening.note}")
        elif any(value != carried for value, carried in stated):
            raise ValueError(
                "Số dư đầu kỳ phải bằng số thực tế cuối kỳ trước: "
                f"Cash {format_money(opening.cash)}, Bank {format_money(opening.bank)}. "
                "Mở lại trang để xem số mới."
            )

    @staticmethod
    def _replaced_note(opening: OpeningBalance, row: Optional[FinancialSettlement]) -> str:
        """Say which balances of the stored draft the carried ones replace.

        Zero is what a draft holds when nobody entered a balance.
        """
        if row is None or opening.source != CARRIED:
            return ""
        replaced = [
            f"{wallet} {format_money(stored)} → {format_money(carried)}"
            for wallet, stored, carried in (
                ("Cash", row.opening_cash, opening.cash), ("Bank", row.opening_bank, opening.bank),
            )
            if stored != carried and stored != 0
        ]
        return f" Đã thay số trong bản nháp: {'; '.join(replaced)}." if replaced else ""

    @staticmethod
    def _confirm_obstacle(
        settlement_repo, opening: OpeningBalance, period_start: date, period_end: date
    ) -> str:
        """Why the period cannot be closed now; empty if it can."""
        if get_clock().today() <= period_end:
            return f"Chỉ chốt được sau ngày cuối kỳ {period_end:%d/%m/%Y}."
        if opening.source == WAITING:
            return f"Chưa chốt được kỳ này. Số dư đầu kỳ: {opening.note}"
        later = settlement_repo.latest_confirmed_after(period_start)
        if later is not None:
            return (
                "Chưa chốt được kỳ này vì kỳ sau đã chốt. Mở lại lần lượt từ kỳ "
                f"{format_bounds(later.finance_period_start, later.finance_period_end)} về trước."
            )
        return ""

    @staticmethod
    def _reopen_obstacle(settlement_repo, period_start: date) -> str:
        """Why the closed period cannot be reopened now; empty if it can."""
        later = settlement_repo.latest_confirmed_after(period_start)
        if later is None:
            return ""
        return (
            "Chỉ mở lại được kỳ đã chốt gần nhất. Mở lại kỳ "
            f"{format_bounds(later.finance_period_start, later.finance_period_end)} trước."
        )

    def _resolve_period(self, session, target_date: date) -> tuple[date, date]:
        """Resolve exact canonical bounds using the FW2-01 unique resolver contract."""
        repo = self._repository_provider.finance_periods(session)
        try:
            config = repo.get_unique_effective(target_date)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        if config is None:
            raise ValueError("Finance period is not configured for the selected date.")
        resolved = FinancePeriodDefinition.resolved_for_configuration(config, target_date)
        return resolved.period_start, resolved.period_end

    def _lock_period(self, session, target_date: date) -> None:
        """Wait for the ledger writes of this period and keep new ones out."""
        self._repository_provider.finance_periods(session).lock_ledger(
            [target_date], exclusive=True
        )

    def _aggregate_activity(
        self,
        session,
        period_start: date,
        period_end: date,
    ) -> dict[str, Decimal]:
        """Consume the canonical Wallet read model inside this transaction."""
        summary = self._wallet_service._calculate_in_session(
            session,
            period_start=period_start,
            period_end=period_end,
            realized_only=True,
        )
        return {
            "income_cash": summary.cash.realized_income,
            "income_bank": summary.bank.realized_income,
            "expense_cash": summary.cash.realized_expense,
            "expense_bank": summary.bank.realized_expense,
            "transfer_in_cash": summary.cash.transfer_in,
            "transfer_in_bank": summary.bank.transfer_in,
            "transfer_out_cash": summary.cash.transfer_out,
            "transfer_out_bank": summary.bank.transfer_out,
            "income_invoiced_cash": summary.cash.income_invoiced,
            "income_invoiced_bank": summary.bank.income_invoiced,
            "income_not_invoiced_cash": summary.cash.income_not_invoiced,
            "income_not_invoiced_bank": summary.bank.income_not_invoiced,
            "income_unclassified_cash": summary.cash.income_unclassified,
            "income_unclassified_bank": summary.bank.income_unclassified,
        }

    def _count_unclassified(self, session, period_start: date, period_end: date) -> int:
        """Incomes of the period without an invoice label, also if they add up to 0."""
        return self._repository_provider.incomes(session).count_records(
            finance_period_start=period_start, date_from=period_start, date_to=period_end,
            invoice_status=UNCLASSIFIED,
        )

    @staticmethod
    def calculate(
        opening_cash: Optional[Decimal],
        opening_bank: Optional[Decimal],
        totals: dict[str, Decimal],
        actual_cash: Optional[Decimal],
        actual_bank: Optional[Decimal],
    ) -> dict[str, Optional[Decimal]]:
        """Without an opening balance the expected closing is unknown, not zero-based."""
        result: dict[str, Optional[Decimal]] = {}
        for wallet, opening, actual in (
            ("cash", opening_cash, actual_cash), ("bank", opening_bank, actual_bank),
        ):
            expected = None if opening is None else (
                opening + totals[f"income_{wallet}"] - totals[f"expense_{wallet}"]
                + totals.get(f"transfer_in_{wallet}", 0) - totals.get(f"transfer_out_{wallet}", 0)
            )
            result[f"expected_closing_{wallet}"] = expected
            result[f"difference_{wallet}"] = (
                None if actual is None or expected is None else actual - expected
            )
        return result

    @staticmethod
    def _calculate(
        opening_cash: Optional[Decimal],
        opening_bank: Optional[Decimal],
        totals: dict[str, Decimal],
        actual_cash: Optional[Decimal],
        actual_bank: Optional[Decimal],
    ) -> dict[str, Optional[Decimal]]:
        """Backward-compatible private alias for legacy service consumers."""
        return FinancialSettlementService.calculate(
            opening_cash, opening_bank, totals, actual_cash, actual_bank
        )

    @staticmethod
    def _row_payload(row: FinancialSettlement) -> dict[str, Any]:
        return {
            "id": row.id,
            "period_start": row.finance_period_start,
            "period_end": row.finance_period_end,
            "opening_cash": row.opening_cash,
            "opening_bank": row.opening_bank,
            "income_cash": row.income_cash,
            "income_bank": row.income_bank,
            "expense_cash": row.expense_cash,
            "expense_bank": row.expense_bank,
            "transfer_in_cash": row.transfer_in_cash,
            "transfer_in_bank": row.transfer_in_bank,
            "transfer_out_cash": row.transfer_out_cash,
            "transfer_out_bank": row.transfer_out_bank,
            **{field: getattr(row, field) for field in INVOICE_SPLIT_FIELDS},
            "expected_closing_cash": row.expected_closing_cash,
            "expected_closing_bank": row.expected_closing_bank,
            "actual_closing_cash": row.actual_closing_cash,
            "actual_closing_bank": row.actual_closing_bank,
            "difference_cash": row.difference_cash,
            "difference_bank": row.difference_bank,
            "comment": row.comment or "",
            "status": row.status,
            "confirmed_at": row.confirmed_at,
            "updated_at": row.updated_at,
        }

    def _record_transition_audit(
        self,
        session,
        row: FinancialSettlement,
        action: str,
        details: dict[str, Any],
    ) -> None:
        self._audit_service.record_in_session(
            session,
            action=action,
            module="finance",
            target_type="financial_settlement",
            target_id=row.id,
            target_name=f"Settlement #{row.id}",
            details=details,
            actor=get_current_user(),
            entity_type="FinancialSettlement",
            entity_id=row.id,
            summary=f"{action}: FinancialSettlement#{row.id}",
        )

    def get_settlement(self, target_date: Optional[date] = None) -> Optional[FinancialSettlement]:
        self._require_capability(Capability.FINANCE_SETTLEMENT_VIEW)
        target = target_date or get_clock().today()
        with self._session_factory() as session:
            period_start, _ = self._resolve_period(session, target)
            return self._repository_provider.financial_settlements(session).get_by_period_start(period_start)

    def get_preview(self, target_date: Optional[date] = None) -> dict[str, Any]:
        self._require_capability(Capability.FINANCE_SETTLEMENT_VIEW)
        target = target_date or get_clock().today()
        with self._session_factory() as session:
            period_start, period_end = self._resolve_period(session, target)
            settlement_repo = self._repository_provider.financial_settlements(session)
            row = settlement_repo.get_by_period_start(period_start)
            opening = resolve_opening(session, self._repository_provider, period_start)

            if row is not None and row.is_confirmed:
                payload = self._row_payload(row)
                payload["period_label"] = f"{period_start:%d/%m/%Y} - {period_end:%d/%m/%Y}"
                payload.update(
                    carry_state=opening.source,
                    carry_note="",
                    confirm_obstacle="",
                    reopen_obstacle=self._reopen_obstacle(settlement_repo, period_start),
                    unclassified_count=0,
                )
                return payload

            totals = self._aggregate_activity(session, period_start, period_end)
            opening_cash = self._optional_money(opening.cash)
            opening_bank = self._optional_money(opening.bank)
            actual_cash = self._optional_money(row.actual_closing_cash if row is not None else None)
            actual_bank = self._optional_money(row.actual_closing_bank if row is not None else None)
            calculated = self._calculate(opening_cash, opening_bank, totals, actual_cash, actual_bank)
            return {
                "id": row.id if row is not None else None,
                "period_start": period_start,
                "period_end": period_end,
                "period_label": f"{period_start:%d/%m/%Y} - {period_end:%d/%m/%Y}",
                "opening_cash": opening_cash,
                "opening_bank": opening_bank,
                **totals,
                **calculated,
                "actual_closing_cash": actual_cash,
                "actual_closing_bank": actual_bank,
                "comment": row.comment if row is not None and row.comment else "",
                "status": row.status if row is not None else FinancialSettlement.STATUS_DRAFT,
                "confirmed_at": None,
                "updated_at": row.updated_at if row is not None else None,
                "carry_state": opening.source,
                "carry_note": opening.note + self._replaced_note(opening, row),
                "confirm_obstacle": self._confirm_obstacle(
                    settlement_repo, opening, period_start, period_end
                ),
                "reopen_obstacle": "",
                "unclassified_count": self._count_unclassified(session, period_start, period_end),
            }

    def _save(
        self,
        *,
        target_date: date,
        opening_cash: Any,
        opening_bank: Any,
        actual_closing_cash: Any = None,
        actual_closing_bank: Any = None,
        comment: Optional[str] = None,
        confirm: bool,
    ) -> FinancialSettlement:
        """Persist a DRAFT or atomically confirm a complete live-ledger snapshot."""
        with self._session_factory() as session:
            self._lock_period(session, target_date)
            settlement_repo = self._repository_provider.financial_settlements(session)
            settlement_repo.lock_chain()
            period_start, period_end = self._resolve_period(session, target_date)
            row = settlement_repo.get_by_period_start(period_start)

            mutation_capability = (
                Capability.FINANCE_SETTLEMENT_CREATE
                if row is None
                else Capability.FINANCE_SETTLEMENT_UPDATE
            )
            self._require_capability(mutation_capability)
            if confirm:
                self._require_capability(Capability.FINANCE_SETTLEMENT_CONFIRM)
                self._require_admin()

            if row is not None and row.is_confirmed:
                raise ValueError("Confirmed financial settlement is immutable.")

            previous_status = row.status if row is not None else None
            opening = resolve_opening(session, self._repository_provider, period_start)
            self._require_opening(opening, opening_cash, opening_bank)
            if opening.source == CARRIED:
                opening_cash_value = self._money(opening.cash)
                opening_bank_value = self._money(opening.bank)
            elif opening.source == WAITING:
                # Unknown yet, so the draft keeps what it held. No reader uses it:
                # the balance is resolved again whenever the draft is read.
                opening_cash_value = self._money(row.opening_cash if row is not None else 0)
                opening_bank_value = self._money(row.opening_bank if row is not None else 0)
            else:
                opening_cash_value = self._money(opening_cash)
                opening_bank_value = self._money(opening_bank)
            actual_cash_value = self._optional_money(actual_closing_cash)
            actual_bank_value = self._optional_money(actual_closing_bank)
            if confirm and (actual_cash_value is None or actual_bank_value is None):
                raise ValueError("Actual closing cash and bank balances are required before confirmation.")
            if confirm:
                obstacle = self._confirm_obstacle(
                    settlement_repo, opening, period_start, period_end
                )
                if obstacle:
                    raise ValueError(obstacle)

            totals = self._aggregate_activity(session, period_start, period_end)
            calculated = self._calculate(
                opening_cash_value,
                opening_bank_value,
                totals,
                actual_cash_value,
                actual_bank_value,
            )
            if confirm:
                self._require_difference_comment(
                    calculated["difference_cash"],
                    calculated["difference_bank"],
                    comment,
                )

            if row is None:
                row = FinancialSettlement(
                    finance_period_start=period_start,
                    finance_period_end=period_end,
                )
                settlement_repo.add(row)

            row.finance_period_end = period_end
            row.opening_cash = opening_cash_value
            row.opening_bank = opening_bank_value
            row.income_cash = totals["income_cash"]
            row.income_bank = totals["income_bank"]
            row.expense_cash = totals["expense_cash"]
            row.expense_bank = totals["expense_bank"]
            row.transfer_in_cash = totals["transfer_in_cash"]
            row.transfer_in_bank = totals["transfer_in_bank"]
            row.transfer_out_cash = totals["transfer_out_cash"]
            row.transfer_out_bank = totals["transfer_out_bank"]
            for field in INVOICE_SPLIT_FIELDS:
                setattr(row, field, totals[field])
            row.expected_closing_cash = calculated["expected_closing_cash"]
            row.expected_closing_bank = calculated["expected_closing_bank"]
            row.actual_closing_cash = actual_cash_value
            row.actual_closing_bank = actual_bank_value
            row.difference_cash = calculated["difference_cash"]
            row.difference_bank = calculated["difference_bank"]
            row.comment = (comment or "").strip() or None
            row.status = (
                FinancialSettlement.STATUS_CONFIRMED
                if confirm
                else FinancialSettlement.STATUS_DRAFT
            )
            row.confirmed_at = get_clock().now() if confirm else None

            # A new DRAFT has no database-generated PK until flush. The same
            # identifier is required by both the immutable Recovery Outbox and
            # the CONFIRM transition audit, before the single commit below.
            # Flush stays inside this transaction and never publishes data.
            settlement_repo.flush()
            if confirm:
                self._record_transition_audit(
                    session,
                    row,
                    "CONFIRM",
                    {
                        "period_start": period_start.isoformat(),
                        "period_end": period_end.isoformat(),
                        "settlement_id": row.id,
                        "previous_status": previous_status,
                        "status": FinancialSettlement.STATUS_CONFIRMED,
                        "carry_state": opening.source,
                        "opening_cash": str(row.opening_cash),
                        "opening_bank": str(row.opening_bank),
                        "transfer_in_cash": str(row.transfer_in_cash),
                        "transfer_in_bank": str(row.transfer_in_bank),
                        "transfer_out_cash": str(row.transfer_out_cash),
                        "transfer_out_bank": str(row.transfer_out_bank),
                        **{field: str(getattr(row, field)) for field in INVOICE_SPLIT_FIELDS},
                        "expected_closing_cash": str(row.expected_closing_cash),
                        "expected_closing_bank": str(row.expected_closing_bank),
                        "actual_closing_cash": str(row.actual_closing_cash),
                        "actual_closing_bank": str(row.actual_closing_bank),
                        "difference_cash": str(row.difference_cash),
                        "difference_bank": str(row.difference_bank),
                    },
                )

            record_for_active_write(
                session, module="finance", action="SAVE",
                entity_type="FinancialSettlement", entity_id=row.id,
                entity_object=row, summary_args={"settlement_id": row.id},
            )
            session.commit()
            mirror_after_successful_commit(session)
            settlement_repo.refresh(row)
            return row

    def save_draft(
        self,
        *,
        target_date: Optional[date] = None,
        opening_cash: Any = None,
        opening_bank: Any = None,
        actual_closing_cash: Any = None,
        actual_closing_bank: Any = None,
        comment: Optional[str] = None,
    ) -> FinancialSettlement:
        return self._save(
            target_date=target_date or get_clock().today(),
            opening_cash=opening_cash,
            opening_bank=opening_bank,
            actual_closing_cash=actual_closing_cash,
            actual_closing_bank=actual_closing_bank,
            comment=comment,
            confirm=False,
        )

    def confirm(
        self,
        *,
        target_date: Optional[date] = None,
        opening_cash: Any = None,
        opening_bank: Any = None,
        actual_closing_cash: Any,
        actual_closing_bank: Any,
        comment: Optional[str] = None,
    ) -> FinancialSettlement:
        return self._save(
            target_date=target_date or get_clock().today(),
            opening_cash=opening_cash,
            opening_bank=opening_bank,
            actual_closing_cash=actual_closing_cash,
            actual_closing_bank=actual_closing_bank,
            comment=comment,
            confirm=True,
        )

    def reopen(
        self,
        *,
        target_date: Optional[date] = None,
        reason: str,
    ) -> FinancialSettlement:
        """Explicitly reopen a CONFIRMED period and audit the transition atomically."""
        self._require_capability(Capability.FINANCE_SETTLEMENT_REOPEN)
        self._require_admin()
        reason_value = (reason or "").strip()
        if not reason_value:
            raise ValueError("Reopen reason is required.")

        target = target_date or get_clock().today()
        with self._session_factory() as session:
            self._lock_period(session, target)
            settlement_repo = self._repository_provider.financial_settlements(session)
            settlement_repo.lock_chain()
            period_start, period_end = self._resolve_period(session, target)
            row = settlement_repo.get_by_period_start(period_start)
            if row is None:
                raise ValueError("No financial settlement exists for the selected period.")
            if not row.is_confirmed:
                raise ValueError("Only a CONFIRMED financial settlement can be reopened.")
            obstacle = self._reopen_obstacle(settlement_repo, period_start)
            if obstacle:
                raise ValueError(obstacle)

            previous_status = row.status
            previous_confirmed_at = row.confirmed_at
            reopened_at = get_clock().now()
            row.status = FinancialSettlement.STATUS_DRAFT
            row.confirmed_at = None

            self._record_transition_audit(
                session,
                row,
                "REOPEN",
                {
                    "period_start": period_start.isoformat(),
                    "period_end": period_end.isoformat(),
                    "settlement_id": row.id,
                    "previous_settlement_id": row.id,
                    "previous_status": previous_status,
                    "previous_confirmed_at": (
                        previous_confirmed_at.isoformat()
                        if previous_confirmed_at is not None
                        else None
                    ),
                    "status": FinancialSettlement.STATUS_DRAFT,
                    "reason": reason_value,
                    "reopened_at": reopened_at.isoformat(),
                },
            )
            record_for_active_write(
                session, module="finance", action="REOPEN",
                entity_type="FinancialSettlement", entity_id=row.id,
                entity_object=row, summary_args={"settlement_id": row.id},
            )
            session.commit()
            mirror_after_successful_commit(session)
            settlement_repo.refresh(row)
            return row
