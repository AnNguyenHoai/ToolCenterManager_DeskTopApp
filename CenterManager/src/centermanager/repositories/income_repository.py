# -*- coding: utf-8 -*-
"""Income repository - data access for Income entity."""
from dataclasses import dataclass
from contextlib import contextmanager
from datetime import date, datetime, time
from decimal import Decimal
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import and_, asc, case, desc, func, or_, select
from sqlalchemy.orm import Session, aliased, joinedload

from centermanager.core.clock import get_clock
from centermanager.core.invoice import UNCLASSIFIED
from centermanager.core.wallet import WalletMappingError, wallet_aliases
from centermanager.models.class_ import Class
from centermanager.models.enrollment_transfer import EnrollmentTransfer
from centermanager.models.enrollment import Enrollment
from centermanager.models.income import Income
from centermanager.models.student import Student
from centermanager.models.tuition_adjustment import TuitionAdjustment
from centermanager.repositories.allocation_lock import has_advisory_locks, lock_submission
from centermanager.repositories.base import BaseRepository
from centermanager.repositories.sort_order import sort_order


@dataclass(frozen=True)
class SettledTuition:
    """The settled tuition of an Enrollment, and how much of it is real money."""

    total: Decimal
    cash: Optional[Decimal]  # None: a transfer does not say how much money it moved.


@dataclass(frozen=True)
class TuitionSettlementComponent:
    """One signed component contributing to an Enrollment's settled tuition."""

    KIND_PAYMENT = "PAYMENT"
    KIND_REFUND = "REFUND"
    KIND_CREDIT_ADJUSTMENT = "CREDIT_ADJUSTMENT"
    KIND_CREDIT_REVERSAL = "CREDIT_REVERSAL"
    KIND_TRANSFER_IN = "TRANSFER_IN"
    KIND_TRANSFER_OUT = "TRANSFER_OUT"

    SOURCE_INCOME = "INCOME"
    SOURCE_ADJUSTMENT = "TUITION_ADJUSTMENT"
    SOURCE_TRANSFER = "ENROLLMENT_TRANSFER"

    kind: str
    source: str
    source_id: int
    effective_date: date
    amount: Decimal
    wallet: Optional[str] = None
    note: Optional[str] = None
    counterparty_enrollment_id: Optional[int] = None


