# -*- coding: utf-8 -*-
from datetime import date
from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QStackedWidget,
    QFrame,
    QLabel,
)

from centermanager.core.clock import get_clock
from centermanager.core.capabilities import Capability
from centermanager.core.current_user import get_current_user
from centermanager.events.event_bus import EventBus
from centermanager.events.finance_events import FinanceDataChanged
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.page_loading import Read, at_once, load_page, together
from centermanager.ui.workspace_navigation import WorkspaceNavigation
from centermanager.ui.design_system.page import page_margins
from centermanager.ui.workspace_header import WorkspaceHeader
from centermanager.ui.design_system import Select
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.finance_workspace.action_state import has_capability
from centermanager.ui.finance_workspace.finance_dashboard_page import FinanceDashboardPage
from centermanager.ui.finance_workspace.finance_diagnostics_page import FinanceDiagnosticsPage
from centermanager.ui.finance_workspace.income_list_page import IncomeListPage
from centermanager.ui.finance_workspace.expense_list_page import ExpenseListPage
from centermanager.ui.finance_workspace.outstanding_list_page import OutstandingListPage
from centermanager.ui.finance_workspace.financial_settlement_page import FinancialSettlementPage
from centermanager.ui.finance_workspace.wallet_transfer_list_page import WalletTransferListPage
from centermanager.ui.finance_workspace.finance_period_config_dialog import FinancePeriodConfigDialog
from centermanager.ui.remote_errors import shown_by_main_window


