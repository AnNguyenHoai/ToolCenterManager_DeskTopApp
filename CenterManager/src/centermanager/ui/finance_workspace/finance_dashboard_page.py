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
from centermanager.ui.page_loading import Read, refresh_page
from centermanager.ui.shared import StatisticGrid, DataTable, LoadingWidget, ChartCard, SectionHeader
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.page import HeadBar
from centermanager.ui.finance_workspace.list_parts import expense_status_text
from centermanager.ui.words import (
    EXPENSE_CATEGORIES, INCOME_TYPES, amount_text, choice_text, money_text, wallet_text,
)
from centermanager.ui.design_system.foundation import Button, ButtonVariant, ComponentSize
from centermanager.ui.design_system.tokens import SPACING

logger = logging.getLogger(__name__)


def _by_wallet(amounts: dict) -> list[tuple[str, object]]:
    return [(wallet_text(method), amount) for method, amount in amounts.items()]


def _money(value) -> str:
    return money_text(value, exact=True)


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
        self.head_bar = HeadBar()
        self.refresh_action = self.head_bar.more.add("Tải lại", lambda: refresh_page(self))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        container = QWidget()
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(
            0, 0, SPACING['sm'], SPACING['md']
        )
        container_layout.setSpacing(SPACING['lg'])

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
        set_role(self.scope_help, "quiet")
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
            ("Xem Thu", "income"),
            ("Xem Chi", "expense"),
            ("Xem Công nợ", "outstanding"),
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
            "Tiền vào và tiền ra theo ví trong kỳ", "bar", money=True
        )
        container_layout.addWidget(self.cash_vs_bank_chart)

        income_section = QWidget()
        income_layout = QVBoxLayout(income_section)
        income_layout.setContentsMargins(0, 0, 0, 0)
        income_layout.setSpacing(SPACING['sm'])
        income_layout.addWidget(SectionHeader("Khoản thu gần đây trong kỳ"))
        self.income_table = DataTable([
            {"key": "payment_date", "label": "Ngày", "sortable": False},
            {"key": "student_name", "label": "Học sinh", "sortable": False},
            {"key": "class_name", "label": "Lớp", "sortable": False},
            {"key": "income_type", "label": "Loại thu", "sortable": False},
            {"key": "amount", "label": "Số tiền", "sortable": False, "align": "right"},
            {"key": "payment_method", "label": "Hình thức", "sortable": False},
        ], page_size=10)
        self.income_table.setMaximumHeight(300)
        self.income_table.row_double_clicked.connect(self._on_income_row_double_clicked)
        income_layout.addWidget(self.income_table)
        container_layout.addWidget(income_section)

        payment_method_row = QHBoxLayout()
        payment_method_row.setContentsMargins(0, 0, 0, 0)
        payment_method_row.setSpacing(SPACING["md"])
        self.revenue_method_chart = ChartCard(
            "Thu theo hình thức trong kỳ", "pie", money=True
        )
        self.expense_method_chart = ChartCard(
            "Chi theo hình thức trong kỳ", "pie", money=True
        )
        payment_method_row.addWidget(self.revenue_method_chart, 1)
        payment_method_row.addWidget(self.expense_method_chart, 1)
        container_layout.addLayout(payment_method_row)

        expense_section = QWidget()
        expense_layout = QVBoxLayout(expense_section)
        expense_layout.setContentsMargins(0, 0, 0, 0)
        expense_layout.setSpacing(SPACING['sm'])
        expense_layout.addWidget(SectionHeader("Khoản chi gần đây trong kỳ"))
        self.expense_table = DataTable([
            {"key": "payment_date", "label": "Ngày", "sortable": False},
            {"key": "category", "label": "Danh mục", "sortable": False},
            {"key": "description", "label": "Nội dung", "sortable": False},
            {"key": "amount", "label": "Số tiền", "sortable": False, "align": "right"},
            {"key": "status", "label": "Trạng thái", "sortable": False},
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
                ("Tiền mặt vào", cash.get("income", 0)),
                ("Tiền mặt ra", cash.get("expense", 0)),
                ("Ngân hàng vào", bank.get("income", 0)),
                ("Ngân hàng ra", bank.get("expense", 0)),
            ])

            revenue_method = data.get("revenue_by_method_period", {})
            self.revenue_method_chart.set_data(
                _by_wallet(revenue_method)
            )
            expense_method = data.get("expense_by_method_period", {})
            self.expense_method_chart.set_data(
                _by_wallet(expense_method)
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
                f"Tiền mặt {_money(opening['Cash'])} · Ngân hàng {_money(opening['Bank'])}. "
            )
        self.opening_label.setText((text + opening["note"]).strip())

    def _show_wallets(self, wallets: Optional[dict]) -> None:
        """Transfers between the wallets and the expected balances, where known."""
        parts = []
        if wallets is not None:
            to_bank, to_cash = wallets["Bank"]["transfer_in"], wallets["Cash"]["transfer_in"]
            if to_bank or to_cash:
                parts.append(
                    f"Chuyển ví trong kỳ: Tiền mặt → Ngân hàng {_money(to_bank)} · "
                    f"Ngân hàng → Tiền mặt {_money(to_cash)} (không tính vào thu hay chi)."
                )
            cash, bank = wallets["Cash"]["expected"], wallets["Bank"]["expected"]
            if cash is not None and bank is not None:
                parts.append(
                    f"Số dư dự kiến: Tiền mặt {_money(cash)} · Ngân hàng {_money(bank)}."
                )
        self.wallet_label.setText(" ".join(parts))
        self.wallet_label.setVisible(bool(parts))

    @staticmethod
    def _dashboard_scope_text(data: dict) -> str:
        info = (
            "Thu: các khoản thu còn hiệu lực trong kỳ. Chi: chỉ các khoản đã chi. "
            "Chênh lệch: thu trừ chi trong kỳ. "
            "Học phí còn nợ: của mọi ghi danh, không theo kỳ."
        )
        if "expense_recorded_period" in data:
            recorded = data["expense_recorded_period"]
            pending = data.get("expense_pending_period", 0)
            paid = data.get("expense_period", 0)
            info += (
                f" Sổ chi trong kỳ: đã ghi {money_text(recorded)}; "
                f"chưa hoàn trả {money_text(pending)}; đã chi {money_text(paid)}."
            )
            if paid == 0 and recorded > 0:
                info += (
                    " Khoản đã ghi chưa tính vào tiền chi cho tới khi đã chi hoặc đã hoàn trả. "
                    "Xem lại trạng thái và ngày của khoản chi."
                )
            elif paid == 0 and recorded == 0:
                info += " Không có khoản chi nào có ngày chi trong kỳ."
        elif data.get("period_configured", True) and (
            data.get("revenue_period", 0) > 0
            and data.get("expense_period", 0) == 0
        ):
            info += " Chưa có khoản nào đã chi; xem lại trạng thái và ngày của khoản chi."
        return info

    def eventFilter(self, watched, event) -> bool:
        if watched is self._viewport and event.type() == QEvent.Type.Resize:
            self.stats_grid.setMaximumWidth(max(1, event.size().width() - SPACING['sm']))
        return super().eventFilter(watched, event)

    def _update_kpis(self, data: dict) -> None:
        fmt_money = money_text
        self.stats_grid.set_metrics([
            {"icon": "income", "label": "Thu trong kỳ", "value": fmt_money(data.get("revenue_period", 0)), "tone": "success"},
            {"icon": "expense", "label": "Đã chi trong kỳ", "value": fmt_money(data.get("expense_period", 0)), "tone": "danger"},
            {"icon": "finance", "label": "Chênh lệch thu chi trong kỳ", "value": fmt_money(data.get("net_cash_flow", 0)), "tone": "primary"},
            {"icon": "warning", "label": "Học phí còn nợ (mọi khóa)", "value": fmt_money(data.get("total_outstanding", 0)), "tone": "warning"},
            {"icon": "income", "label": "Thu hôm nay", "value": fmt_money(data.get("revenue_today", 0)), "tone": "success"},
            {"icon": "expense", "label": "Chi hôm nay", "value": fmt_money(data.get("expense_today", 0)), "tone": "danger"},
            {"icon": "student", "label": "Học sinh còn nợ (mọi khóa)", "value": str(data.get("students_with_debt", 0)), "tone": "warning"},
            {"icon": "warning", "label": "Chưa cấu hình học phí", "value": str(data.get("unconfigured_tuition_count", 0)), "tone": "warning"},
        ], columns=4)

    def _update_income_table(self, incomes: list) -> None:
        self._income_ids = [income.id for income in incomes]
        data = [{
            "_id": inc.id,
            "payment_date": inc.payment_date.strftime("%d/%m/%Y"),
            "student_name": inc.student.full_name if inc.student else "—",
            "class_name": inc.class_.name if inc.class_ else "—",
            "income_type": choice_text(INCOME_TYPES, inc.income_type),
            "amount": amount_text(inc.amount),
            "payment_method": wallet_text(inc.payment_method),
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
                "category": choice_text(EXPENSE_CATEGORIES, exp.category) or "—",
                "description": description[:40] + ("..." if len(description) > 40 else ""),
                "amount": amount_text(exp.amount),
                "status": expense_status_text(exp),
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
            {"icon": "warning", "label": "Thu trong kỳ", "value": "—", "tone": "danger"},
            {"icon": "warning", "label": "Đã chi trong kỳ", "value": "—", "tone": "danger"},
            {"icon": "warning", "label": "Chênh lệch thu chi trong kỳ", "value": "—", "tone": "danger"},
            {"icon": "warning", "label": "Học phí còn nợ (mọi khóa)", "value": "—", "tone": "danger"},
            {"icon": "warning", "label": "Thu hôm nay", "value": "—", "tone": "danger"},
            {"icon": "warning", "label": "Chi hôm nay", "value": "—", "tone": "danger"},
            {"icon": "warning", "label": "Học sinh còn nợ (mọi khóa)", "value": "—", "tone": "danger"},
            {"icon": "warning", "label": "Chưa cấu hình học phí", "value": "—", "tone": "danger"},
        ], columns=4)
        self.cash_vs_bank_chart.set_data([])
        self.revenue_method_chart.set_data([])
        self.expense_method_chart.set_data([])
        self.income_table.set_data([], 0)
        self.expense_table.set_data([], 0)