class IncomeRepository(BaseRepository[Income]):
    _SORT_COLUMNS = {
        "payment_date": Income.payment_date,
        "amount": Income.amount,
        "income_type": Income.income_type,
        "payment_method": Income.payment_method,
        "payment_period": Income.payment_period,
        "received_by": Income.received_by,
        "created_at": Income.created_at,
    }
    _SETTLEMENT_KIND_ORDER = {
        TuitionSettlementComponent.KIND_PAYMENT: 0,
        TuitionSettlementComponent.KIND_REFUND: 1,
        TuitionSettlementComponent.KIND_CREDIT_ADJUSTMENT: 2,
        TuitionSettlementComponent.KIND_CREDIT_REVERSAL: 3,
        TuitionSettlementComponent.KIND_TRANSFER_IN: 4,
        TuitionSettlementComponent.KIND_TRANSFER_OUT: 5,
    }

    def __init__(self, session: Session) -> None:
        super().__init__(session, Income)

    @contextmanager
    def query_only(self):
        """Enforce read-only diagnostics at the database transaction boundary.

        SQLite exposes a connection-level PRAGMA, which must be restored before
        returning the connection to the pool. PostgreSQL provides transaction-
        scoped read-only mode; the owning Session closes/rolls back that
        transaction after the diagnostics operation.
        """
        connection = self._session.connection()
        dialect_name = connection.dialect.name
        if dialect_name == "postgresql":
            # Must be the first SQL statement in this transaction.
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            yield
            return
        if dialect_name != "sqlite":
            raise RuntimeError(
                f"Read-only diagnostics are not supported for dialect {dialect_name!r}."
            )

        connection.exec_driver_sql("PRAGMA query_only = ON")
        try:
            yield
        finally:
            try:
                connection.exec_driver_sql("PRAGMA query_only = OFF")
            except Exception:
                self._session.invalidate()
                raise

    def _tuition_attribution_query(self, rule_id: str, as_of_date: date):
        """Return scalar evidence only; no student/family objects are loaded."""
        if rule_id not in {"D01", "D02"}:
            raise ValueError("Unsupported tuition attribution rule.")
        query = self._session.query(
            Income.id.label("income_id"),
            Income.student_id.label("student_id"),
            Income.class_id.label("class_id"),
            Income.enrollment_id.label("enrollment_id"),
            Income.amount.label("amount"),
            Income.payment_date.label("payment_date"),
        ).filter(
            Income.income_type == "Tuition",
            Income.status == Income.STATUS_ACTIVE,
            Income.deleted_at.is_(None),
            Income.payment_date <= as_of_date,
        )
        if rule_id == "D01":
            candidates = (
                select(func.count(Enrollment.id))
                .where(
                    Enrollment.student_id == Income.student_id,
                    Enrollment.class_id == Income.class_id,
                    Enrollment.reconciled_into_enrollment_id.is_(None),
                )
                .correlate(Income)
                .scalar_subquery()
            )
            return query.add_columns(candidates.label("candidate_count")).filter(
                Income.enrollment_id.is_(None)
            )
        return query.add_columns(
            Enrollment.student_id.label("linked_student_id"),
            Enrollment.class_id.label("linked_class_id"),
            Enrollment.reconciled_into_enrollment_id.label("canonical_enrollment_id"),
        ).outerjoin(Enrollment, Income.enrollment_id == Enrollment.id).filter(
            Income.enrollment_id.is_not(None),
            or_(
                Enrollment.id.is_(None),
                Income.student_id.is_(None),
                Income.class_id.is_(None),
                Enrollment.class_id.is_(None),
                Enrollment.student_id != Income.student_id,
                Enrollment.class_id != Income.class_id,
                Enrollment.reconciled_into_enrollment_id.is_not(None),
            ),
        )

    def count_tuition_attribution_cases(self, rule_id: str, as_of_date: date) -> int:
        return self._tuition_attribution_query(rule_id, as_of_date).count()

    def list_tuition_attribution_cases(
        self, rule_id: str, as_of_date: date, *, offset: int, limit: int
    ):
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid diagnostics page bounds.")
        return (
            self._tuition_attribution_query(rule_id, as_of_date)
            .order_by(Income.id.asc())
            .offset(offset)
            .limit(limit)
            .all()
        )

    def add(self, income: Income) -> Income:
        self._session.add(income)
        return income

    def flush(self) -> None:
        self._session.flush()

    def refresh(self, income: Income) -> Income:
        self._session.refresh(income)
        return income

    @staticmethod
    def _load_options():
        return (
            joinedload(Income.student),
            joinedload(Income.class_),
            joinedload(Income.enrollment),
        )

    def lock_submission(self, key: str) -> None:
        """Wait for a parallel copy of the same Save command to finish."""
        lock_submission(self._session, key)

    def lock_current(self, income: Income) -> None:
        """Lock the row and read it again, as another user may have changed it."""
        if not has_advisory_locks(self._session):
            return
        self._session.execute(select(Income.id).where(Income.id == income.id).with_for_update())
        self._session.refresh(income)

    def get_by_idempotency_key(self, key: str) -> Optional[Income]:
        """Fetch a durable Save command from the authoritative ledger."""
        return self._session.query(Income).filter(
            Income.idempotency_key == key
        ).first()

    def get_by_id(self, income_id: int) -> Optional[Income]:
        return self._session.query(Income).options(*self._load_options()).filter(
            Income.id == income_id, Income.deleted_at.is_(None)
        ).first()

    def get_by_id_including_deleted(self, income_id: int) -> Optional[Income]:
        return self._session.query(Income).options(*self._load_options()).filter(Income.id == income_id).first()

    @staticmethod
    def _payment_method_values(payment_method: str):
        try:
            return wallet_aliases(payment_method)
        except WalletMappingError:
            return (payment_method,)

    def _apply_search(self, query, search_text: str):
        search = f"%{search_text}%"
        return query.outerjoin(Income.student).outerjoin(Income.class_).filter(
            or_(
                Income.note.ilike(search), Income.payment_period.ilike(search),
                Income.income_type.ilike(search), Income.payment_method.ilike(search),
                Income.received_by.ilike(search), Income.status.ilike(search),
                Student.full_name.ilike(search), Student.student_code.ilike(search), Class.name.ilike(search),
            )
        )

    def _apply_filters(self, query, *, student_id=None, class_id=None, enrollment_id=None,
                       income_type=None, payment_method=None, payment_period=None, date_from=None,
                       date_to=None, search_text=None, finance_period_start=None,
                       status: Optional[str] = Income.STATUS_ACTIVE,
                       invoice_status: Optional[str] = None):
        query = query.filter(Income.deleted_at.is_(None))
        if invoice_status == UNCLASSIFIED:
            query = query.filter(Income.invoice_status.is_(None))
        elif invoice_status:
            query = query.filter(Income.invoice_status == invoice_status)
        if status:
            query = query.filter(Income.status == status)
        if student_id is not None:
            query = query.filter(Income.student_id == student_id)
        if class_id is not None:
            query = query.filter(Income.class_id == class_id)
        if enrollment_id is not None:
            query = query.filter(Income.enrollment_id == enrollment_id)
        if income_type:
            query = query.filter(Income.income_type == income_type)
        if payment_method:
            query = query.filter(Income.payment_method.in_(self._payment_method_values(payment_method)))
        if payment_period:
            query = query.filter(Income.payment_period == payment_period)
        if finance_period_start:
            query = query.filter(Income.finance_period_start == finance_period_start)
        if date_from:
            query = query.filter(Income.payment_date >= date_from)
        if date_to:
            query = query.filter(Income.payment_date <= date_to)
        if search_text:
            query = self._apply_search(query, search_text)
        return query

    def list_records(self, *, student_id=None, class_id=None, enrollment_id=None, income_type=None,
                     payment_method=None, payment_period=None, date_from=None, date_to=None,
                     search_text=None, offset: int = 0, limit: int = 20, finance_period_start=None,
                     status: Optional[str] = Income.STATUS_ACTIVE, sort_by: str = "payment_date",
                     ascending: bool = False, invoice_status: Optional[str] = None) -> List[Income]:
        query = self._session.query(Income).options(*self._load_options())
        query = self._apply_filters(
            query, student_id=student_id, class_id=class_id, enrollment_id=enrollment_id,
            income_type=income_type, payment_method=payment_method, payment_period=payment_period,
            date_from=date_from, date_to=date_to, search_text=search_text,
            finance_period_start=finance_period_start, status=status,
            invoice_status=invoice_status,
        )
        sort_column = self._SORT_COLUMNS.get(sort_by, Income.payment_date)
        primary_order = sort_order(self._session, sort_column, ascending)
        return query.order_by(primary_order, desc(Income.created_at), desc(Income.id)).offset(max(0, offset)).limit(max(1, limit)).all()

    def count_records(self, *, student_id=None, class_id=None, enrollment_id=None, income_type=None,
                      payment_method=None, payment_period=None, date_from=None, date_to=None,
                      search_text=None, finance_period_start=None,
                      status: Optional[str] = Income.STATUS_ACTIVE,
                      invoice_status: Optional[str] = None) -> int:
        query = self._session.query(Income)
        query = self._apply_filters(
            query, student_id=student_id, class_id=class_id, enrollment_id=enrollment_id,
            income_type=income_type, payment_method=payment_method, payment_period=payment_period,
            date_from=date_from, date_to=date_to, search_text=search_text,
            finance_period_start=finance_period_start, status=status,
            invoice_status=invoice_status,
        )
        return query.count()

    def sum_records(self, *, student_id=None, class_id=None, enrollment_id=None, income_type=None,
                    payment_method=None, payment_period=None, date_from=None, date_to=None,
                    search_text=None, finance_period_start=None,
                    status: Optional[str] = Income.STATUS_ACTIVE,
                    invoice_status: Optional[str] = None) -> Decimal:
        query = self._session.query(func.coalesce(func.sum(Income.amount), 0))
        query = self._apply_filters(
            query,
            student_id=student_id,
            class_id=class_id,
            enrollment_id=enrollment_id,
            income_type=income_type,
            payment_method=payment_method,
            payment_period=payment_period,
            date_from=date_from,
            date_to=date_to,
            search_text=search_text,
            finance_period_start=finance_period_start,
            status=status,
            invoice_status=invoice_status,
        )
        return self._decimal(query.scalar())

    def list_active(self, student_id=None, class_id=None, income_type=None, payment_method=None,
                    payment_period=None, date_from=None, date_to=None, search_text=None,
                    offset: int = 0, limit: int = 20, finance_period_start=None,
                    sort_by: str = "payment_date", ascending: bool = False) -> List[Income]:
        return self.list_records(
            student_id=student_id, class_id=class_id, income_type=income_type,
            payment_method=payment_method, payment_period=payment_period, date_from=date_from,
            date_to=date_to, search_text=search_text, offset=offset, limit=limit,
            finance_period_start=finance_period_start, status=Income.STATUS_ACTIVE,
            sort_by=sort_by, ascending=ascending,
        )

    def count_active(self, student_id=None, class_id=None, income_type=None, payment_method=None,
                     payment_period=None, date_from=None, date_to=None, search_text=None,
                     finance_period_start=None) -> int:
        return self.count_records(
            student_id=student_id, class_id=class_id, income_type=income_type,
            payment_method=payment_method, payment_period=payment_period, date_from=date_from,
            date_to=date_to, search_text=search_text, finance_period_start=finance_period_start,
            status=Income.STATUS_ACTIVE,
        )

    def list_tuition_for_enrollment_including_history(
        self, enrollment_id: int
    ) -> List[Income]:
        """Load every Tuition Income attribution, including voided/deleted history."""
        return (
            self._session.query(Income)
            .filter(
                Income.income_type == "Tuition",
                Income.enrollment_id == enrollment_id,
            )
            .order_by(Income.id)
            .all()
        )

    def reattribute_tuition_enrollment(
        self,
        source_enrollment_id: int,
        target_enrollment_id: int,
    ) -> List[int]:
        """Move Tuition Income attribution without changing cash/accounting facts."""
        rows = self.list_tuition_for_enrollment_including_history(source_enrollment_id)
        moved = []
        for income in rows:
            income.enrollment_id = target_enrollment_id
            moved.append(int(income.id))
        return moved

    def list_unattributed_tuition(self, *, student_id=None, class_id=None) -> List[Income]:
        query = self._session.query(Income).options(*self._load_options()).filter(
            Income.deleted_at.is_(None), Income.income_type == "Tuition", Income.enrollment_id.is_(None)
        )
        if student_id is not None:
            query = query.filter(Income.student_id == student_id)
        if class_id is not None:
            query = query.filter(Income.class_id == class_id)
        return query.order_by(asc(Income.payment_date), asc(Income.id)).all()

    @staticmethod
    def _money(value) -> Decimal:
        """Normalize a SQL aggregate result to the Numeric(14, 4) money scale."""
        return Decimal(str(value or 0)).quantize(Decimal("0.0001"))

    @staticmethod
    def _decimal(value) -> Decimal:
        """Normalize an individual ledger value to the canonical money scale."""
        return IncomeRepository._money(value)

    def _non_cash_query(
        self, enrollment_ids: Sequence[int], as_of_date: Optional[date], *entities
    ):
        """Credits and their reversals. ``refund_income`` belongs to the refund of a reversal.

        A reversal follows that Income: voiding or deleting the refund gives the
        credit back, and both count from the same date.
        """
        refund, refund_income = aliased(TuitionAdjustment), aliased(Income)
        is_credit = [TuitionAdjustment.kind == TuitionAdjustment.KIND_CREDIT]
        is_reversal = [
            TuitionAdjustment.kind == TuitionAdjustment.KIND_CREDIT_REVERSAL,
            refund_income.deleted_at.is_(None),
            refund_income.status == Income.STATUS_ACTIVE,
        ]
        if as_of_date is not None:
            is_credit.append(TuitionAdjustment.adjustment_date <= as_of_date)
            is_reversal.append(refund_income.payment_date <= as_of_date)
        effective_date = case(
            (TuitionAdjustment.kind == TuitionAdjustment.KIND_CREDIT, TuitionAdjustment.adjustment_date),
            else_=refund_income.payment_date,
        )
        return (
            self._session.query(*(entities or (TuitionAdjustment, effective_date)))
            .select_from(TuitionAdjustment)
            .outerjoin(refund, refund.id == TuitionAdjustment.origin_adjustment_id)
            .outerjoin(refund_income, refund_income.id == refund.linked_income_id)
            .filter(
                TuitionAdjustment.enrollment_id.in_(enrollment_ids),
                or_(and_(*is_credit), and_(*is_reversal)),
            )
        )

    def list_active_tuition_settlement_components(
        self,
        enrollment_id: int,
        *,
        as_of_date: Optional[date] = None,
    ) -> Tuple[TuitionSettlementComponent, ...]:
        """Return the canonical settlement components used to compute settled tuition.

        Each component is signed, so summing the returned amounts reconciles to the
        effective settled tuition. Cash/bank refunds are represented by their negative
        Income row. REFUND TuitionAdjustment rows are intentionally excluded because
        each is linked to that Income and including both would double-count the refund.
        """
        payment_query = self._session.query(Income).filter(
            Income.deleted_at.is_(None),
            Income.status == Income.STATUS_ACTIVE,
            Income.income_type == "Tuition",
            Income.enrollment_id == enrollment_id,
        )
        if as_of_date is not None:
            payment_query = payment_query.filter(Income.payment_date <= as_of_date)

        components = []
        for income in payment_query.all():
            amount = self._decimal(income.amount)
            components.append(
                TuitionSettlementComponent(
                    kind=(
                        TuitionSettlementComponent.KIND_REFUND
                        if amount < 0
                        else TuitionSettlementComponent.KIND_PAYMENT
                    ),
                    source=TuitionSettlementComponent.SOURCE_INCOME,
                    source_id=int(income.id),
                    effective_date=income.payment_date,
                    amount=amount,
                    wallet=income.payment_method,
                    note=income.note,
                )
            )

        for adjustment, effective_date in self._non_cash_query([enrollment_id], as_of_date).all():
            is_credit = adjustment.kind == TuitionAdjustment.KIND_CREDIT
            components.append(
                TuitionSettlementComponent(
                    kind=(
                        TuitionSettlementComponent.KIND_CREDIT_ADJUSTMENT
                        if is_credit
                        else TuitionSettlementComponent.KIND_CREDIT_REVERSAL
                    ),
                    source=TuitionSettlementComponent.SOURCE_ADJUSTMENT,
                    source_id=int(adjustment.id),
                    effective_date=effective_date,
                    amount=self._decimal(adjustment.amount) if is_credit
                    else -self._decimal(adjustment.amount),
                    note=adjustment.reason,
                )
            )

        incoming_query = self._session.query(EnrollmentTransfer).filter(
            EnrollmentTransfer.target_enrollment_id == enrollment_id,
            EnrollmentTransfer.transferred_credit != 0,
        )
        outgoing_query = self._session.query(EnrollmentTransfer).filter(
            EnrollmentTransfer.source_enrollment_id == enrollment_id,
            EnrollmentTransfer.transferred_credit != 0,
        )
        if as_of_date is not None:
            cutoff = datetime.combine(as_of_date, time.max)
            incoming_query = incoming_query.filter(EnrollmentTransfer.transferred_at <= cutoff)
            outgoing_query = outgoing_query.filter(EnrollmentTransfer.transferred_at <= cutoff)

        for transfer in incoming_query.all():
            components.append(
                TuitionSettlementComponent(
                    kind=TuitionSettlementComponent.KIND_TRANSFER_IN,
                    source=TuitionSettlementComponent.SOURCE_TRANSFER,
                    source_id=int(transfer.id),
                    effective_date=transfer.transferred_at.date(),
                    amount=self._decimal(transfer.transferred_credit),
                    note=transfer.reason,
                    counterparty_enrollment_id=int(transfer.source_enrollment_id),
                )
            )
        for transfer in outgoing_query.all():
            components.append(
                TuitionSettlementComponent(
                    kind=TuitionSettlementComponent.KIND_TRANSFER_OUT,
                    source=TuitionSettlementComponent.SOURCE_TRANSFER,
                    source_id=int(transfer.id),
                    effective_date=transfer.transferred_at.date(),
                    amount=-self._decimal(transfer.transferred_credit),
                    note=transfer.reason,
                    counterparty_enrollment_id=int(transfer.target_enrollment_id),
                )
            )

        return tuple(
            sorted(
                components,
                key=lambda item: (
                    item.effective_date,
                    self._SETTLEMENT_KIND_ORDER[item.kind],
                    item.source_id,
                ),
            )
        )

    def list_payment_time_credit_keys_for_enrollment(self, enrollment_id: int) -> Tuple[str, ...]:
        """Return payment-time discount identity markers for safe Income mutation.

        The immutable credit ledger is repository-owned; application services
        must never query SQLAlchemy sessions directly. Legacy UUID-only keys
        remain intentionally ambiguous rather than guessed.
        """
        rows = self._session.query(TuitionAdjustment.idempotency_key).filter(
            TuitionAdjustment.kind == TuitionAdjustment.KIND_CREDIT,
            TuitionAdjustment.enrollment_id == enrollment_id,
            TuitionAdjustment.idempotency_key.like("tuition-payment-credit:%"),
        ).all()
        return tuple(key for (key,) in rows)

    def sum_active_tuition_for_enrollment(self, enrollment_id: int, *, as_of_date: Optional[date] = None) -> Decimal:
        """Return effective settled tuition: money, credits and transfers together."""
        return self.get_settled_tuition(enrollment_id, as_of_date=as_of_date).total

    def get_settled_tuition(
        self, enrollment_id: int, *, as_of_date: Optional[date] = None
    ) -> SettledTuition:
        """Return effective settled tuition without materializing ledger ORM rows."""
        return self.get_settled_tuition_of([enrollment_id], as_of_date=as_of_date)[enrollment_id]

    def get_settled_tuition_of(
        self, enrollment_ids: Sequence[int], *, as_of_date: Optional[date] = None
    ) -> Dict[int, SettledTuition]:
        """Settled tuition of each of these Enrollments, in four statements for all.

        The filters intentionally mirror ``list_active_tuition_settlement_components``.
        TUITION-19 regression tests assert that both paths reconcile, while this
        aggregate path remains efficient for OutstandingService list/batch reads.
        """
        enrollment_ids = list(enrollment_ids)
        if not enrollment_ids:
            return {}
        payment_query = self._session.query(
            Income.enrollment_id, func.coalesce(func.sum(Income.amount), 0)
        ).filter(
            Income.deleted_at.is_(None),
            Income.status == Income.STATUS_ACTIVE,
            Income.income_type == "Tuition",
            Income.enrollment_id.in_(enrollment_ids),
        )
        if as_of_date is not None:
            payment_query = payment_query.filter(Income.payment_date <= as_of_date)
        paid = dict(payment_query.group_by(Income.enrollment_id).all())

        signed_credit = case(
            (TuitionAdjustment.kind == TuitionAdjustment.KIND_CREDIT, TuitionAdjustment.amount),
            else_=-TuitionAdjustment.amount,
        )
        non_cash_credit = dict(self._non_cash_query(
            enrollment_ids, as_of_date,
            TuitionAdjustment.enrollment_id, func.coalesce(func.sum(signed_credit), 0),
        ).group_by(TuitionAdjustment.enrollment_id).all())

        incoming = self._moved_credit(
            EnrollmentTransfer.target_enrollment_id, enrollment_ids, as_of_date
        )
        outgoing = self._moved_credit(
            EnrollmentTransfer.source_enrollment_id, enrollment_ids, as_of_date
        )
        nothing = (0, 0, 0)
        result = {}
        for enrollment_id in enrollment_ids:
            money = self._decimal(paid.get(enrollment_id))
            total_in, cash_in, unknown_in = incoming.get(enrollment_id, nothing)
            total_out, cash_out, unknown_out = outgoing.get(enrollment_id, nothing)
            total = (
                money
                + self._decimal(non_cash_credit.get(enrollment_id))
                + self._decimal(total_in)
                - self._decimal(total_out)
            )
            cash = None
            if not unknown_in and not unknown_out:
                cash = money + self._decimal(cash_in) - self._decimal(cash_out)
            result[enrollment_id] = SettledTuition(total=total, cash=cash)
        return result

    def _moved_credit(
        self, side, enrollment_ids: Sequence[int], as_of_date: Optional[date]
    ) -> Dict[int, tuple]:
        """By Enrollment on that side: credit moved, its real money, and how many rows
        do not say how much money they moved."""
        query = self._session.query(
            side,
            func.coalesce(func.sum(EnrollmentTransfer.transferred_credit), 0),
            func.coalesce(func.sum(EnrollmentTransfer.transferred_cash), 0),
            func.count(EnrollmentTransfer.id) - func.count(EnrollmentTransfer.transferred_cash),
        ).filter(side.in_(enrollment_ids), EnrollmentTransfer.transferred_credit != 0)
        if as_of_date is not None:
            query = query.filter(
                EnrollmentTransfer.transferred_at <= datetime.combine(as_of_date, time.max)
            )
        return {row[0]: tuple(row[1:]) for row in query.group_by(side).all()}

    def aggregate_active_tuition_by_student_class(self, *, finance_period_start: date, date_from: date,
                                                  date_to: date, income_type: str = "Tuition",
                                                  student_id=None, class_id=None):
        query = self._session.query(
            Income.student_id, Income.class_id, func.coalesce(func.sum(Income.amount), 0)
        ).filter(
            Income.deleted_at.is_(None), Income.status == Income.STATUS_ACTIVE,
            Income.income_type == income_type, Income.finance_period_start == finance_period_start,
            Income.payment_date >= date_from, Income.payment_date <= date_to,
            Income.student_id.isnot(None), Income.class_id.isnot(None),
        )
        if student_id is not None:
            query = query.filter(Income.student_id == student_id)
        if class_id is not None:
            query = query.filter(Income.class_id == class_id)
        return [
            (student_id, class_id, self._decimal(amount))
            for student_id, class_id, amount in query.group_by(
                Income.student_id, Income.class_id
            ).all()
        ]

    def aggregate_active_amounts_by_payment_method(self, *, finance_period_start: Optional[date] = None,
                                                   date_from: date, date_to: date):
        totals = {}
        for payment_method, _, amount in self.aggregate_active_amounts_by_invoice(
            finance_period_start=finance_period_start, date_from=date_from, date_to=date_to
        ):
            totals[payment_method] = totals.get(payment_method, Decimal("0")) + amount
        return list(totals.items())

    def aggregate_active_amounts_by_invoice(self, *, finance_period_start: Optional[date] = None,
                                            date_from: date, date_to: date):
        """(payment method, invoice status, amount); the status is None if unclassified."""
        query = self._session.query(
            Income.payment_method, Income.invoice_status, func.coalesce(func.sum(Income.amount), 0)
        ).filter(
            Income.deleted_at.is_(None), Income.status == Income.STATUS_ACTIVE,
            Income.payment_date >= date_from, Income.payment_date <= date_to,
        )
        if finance_period_start is not None:
            query = query.filter(Income.finance_period_start == finance_period_start)
        return [
            (payment_method, invoice_status, self._decimal(amount))
            for payment_method, invoice_status, amount in query.group_by(
                Income.payment_method, Income.invoice_status
            ).all()
        ]

    def delete(self, income: Income) -> None:
        income.deleted_at = get_clock().now()