class FinanceWorkspaceShell(QWidget):
    """Single Finance workspace with one shared canonical FinancePeriod context."""

    go_home = Signal()
    student_selected = Signal(int)

    def __init__(
        self,
        income_service,
        student_service,
        class_service,
        expense_service,
        dashboard_service,
        outstanding_service,
        finance_period_service,
        settlement_service,
        diagnostics_service,
        attachment_service,
        tuition_period_movement_service,
        platform_context=None,
        collaboration_manager=None,
        notification_service=None,
        event_bus: Optional[EventBus] = None,
        parent: Optional[QWidget] = None,
        *,
        tuition_detail_service,
        wallet_transfer_service,
    ) -> None:
        super().__init__(parent)
        self._income_service = income_service
        self._student_service = student_service
        self._class_service = class_service
        self._expense_service = expense_service
        self._wallet_transfer_service = wallet_transfer_service
        self._dashboard_service = dashboard_service
        self._outstanding_service = outstanding_service
        self._tuition_detail_service = tuition_detail_service
        self._settlement_service = settlement_service
        self._diagnostics_service = diagnostics_service
        self._tuition_period_movement_service = tuition_period_movement_service
        self._platform_context = platform_context
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service

        shared_bus = event_bus or EventBus()
        self._event_bus = shared_bus
        self._authorized = False
        self._write_enabled = False
        self._period_selector_ready = False
        # The server could not be asked for the periods; not the same as none.
        self._periods_not_loaded = False

        self._finance_period_service = finance_period_service
        self._settlement_service = settlement_service
        self._diagnostics_service = diagnostics_service
        # FEAT-003/004: optional accounting vouchers (D-009).
        self._attachment_service = attachment_service


        self._setup_ui()
        self._connect_signals()
        self._event_bus.register(FinanceDataChanged, self._on_finance_data_changed)

        self._authorized = self._has_finance_access()
        if self._authorized and server_mode():
            # The first visit reads the periods, so signing in does not wait for them.
            self._period_selector_ready = True
        elif self._authorized:
            self._populate_period_selector()
            self._period_selector_ready = True
            self.navigate_to("dashboard")
        else:
            self._period_selector_ready = True
            self.nav.setEnabled(False)
            self.header.set_context("Tài chính", "Bạn không có quyền xem tài chính")

    def _has_finance_access(self) -> bool:
        # Access is capability-based for EVERY role, including customized admin
        # accounts. Match FinanceDiagnosticsService's finance.view guard.
        return has_capability(Capability.FINANCE_VIEW)

    def _can_manage_periods(self) -> bool:
        try:
            user = get_current_user()
            return bool(
                user
                and (user.has_permission("finance.period.manage") or user.is_admin)
            )
        except Exception:
            return False

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = WorkspaceHeader("Tài chính", "Tổng quan")
        layout.addWidget(self.header)

        # Chosen at the head of the page, for every page that shows one period.
        self.period_label = QLabel("Kỳ")
        self.header.add_beside_title(set_role(self.period_label, "quiet"))
        self.period_combo = Select(parent=self)
        self.period_combo.setMinimumWidth(230)
        self.period_combo.setAccessibleName("Kỳ tài chính")
        self.period_combo.setToolTip("Kỳ tài chính, tính theo đúng ngày bắt đầu và kết thúc")
        self.header.add_beside_title(self.period_combo)
        # One entry, in the "Khác" menu of every page that shows a period.
        self.period_config_action = QAction("Cấu hình kỳ tài chính…", self)
        self.period_config_action.setToolTip("Đặt ngày bắt đầu và độ dài của kỳ tài chính")
        self.period_config_action.setVisible(self._can_manage_periods())
        self.period_config_action.setEnabled(False)
        self.period_config_action.triggered.connect(lambda _checked=False: self._open_period_config())

        body = QHBoxLayout()
        body.setContentsMargins(*page_margins())
        body.setSpacing(0)
        pages = [
            {"id": "dashboard", "label": "Tổng quan"},
            {"id": "income", "label": "Thu"},
            {"id": "expense", "label": "Chi"},
            {"id": "wallet_transfer", "label": "Chuyển ví"},
            {"id": "outstanding", "label": "Công nợ"},
            {"id": "settlement", "label": "Chốt sổ"},
            {"id": "diagnostics", "label": "Chẩn đoán"},
        ]
        if not has_capability(Capability.FINANCE_SETTLEMENT_VIEW):
            pages = [page for page in pages if page["id"] != "settlement"]
        self.nav = WorkspaceNavigation("Tài chính", pages, self)
        self.nav.page_selected.connect(self.navigate_to)

        self.content_stack = QStackedWidget()
        self.content_stack.setFrameShape(QFrame.Shape.NoFrame)
        self.dashboard_page = FinanceDashboardPage(self._dashboard_service)
        self.content_stack.addWidget(self.dashboard_page)
        self.income_page = IncomeListPage(
            self._income_service,
            self._student_service,
            self._class_service,
            self._collaboration_manager,
            self._notification_service,
            attachment_service=self._attachment_service,
        )
        self.content_stack.addWidget(self.income_page)
        self.expense_page = ExpenseListPage(
            self._expense_service,
            self._collaboration_manager,
            self._notification_service,
            attachment_service=self._attachment_service,
        )
        self.content_stack.addWidget(self.expense_page)
        self.wallet_transfer_page = WalletTransferListPage(
            self._wallet_transfer_service,
            self._collaboration_manager,
            self._notification_service,
        )
        self.content_stack.addWidget(self.wallet_transfer_page)
        self.outstanding_page = OutstandingListPage(
            self._outstanding_service,
            self._collaboration_manager,
            self._notification_service,
            tuition_detail_service=self._tuition_detail_service,
            tuition_period_movement_service=self._tuition_period_movement_service,
        )
        self.content_stack.addWidget(self.outstanding_page)
        self.settlement_page = FinancialSettlementPage(
            self._settlement_service,
            self._notification_service,
        )
        self.content_stack.addWidget(self.settlement_page)
        self.diagnostics_page = FinanceDiagnosticsPage(self._diagnostics_service)
        self.content_stack.addWidget(self.diagnostics_page)
        body.addWidget(self.content_stack, 1)
        layout.addLayout(body)
        for page in (
            self.dashboard_page, self.income_page, self.expense_page, self.wallet_transfer_page,
            self.outstanding_page, self.settlement_page,
        ):
            menu = page.head_bar.more.actions_menu
            menu.addSeparator()
            menu.addAction(self.period_config_action)
        self.header.follow(self.content_stack)

    def _connect_signals(self) -> None:
        self.dashboard_page.income_selected.connect(self._open_income_from_dashboard)
        self.dashboard_page.expense_selected.connect(self._open_expense_from_dashboard)
        self.dashboard_page.drilldown_requested.connect(self.navigate_to)
        self.outstanding_page.student_selected.connect(self.student_selected.emit)
        self.outstanding_page.period_need_changed.connect(self._show_period_choice)
        self.content_stack.currentChanged.connect(lambda _index: self._show_period_choice())
        self.period_combo.currentIndexChanged.connect(self._on_period_selection_changed)
        self.settlement_page.settlement_changed.connect(self._refresh_all_period_pages)

    def _show_period_choice(self) -> None:
        """Only where the period decides what is shown: debts are the same in every one."""
        page = self.content_stack.currentWidget()
        needed = page is not self.diagnostics_page and (
            page is not self.outstanding_page or page.needs_period()
        )
        for widget in (self.period_label, self.period_combo):
            widget.setVisible(needed)

    @staticmethod
    def _period_display_label(period, business_date: date) -> str:
        bounds = f"{period.period_start:%d/%m/%Y} – {period.period_end:%d/%m/%Y}"
        if period.contains(business_date):
            return f"Kỳ này · {bounds}"
        return bounds

    @staticmethod
    def _index_to_select(periods, preserve_start: Optional[date], business_date: date) -> int:
        """The period chosen before, else the present one, else the first; -1 without any."""
        current_index = -1
        for index, period in enumerate(periods):
            if period.period_start == preserve_start:
                return index
            if period.contains(business_date):
                current_index = index
        return 0 if current_index < 0 and periods else current_index

    def _populate_period_selector(self, preserve_start: Optional[date] = None) -> None:
        self._periods_not_loaded = False
        previous = self.period_combo.blockSignals(True)
        try:
            if preserve_start is None:
                selected = self.period_combo.currentData()
                preserve_start = getattr(selected, "period_start", None)

            business_date = get_clock().today()
            if server_mode():
                # Read first: if the connection is lost, the selection stays.
                periods = self._finance_period_service.list_resolved_periods(business_date)
            self.period_combo.clear()
            if self._finance_period_service is None:
                self.period_label.setText("Chưa đọc được kỳ tài chính")
                return

            if not server_mode():
                periods = self._finance_period_service.list_resolved_periods(business_date)
            for period in periods:
                self.period_combo.addItem(
                    self._period_display_label(period, business_date),
                    period,
                )
            selected_index = self._index_to_select(periods, preserve_start, business_date)
            if selected_index >= 0:
                self.period_combo.setCurrentIndex(selected_index)
            else:
                self.period_label.setText("Chưa cấu hình kỳ")
        except Exception as exc:
            if shown_by_main_window(exc):
                if self.period_combo.count() == 0:
                    self._periods_not_loaded = True
                    self.period_label.setText("Chưa tải được danh sách kỳ")
                return
            self.period_combo.clear()
            self.period_label.setText(f"Chưa đọc được danh sách kỳ: {exc}")
        finally:
            self.period_combo.blockSignals(previous)

    def _selected_period(self):
        return self.period_combo.currentData()

    @staticmethod
    def _target_date_for_period(period, business_date: date) -> date:
        if period is None:
            return business_date
        if period.contains(business_date):
            return business_date
        return period.period_start

    def _resolve_shared_period(self):
        """Return target date, exact canonical bounds, configured and closed state."""
        business_date = get_clock().today()
        period = self._selected_period()
        if period is None:
            self.period_label.setText("Chưa cấu hình kỳ")
            return business_date, None, None, False, True

        target_date = self._target_date_for_period(period, business_date)
        self.period_label.setText("Kỳ")
        closed = False
        if self._finance_period_service is not None:
            try:
                closed = self._finance_period_service.is_period_closed(target_date)
            except Exception as exc:
                # Not known while the server is away: "closed" would be a wrong reason.
                closed = None if shown_by_main_window(exc) else True
        return target_date, period.period_start, period.period_end, True, closed

    def _period_context(self) -> dict:
        target_date, period_start, period_end, configured, closed = self._resolve_shared_period()
        return {
            "target_date": target_date,
            "period_start": period_start,
            "period_end": period_end,
            "period_configured": configured,
            "period_closed": closed,
        }

    def _refresh_pages(self, pages) -> None:
        if self._periods_not_loaded:
            for page in pages:
                if page is self.diagnostics_page:  # independent of the period
                    page.refresh()
                else:
                    page.show_not_loaded()
            return
        context = self._period_context()
        for page in pages:
            page.refresh(**context)

    def _refresh_all_period_pages(self) -> None:
        if not self._has_finance_access():
            return
        if server_mode():
            # Each read is a round trip, and a page is read again when it is opened.
            if self.isVisible():
                self._refresh_page(self.content_stack.currentWidget())
            return
        self._refresh_pages([
            self.dashboard_page,
            self.income_page,
            self.expense_page,
            self.wallet_transfer_page,
            self.outstanding_page,
            self.settlement_page,
        ])

    def _refresh_page(self, page) -> None:
        self._open_page(page, always=True)

    def _open_page(self, page, *, periods: bool = False, always: bool = False) -> None:
        """Load ``page`` for the selected period, and with ``periods`` their list before."""
        def fill() -> None:
            if periods:
                self._populate_period_selector()  # keeps the chosen one
            self._refresh_pages([page])

        load_page(
            page, fill, subject=self._shown_period, always=always,
            reads=lambda: self._page_reads(page, periods),
        )

    def _shown_period(self) -> Optional[tuple]:
        period = self._selected_period()
        return None if period is None else (period.period_start, period.period_end)

    def _page_reads(self, page, periods: bool):
        """What ``_open_page`` reads; only the first visit has to wait for the periods."""
        business_date = get_clock().today()
        service = self._finance_period_service
        period = self._selected_period()
        reads = []
        if periods:
            reads.append(Read(service, "list_resolved_periods", business_date))
            if period is None:
                found, = yield reads
                if found is None:
                    return
                index = self._index_to_select(found, None, business_date)
                period = found[index] if index >= 0 else None
                reads = []
        target_date = self._target_date_for_period(period, business_date)
        if period is not None:
            reads.append(Read(service, "is_period_closed", target_date))
        yield from together(reads, page.page_reads(
            target_date=target_date,
            period_start=None if period is None else period.period_start,
            period_end=None if period is None else period.period_end,
            period_configured=period is not None,
        ))

    @in_background()
    def _open_period_config(self) -> None:
        if self._finance_period_service is None or not self._can_manage_periods():
            return
        if (
            self._collaboration_manager is not None
            and not self._collaboration_manager.ensure_write()
        ):
            if (
                self._notification_service is not None
                and hasattr(self._notification_service, "notify")
            ):
                self._notification_service.notify(
                    "Bấm “Bắt đầu sửa” trước khi cấu hình kỳ tài chính.",
                    "warning",
                )
            return

        selected = self._selected_period()
        preserve_start = getattr(selected, "period_start", None)
        dialog = yield opening(
            lambda: FinancePeriodConfigDialog(
                self._finance_period_service,
                self._collaboration_manager,
                self._notification_service,
                parent=self,
            ),
            lambda: at_once(Read(self._finance_period_service, "list_period_configurations")),
            title="Cấu hình kỳ tài chính", size=(720, 420),
        )
        dialog.exec()
        if server_mode() and not dialog.may_have_changed:
            return  # nothing to read again, or nothing could be read at all
        self._populate_period_selector(preserve_start=preserve_start)
        self._refresh_all_period_pages()

    def _on_period_selection_changed(self, _index: int) -> None:
        if not self._period_selector_ready or not self._has_finance_access():
            return
        self._refresh_all_period_pages()

    def _on_finance_data_changed(self, _event: FinanceDataChanged) -> None:
        self._refresh_all_period_pages()

    def _open_income_from_dashboard(self, income_id: int) -> None:
        self.income_page._show_detail_dialog(income_id)

    def _open_expense_from_dashboard(self, expense_id: int) -> None:
        self.expense_page._show_detail_dialog(expense_id)

    def navigate_to(self, page_id: str) -> None:
        self._authorized = self._has_finance_access()
        if not self._authorized:
            return
        if page_id == "settlement" and not has_capability(Capability.FINANCE_SETTLEMENT_VIEW):
            if self._notification_service is not None and hasattr(self._notification_service, "notify"):
                self._notification_service.notify(
                    "Bạn không có quyền xem trang Chốt sổ.",
                    "warning",
                )
            return

        pages = {
            "dashboard": (self.dashboard_page, "Tổng quan"),
            "income": (self.income_page, "Thu"),
            "expense": (self.expense_page, "Chi"),
            "wallet_transfer": (self.wallet_transfer_page, "Chuyển ví"),
            "outstanding": (self.outstanding_page, "Công nợ học phí"),
            "settlement": (self.settlement_page, "Chốt sổ"),
            "diagnostics": (self.diagnostics_page, "Chẩn đoán"),
        }
        target = pages.get(page_id)
        if target is None:
            return
        page, title = target
        self.content_stack.setCurrentWidget(page)
        self.nav.set_active_page(page_id)
        self.header.set_context("Tài chính", title)
        self._open_page(page, periods=server_mode() and self.period_combo.count() == 0)

    def refresh(self) -> None:
        if not self._has_finance_access():
            return
        self._open_page(self.content_stack.currentWidget(), periods=True, always=True)

    @staticmethod
    def current_record() -> None:
        """Finance shows its records in dialogs, so there is never one in front."""

    def visible_page(self):
        """The page in front, for the automatic refresh."""
        return self.content_stack.currentWidget()

    def reload_current_page(self) -> None:
        """Read the visible page again; the main window calls this in server mode."""
        self.refresh()

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self.income_page.set_write_enabled(enabled)
        self.expense_page.set_write_enabled(enabled)
        self.wallet_transfer_page.set_write_enabled(enabled)
        self.outstanding_page.set_write_enabled(enabled)
        self.settlement_page.set_write_enabled(enabled)
        self.period_config_action.setEnabled(
            self._write_enabled and self._can_manage_periods()
        )
        restrict(
            self.period_config_action,
            "FinancePeriodService.list_period_configurations",
            "FinancePeriodService.configure",
        )
