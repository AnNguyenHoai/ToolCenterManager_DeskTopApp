# -*- coding: utf-8 -*-
"""Finance dashboard with FinancePeriod-aware KPIs and transaction drill-down."""
import logging
from datetime import date
from typing import Optional

from PySide6.QtCore import QEvent, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QScrollArea,
    QFrame,
    QLabel,
)

from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.services.finance_dashboard_service import FinanceDashboardService
from centermanager.services.opening_balance import format_money
from centermanager.ui.page_loading import Read
from centermanager.ui.shared import StatisticGrid, DataTable, LoadingWidget, ChartCard, SectionHeader
from centermanager.ui.design_system.foundation import Button, ButtonVariant, ComponentSize
from centermanager.ui.design_system.tokens import COLORS, SPACING

logger = logging.getLogger(__name__)


class FinanceDashboardPage(QWidget):
    """Read-only Finance overview driven by the workspace shared period."""

    SHOWN_AREAS = frozenset({
        DataArea.FINANCE, DataArea.STUDENTS, DataArea.CLASSES, DataArea.ENROLLMENTS,
        DataArea.SESSIONS,
    })

    income_selected = Signal(int)
    expense_selected = Signal(int)
    drilldown_requested = Signal(str)

    def __init__(
        self,
        dashboard_service: FinanceDashboardService,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._service = dashboard_service
        self._income_ids: list[int] = []
        self._expense_ids: list[int] = []
        self._target_date = get_clock().today()
        self._period_start: Optional[date] = None
        self._period_end: Optional[date] = None
        self._period_configured: Optional[bool] = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(f"background: {COLORS['background']};")

        container = QWidget()
        container.setStyleSheet(f"background: {COLORS['background']};")
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(
            SPACING['lg'], SPACING['lg'], SPACING['lg'], SPACING['lg']
        )
        container_layout.setSpacing(SPACING['xl'])

        self.stats_grid = StatisticGrid()
        # The charts may need more room than the window has. The page then scrolls
        # sideways, but the money cards stay within what is visible (BUG-014).
        cards_row = QHBoxLayout()
        cards_row.addWidget(self.stats_grid, 1)
        cards_row.addStretch(0)
        container_layout.addLayout(cards_row)
        self._viewport = scroll.viewport()
        self._viewport.installEventFilter(self)
        self.scope_help = QLabel(self._dashboard_scope_text({}))
        self.scope_help.setWordWrap(True)
        self.scope_help.setStyleSheet("color: #536479; font-size: 12px;")
        container_layout.addWidget(self.scope_help)
        self.opening_label = QLabel("")
        self.opening_label.setWordWrap(True)
        self.opening_label.setVisible(False)
        container_layout.addWidget(self.opening_label)
        self.wallet_label = QLabel("")
        self.wallet_label.setWordWrap(True)
        self.wallet_label.setVisible(False)
        container_layout.addWidget(self.wallet_label)

        drilldown_row = QHBoxLayout()
        drilldown_row.setSpacing(SPACING['sm'])
        for label, page_id in (
            ("View Income", "income"),
            ("View Expense", "expense"),
            ("View Outstanding", "outstanding"),
        ):
            button = Button(
                label,
                variant=ButtonVariant.GHOST,
                size=ComponentSize.SMALL,
                parent=container,
            )
            button.clicked.connect(
                lambda _checked=False, target=page_id: self.drilldown_requested.emit(target)
            )
            drilldown_row.addWidget(button)
        drilldown_row.addStretch()
        container_layout.addLayout(drilldown_row)

        self.cash_vs_bank_chart = ChartCard(
            "Cash vs Bank - Inflow / Outflow (Selected Period, VND)", "bar"
        )
        container_layout.addWidget(self.cash_vs_bank_chart)

        income_section = QWidget()
        income_layout = QVBoxLayout(income_section)
        income_layout.setContentsMargins(0, 0, 0, 0)
        income_layout.setSpacing(SPACING['sm'])
        income_layout.addWidget(SectionHeader("Recent Income in Selected Period"))
        self.income_table = DataTable([
            {"key": "payment_date", "label": "Date", "sortable": False},
            {"key": "student_name", "label": "Student", "sortable": False},
            {"key": "class_name", "label": "Class", "sortable": False},
            {"key": "income_type", "label": "Type", "sortable": False},
            {"key": "amount", "label": "Amount", "sortable": False},
            {"key": "payment_method", "label": "Method", "sortable": False},
        ], page_size=10)
        self.income_table.setMaximumHeight(300)
        self.income_table.row_double_clicked.connect(self._on_income_row_double_clicked)
        income_layout.addWidget(self.income_table)
        container_layout.addWidget(income_section)

        payment_method_row = QHBoxLayout()
        payment_method_row.setContentsMargins(0, 0, 0, 0)
        payment_method_row.setSpacing(SPACING["md"])
        self.revenue_method_chart = ChartCard(
            "Revenue by Payment Method (Selected Period)", "pie"
        )
        self.expense_method_chart = ChartCard(
            "Expense by Payment Method (Selected Period)", "pie"
        )
        payment_method_row.addWidget(self.revenue_method_chart, 1)
        payment_method_row.addWidget(self.expense_method_chart, 1)
        container_layout.addLayout(payment_method_row)

        expense_section = QWidget()
        expense_layout = QVBoxLayout(expense_section)
        expense_layout.setContentsMargins(0, 0, 0, 0)
        expense_layout.setSpacing(SPACING['sm'])
        expense_layout.addWidget(SectionHeader("Recent Expense in Selected Period"))
        self.expense_table = DataTable([
            {"key": "payment_date", "label": "Date", "sortable": False},
            {"key": "category", "label": "Category", "sortable": False},
            {"key": "description", "label": "Description", "sortable": False},
            {"key": "amount", "label": "Amount", "sortable": False},
            {"key": "status", "label": "Status", "sortable": False},
        ], page_size=10)
        self.expense_table.setMaximumHeight(300)
        self.expense_table.row_double_clicked.connect(self._on_expense_row_double_clicked)
        expense_layout.addWidget(self.expense_table)
        container_layout.addWidget(expense_section)

        container_layout.addStretch()
        scroll.setWidget(container)
        layout.addWidget(scroll)

        self.loading = LoadingWidget()
        self.loading.setVisible(False)
        layout.addWidget(self.loading)

    def page_reads(self, *, target_date, period_start, period_end, period_configured):
        yield [Read(
            self._service, "get_dashboard_data", target_date=target_date,
            period_start=period_start, period_end=period_end,
            period_configured=period_configured,
        )]

    def refresh(
        self,
        target_date: Optional[date] = None,
        period_start=None,
        period_end=None,
        period_configured=None,
        **_kwargs,
    ) -> None:
        if target_date is not None:
            self._target_date = target_date
        self._period_start = period_start
        self._period_end = period_end
        self._period_configured = period_configured

        self.loading.setVisible(True)
        try:
            data = self._service.get_dashboard_data(
                target_date=self._target_date,
                period_start=self._period_start,
                period_end=self._period_end,
                period_configured=self._period_configured,
            )
            self._update_kpis(data)
            self.scope_help.setText(self._dashboard_scope_text(data))
            self._show_opening(data.get("opening_balance"))
            self._show_wallets(data.get("wallet_position"))
            self._update_income_table(data.get("recent_income", []))
            self._update_expense_table(data.get("recent_expense", []))

            cash_vs_bank = data.get("cash_vs_bank", {})
            cash = cash_vs_bank.get("Cash", {})
            bank = cash_vs_bank.get("Bank", {})
            self.cash_vs_bank_chart.set_data([
                ("Cash In", cash.get("income", 0)),
                ("Cash Out", cash.get("expense", 0)),
                ("Bank In", bank.get("income", 0)),
                ("Bank Out", bank.get("expense", 0)),
            ])

            revenue_method = data.get("revenue_by_method_period", {})
            self.revenue_method_chart.set_data(
                list(revenue_method.items()) if revenue_method else [("No data", 0)]
            )
            expense_method = data.get("expense_by_method_period", {})
            self.expense_method_chart.set_data(
                list(expense_method.items()) if expense_method else [("No data", 0)]
            )
        except Exception:
            logger.exception("Failed to refresh finance dashboard")
            self._show_error()
        finally:
            self.loading.setVisible(False)

    def _show_opening(self, opening: Optional[dict]) -> None:
        """The same balance as on the Settlement page; hidden without access to it."""
        self.opening_label.setVisible(opening is not None)
        if opening is None:
            self.opening_label.clear()
            return
        text = "Số dư đầu kỳ: "
        if opening["Cash"] is not None and opening["Bank"] is not None:
            text += (
                f"Cash {format_money(opening['Cash'])} · Bank {format_money(opening['Bank'])}. "
            )
        self.opening_label.setText((text + opening["note"]).strip())

    def _show_wallets(self, wallets: Optional[dict]) -> None:
        """Transfers between the wallets and the expected balances, where known."""
        parts = []
        if wallets is not None:
            to_bank, to_cash = wallets["Bank"]["transfer_in"], wallets["Cash"]["transfer_in"]
            if to_bank or to_cash:
                parts.append(
                    f"Chuyển ví trong kỳ: Cash → Bank {format_money(to_bank)} · "
                    f"Bank → Cash {format_money(to_cash)} (không tính vào thu hay chi)."
                )
            cash, bank = wallets["Cash"]["expected"], wallets["Bank"]["expected"]
            if cash is not None and bank is not None:
                parts.append(
                    f"Số dư dự kiến: Cash {format_money(cash)} · Bank {format_money(bank)}."
                )
        self.wallet_label.setText(" ".join(parts))
        self.wallet_label.setVisible(bool(parts))

    @staticmethod
    def _dashboard_scope_text(data: dict) -> str:
        info = (
            "Income: active receipts; Expense: Paid/Completed only. "
            "Net: receipts minus paid expenses in the selected period. "
            "Tuition debt: open balances across ALL Enrollment wallets."
        )
        if "expense_recorded_period" in data:
            recorded = data["expense_recorded_period"]
            pending = data.get("expense_pending_period", 0)
            paid = data.get("expense_period", 0)
            info += (
                f" Expense ledger this period: recorded {recorded:,.0f} VND; "
                f"Pending {pending:,.0f} VND; paid {paid:,.0f} VND."
            )
            if paid == 0 and recorded > 0:
                info += (
                    " Recorded expenses are not counted as cash outflow "
                    "until marked Paid/Completed. Review Expense status and dates."
                )
            elif paid == 0 and recorded == 0:
                info += " No active expense rows have the selected payment dates."
        elif data.get("period_configured", True) and (
            data.get("revenue_period", 0) > 0
            and data.get("expense_period", 0) == 0
        ):
            info += " No paid expense counted; review Expense status and dates."
        return info

    def eventFilter(self, watched, event) -> bool:
        if watched is self._viewport and event.type() == QEvent.Type.Resize:
            self.stats_grid.setMaximumWidth(max(1, event.size().width() - 2 * SPACING['lg']))
        return super().eventFilter(watched, event)

    def _update_kpis(self, data: dict) -> None:
        def fmt_money(value):
            return f"{value:,.0f} VND"

        self.stats_grid.set_metrics([
            {"icon": "income", "label": "Income Selected Period", "value": fmt_money(data.get("revenue_period", 0)), "tone": "success"},
            {"icon": "expense", "label": "Paid Expense Selected Period", "value": fmt_money(data.get("expense_period", 0)), "tone": "danger"},
            {"icon": "finance", "label": "Net Cash Flow Selected Period", "value": fmt_money(data.get("net_cash_flow", 0)), "tone": "primary"},
            {"icon": "warning", "label": "Outstanding Tuition (all courses)", "value": fmt_money(data.get("total_outstanding", 0)), "tone": "warning"},
            {"icon": "income", "label": "Income Today", "value": fmt_money(data.get("revenue_today", 0)), "tone": "success"},
            {"icon": "expense", "label": "Expense Today", "value": fmt_money(data.get("expense_today", 0)), "tone": "danger"},
            {"icon": "student", "label": "Students With Debt (all courses)", "value": str(data.get("students_with_debt", 0)), "tone": "warning"},
            {"icon": "warning", "label": "Tuition Not Configured", "value": str(data.get("unconfigured_tuition_count", 0)), "tone": "warning"},
        ], columns=4)

    def _update_income_table(self, incomes: list) -> None:
        self._income_ids = [income.id for income in incomes]
        data = [{
            "_id": inc.id,
            "payment_date": inc.payment_date.strftime("%d/%m/%Y"),
            "student_name": inc.student.full_name if inc.student else "-",
            "class_name": inc.class_.name if inc.class_ else "-",
            "income_type": inc.income_type,
            "amount": f"{inc.amount:,.0f}",
            "payment_method": inc.payment_method,
        } for inc in incomes]
        self.income_table.set_data(data, len(data))

    def _update_expense_table(self, expenses: list) -> None:
        self._expense_ids = [expense.id for expense in expenses]
        data = []
        for exp in expenses:
            description = exp.description or ""
            data.append({
                "_id": exp.id,
                "payment_date": exp.payment_date.strftime("%d/%m/%Y"),
                "category": exp.category or "-",
                "description": description[:40] + ("..." if len(description) > 40 else ""),
                "amount": f"{exp.amount:,.0f}",
                "status": exp.status or "-",
            })
        self.expense_table.set_data(data, len(data))

    def _on_income_row_double_clicked(self, row: int) -> None:
        data_index = self.income_table.data_index_for_visible_row(row)
        if 0 <= data_index < len(self._income_ids):
            self.income_selected.emit(self._income_ids[data_index])

    def _on_expense_row_double_clicked(self, row: int) -> None:
        data_index = self.expense_table.data_index_for_visible_row(row)
        if 0 <= data_index < len(self._expense_ids):
            self.expense_selected.emit(self._expense_ids[data_index])

    def show_not_loaded(self) -> None:
        self._show_error()

    def _show_error(self) -> None:
        self._income_ids = []
        self._expense_ids = []
        self._show_opening(None)
        self._show_wallets(None)
        self.stats_grid.set_metrics([
            {"icon": "warning", "label": "Income Selected Period", "value": "Error", "tone": "danger"},
            {"icon": "warning", "label": "Expense Selected Period", "value": "Error", "tone": "danger"},
            {"icon": "warning", "label": "Net Selected Period", "value": "Error", "tone": "danger"},
            {"icon": "warning", "label": "Outstanding Tuition", "value": "Error", "tone": "danger"},
            {"icon": "warning", "label": "Income Today", "value": "Error", "tone": "danger"},
            {"icon": "warning", "label": "Expense Today", "value": "Error", "tone": "danger"},
            {"icon": "warning", "label": "Students With Debt", "value": "Error", "tone": "danger"},
            {"icon": "warning", "label": "Tuition Not Configured", "value": "Error", "tone": "danger"},
        ], columns=4)
        self.cash_vs_bank_chart.set_data([])
        self.revenue_method_chart.set_data([])
        self.expense_method_chart.set_data([])
        self.income_table.set_data([], 0)
        self.expense_table.set_data([], 0)
