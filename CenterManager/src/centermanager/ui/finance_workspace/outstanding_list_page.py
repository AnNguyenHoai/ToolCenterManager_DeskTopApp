# -*- coding: utf-8 -*-
"""Outstanding Workspace - read-only, period-aware tuition balance management."""
import logging
from datetime import date
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.dto.outstanding_dto import (
    BALANCE_STATE_NO_TUITION_CONFIGURED,
    BALANCE_STATE_OWED,
    BALANCE_STATE_PAID,
    BALANCE_STATE_PREPAID,
    OutstandingDTO,
)
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.notification import NotificationService
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.tuition_detail_service import TuitionDetailService
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.design_system import SecondaryButton
from centermanager.ui.design_system.tokens import COLORS, SPACING
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.finance_workspace.action_state import has_capability
from centermanager.ui.finance_workspace.tuition_detail_dialog import open_tuition_detail
from centermanager.ui.finance_workspace.tuition_period_movement_dialog import TuitionPeriodMovementDialog
from centermanager.ui.page_loading import Read, at_once, load_rows, refresh_page
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.remote_errors import show_not_loaded, shown_by_main_window
from centermanager.ui.shared import DataTable, LoadingWidget, SearchToolbar, TableDensity
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions

logger = logging.getLogger(__name__)

_ENROLLMENT_STATUSES = {
    "ACTIVE": "Đang học", "COMPLETED": "Đã hoàn thành", "WITHDRAWN": "Đã nghỉ",
}


class OutstandingListPage(QWidget):
    SHOWN_AREAS = frozenset({
        DataArea.FINANCE, DataArea.STUDENTS, DataArea.CLASSES, DataArea.ENROLLMENTS,
        DataArea.SESSIONS,
    })

    STATUS_NO_TUITION_CONFIGURED = BALANCE_STATE_NO_TUITION_CONFIGURED
    student_selected = Signal(int)

    def __init__(
        self,
        outstanding_service: OutstandingService,
        collaboration_manager: CollaborationManager,
        notification_service: NotificationService,
        parent: Optional[QWidget] = None,
        *,
        tuition_detail_service: TuitionDetailService,
        tuition_period_movement_service,
    ) -> None:
        super().__init__(parent)
        self._service = outstanding_service
        self._detail_service = tuition_detail_service
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._tuition_period_movement_service = tuition_period_movement_service
        self._items: List[OutstandingDTO] = []
        self._target_date = get_clock().today()  # selects the period, not the balances
        self._as_of_date: Optional[date] = None  # the day the shown balances count up to
        self._period_start: Optional[date] = None
        self._period_end: Optional[date] = None
        self._period_configured = None
        self._current_page = 1
        self._page_size = 20
        self._total_rows = 0
        self._sort_by = "outstanding"
        self._sort_ascending = False
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        toolbar = QWidget()
        toolbar.setStyleSheet(
            f"background: {COLORS['surface_page']}; "
            f"padding: {SPACING['sm']}px {SPACING['md']}px; "
            f"border-bottom: 1px solid {COLORS['border_default']};"
        )
        toolbar_layout = QVBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.setSpacing(SPACING["xs"])

        top_row = QHBoxLayout()
        top_row.setSpacing(SPACING["sm"])
        self.search_bar = SearchToolbar(placeholder="Tìm theo tên học sinh, mã, lớp hoặc khóa học...")
        self.search_bar.search_changed.connect(self._search_changed)
        # Server mode asks once the user stops typing: each read is a round trip.
        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(300)
        self._search_debounce.timeout.connect(self._filters_changed)
        top_row.addWidget(self.search_bar)

        self.refresh_btn = SecondaryButton("Làm mới")
        self.refresh_btn.setFixedHeight(34)
        self.refresh_btn.clicked.connect(lambda: refresh_page(self))
        top_row.addWidget(self.refresh_btn)

        self.export_btn = SecondaryButton("Xuất CSV")
        self.export_btn.setFixedHeight(34)
        self.export_btn.clicked.connect(self._export_csv)
        restrict(self.export_btn, "OutstandingService.export_outstanding_csv")
        top_row.addWidget(self.export_btn)

        self.movement_btn = SecondaryButton("Biến động công nợ kỳ")
        self.movement_btn.setFixedHeight(34)
        self.movement_btn.clicked.connect(self._open_movement_report)
        restrict(self.movement_btn, "TuitionPeriodMovementService.build")
        top_row.addWidget(self.movement_btn)

        # In this row: the one below has no room left on a small screen.
        self.enrollment_combo = QComboBox()
        self.enrollment_combo.addItem("Tất cả", None)
        for status, label in _ENROLLMENT_STATUSES.items():
            self.enrollment_combo.addItem(label, status)
        self.enrollment_combo.currentIndexChanged.connect(self._filters_changed)
        top_row.addWidget(QLabel("Ghi danh:"))
        top_row.addWidget(self.enrollment_combo)
        top_row.addStretch()
        toolbar_layout.addLayout(top_row)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(SPACING["sm"])
        self.view_combo = QComboBox()
        self.view_combo.addItem("Tất cả khóa (số dư lũy kế)", OutstandingService.VIEW_COURSE_BALANCES)
        self.view_combo.addItem("Công nợ còn mở (tất cả kỳ)", OutstandingService.VIEW_OPEN_RECEIVABLES)
        self.view_combo.addItem("Enrollment giao kỳ (số dư lũy kế)", OutstandingService.VIEW_PERIOD_ACTIVITY)
        self.view_combo.currentIndexChanged.connect(self._view_changed)
        filter_row.addWidget(QLabel("Chế độ:"))
        filter_row.addWidget(self.view_combo)
        self.status_combo = QComboBox()
        self.status_combo.addItem("Tất cả trạng thái", None)
        self.status_combo.addItem("Còn nợ", BALANCE_STATE_OWED)
        self.status_combo.addItem("Đã thanh toán", BALANCE_STATE_PAID)
        self.status_combo.addItem("Trả trước / Dư", BALANCE_STATE_PREPAID)
        self.status_combo.addItem(
            "Chưa cấu hình học phí", BALANCE_STATE_NO_TUITION_CONFIGURED
        )
        self.status_combo.currentIndexChanged.connect(self._filters_changed)
        filter_row.addWidget(QLabel("Trạng thái:"))
        filter_row.addWidget(self.status_combo)

        self.class_combo = QComboBox()
        self.class_combo.addItem("Tất cả lớp", None)
        self.class_combo.currentIndexChanged.connect(self._filters_changed)
        filter_row.addWidget(QLabel("Lớp:"))
        filter_row.addWidget(self.class_combo)
        filter_row.addStretch()
        clear_btn = QPushButton("Xóa bộ lọc")
        clear_btn.clicked.connect(self._clear_filters)
        filter_row.addWidget(clear_btn)
        toolbar_layout.addLayout(filter_row)
        layout.addWidget(toolbar)

        kpi_row = QHBoxLayout()
        kpi_row.setContentsMargins(
            SPACING["md"], SPACING["sm"], SPACING["md"], SPACING["sm"]
        )
        kpi_row.setSpacing(SPACING["lg"])
        self.expected_kpi = QLabel("Đã phát sinh lũy kế: 0 VND")
        self.paid_kpi = QLabel("Đã thu lũy kế: 0 VND")
        self.outstanding_kpi = QLabel("Còn nợ: 0 VND")
        self.prepaid_kpi = QLabel("Trả trước: 0 VND")
        self.debt_students_kpi = QLabel("HS còn nợ: 0")
        self.unconfigured_kpi = QLabel("Chưa cấu hình HP: 0")
        for widget in (
            self.expected_kpi,
            self.paid_kpi,
            self.outstanding_kpi,
            self.prepaid_kpi,
            self.debt_students_kpi,
            self.unconfigured_kpi,
        ):
            kpi_row.addWidget(widget)
        kpi_row.addStretch()
        layout.addLayout(kpi_row)
        self.as_of_label = QLabel("")
        self.as_of_label.setContentsMargins(SPACING["md"], 0, SPACING["md"], SPACING["sm"])
        self.as_of_label.setStyleSheet(f"color: {COLORS['text_muted']};")
        layout.addWidget(self.as_of_label)

        columns = [
            {"key": "student_code", "label": "Mã HS", "sortable": True},
            {"key": "student_name", "label": "Học sinh", "sortable": True},
            {"key": "class_name", "label": "Lớp", "sortable": True},
            {"key": "expected_tuition", "label": "Đã phát sinh", "sortable": True},
            {"key": "paid", "label": "Đã đóng", "sortable": True},
            {"key": "outstanding", "label": "Số dư", "sortable": True},
            {"key": "status", "label": "Trạng thái", "sortable": True},
            {"key": "enrollment_status", "label": "Ghi danh", "sortable": True},
        ]
        self.data_table = DataTable(columns, page_size=self._page_size, density=TableDensity.COMPACT)
        # Preserve readable amounts and class names, scroll horizontally on
        # smaller windows instead of shrinking the finance columns.
        grid = self.data_table.table
        grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        grid.horizontalHeader().setStretchLastSection(False)
        grid.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        grid.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        for index, width in enumerate((110, 175, 195, 150, 135, 165, 145, 130)):
            grid.setColumnWidth(index, width)
        self.data_table.setToolTip("Nhấp đúp một dòng để xem chi tiết học phí Enrollment; chuột phải để xem thêm.")
        self.data_table.sort_requested.connect(self._on_sort)
        self.data_table.page_requested.connect(self._on_page_requested)
        offer_row_actions(self.data_table, self._row_actions)
        layout.addWidget(self.data_table)

        self.loading = LoadingWidget()
        self.loading.setVisible(False)
        layout.addWidget(self.loading)

    def _notify(self, message: str, level: str = "info") -> None:
        if self._notification_service is not None and hasattr(
            self._notification_service, "notify"
        ):
            self._notification_service.notify(message, level)
        else:
            logger.info("Outstanding notification: %s", message)

    def _view(self) -> str:
        return self.view_combo.currentData()

    def _view_changed(self, *_args) -> None:
        self._current_page = 1
        load_rows(self, self.refresh, self.data_table)

    def _take_scope(
        self,
        target_date: Optional[date] = None,
        period_start=None,
        period_end=None,
        period_configured=None,
        **_kwargs,
    ) -> None:
        previous_period = self._period_start
        if period_end is not None:
            self._period_end = period_end
        elif period_configured is False:
            self._period_end = None
        if target_date is not None:
            self._target_date = target_date
        if period_configured is not None:
            self._period_configured = period_configured
        if period_start is not None:
            self._period_start = period_start
        elif period_configured is False:
            self._period_start = None

        if previous_period != self._period_start:
            self._current_page = 1

    def _has_nothing_to_show(self) -> bool:
        return (
            self._period_configured is False
            and self._view() == OutstandingService.VIEW_PERIOD_ACTIVITY
        )

    def page_reads(self, **scope):
        self._take_scope(**scope)
        if not self._has_nothing_to_show():
            yield [
                Read(self._service, "list_outstanding_classes", **self._classes_request()),
                Read(self._service, "get_outstanding_page", **self._page_request()),
            ]

    def refresh(self, *_args, **scope) -> None:
        self._take_scope(**scope)
        self.loading.setVisible(True)
        try:
            if self._has_nothing_to_show():
                self._items = []
                self._total_rows = 0
                self._populate_table()
                self._update_kpis({})
                self._load_class_filter([])
                return
            self._load_class_filter(
                self._service.list_outstanding_classes(**self._classes_request())
            )
            self._load_page()
        except Exception as exc:
            logger.exception("Outstanding refresh failed")
            if shown_by_main_window(exc):
                self.show_not_loaded()
            else:
                QMessageBox.critical(self, "Lỗi", "Không thể tải dữ liệu công nợ.")
        finally:
            self.loading.setVisible(False)

    def _load_class_filter(self, classes) -> None:
        selected = self.class_combo.currentData()
        previous = self.class_combo.blockSignals(True)
        self.class_combo.clear()
        self.class_combo.addItem("Tất cả lớp", None)
        for class_id, class_name in classes:
            self.class_combo.addItem(class_name, class_id)
        selected_index = self.class_combo.findData(selected)
        self.class_combo.setCurrentIndex(selected_index if selected_index >= 0 else 0)
        self.class_combo.blockSignals(previous)

    def _filter_kwargs(self) -> dict:
        return {
            "class_id": self.class_combo.currentData(),
            "status_filter": self.status_combo.currentData(),
            "search_text": self.search_bar.text().strip() or None,
            "enrollment_status": self.enrollment_combo.currentData(),
        }

    def _classes_request(self) -> dict:
        return dict(
            period_start=self._period_start, on_date=self._target_date, view=self._view()
        )

    def _page_request(self) -> dict:
        return dict(
            self._filter_kwargs(),
            offset=(self._current_page - 1) * self._page_size,
            limit=self._page_size,
            period_start=self._period_start,
            on_date=self._target_date,
            sort_by=self._sort_by,
            ascending=self._sort_ascending,
            hide_settled_inactive=True,
            view=self._view(),
        )

    def _search_changed(self, *_args) -> None:
        if server_mode():
            self._search_debounce.start()
        else:
            self._filters_changed()

    def _filters_changed(self, *_args) -> None:
        self._search_debounce.stop()
        self._current_page = 1
        load_rows(self, self._load_page, self.data_table)

    def _load_page(self) -> bool:
        """Read the page; False if the main window reports why it could not be read."""
        try:
            self._read_page()
        except Exception as exc:
            if not shown_by_main_window(exc):
                raise
            self.show_not_loaded()
            return False
        return True

    def _read_page(self) -> None:
        if self._has_nothing_to_show():
            self._items = []
            self._total_rows = 0
            self._populate_table()
            self._update_kpis({})
            return

        items, total, stats = self._service.get_outstanding_page(**self._page_request())
        max_page = max(1, (total + self._page_size - 1) // self._page_size)
        if self._current_page > max_page:
            self._current_page = max_page
            items, total, stats = self._service.get_outstanding_page(**self._page_request())

        self._items = items
        self._total_rows = total
        self._populate_table()
        self._update_kpis(stats)

    def show_not_loaded(self) -> None:
        self._items = []
        self._total_rows = 0
        show_not_loaded(self.data_table)
        for label in (
            self.expected_kpi, self.paid_kpi, self.outstanding_kpi,
            self.prepaid_kpi, self.debt_students_kpi, self.unconfigured_kpi,
        ):
            label.setText(f"{label.text().partition(':')[0]}: —")
        self._show_as_of(None)

    def _populate_table(self) -> None:
        data = []
        for item in self._items:
            if item.tuition_configured:
                expected_tuition = f"{item.expected_tuition:,.0f}"
                if item.balance_state == BALANCE_STATE_PREPAID:
                    outstanding = f"Trả trước {item.prepaid_amount:,.0f}"
                    status = "Trả trước"
                elif item.balance_state == BALANCE_STATE_OWED:
                    outstanding = f"Nợ {item.debt_amount:,.0f}"
                    status = "Còn nợ"
                else:
                    outstanding = "0"
                    status = "Đã thanh toán"
            else:
                expected_tuition = "Chưa cấu hình"
                outstanding = "Chưa xác định"
                status = "Chưa cấu hình"

            data.append(
                {
                    "student_code": item.student_code,
                    "student_name": item.student_name,
                    "class_name": item.class_name,
                    "expected_tuition": expected_tuition,
                    "paid": f"{item.paid:,.0f}",
                    "outstanding": outstanding,
                    "status": status,
                    "enrollment_status": _ENROLLMENT_STATUSES.get(item.enrollment_status, ""),
                    "_id": item.enrollment_id or item.student_id,
                }
            )
        self.data_table.set_server_data(
            data,
            self._total_rows,
            page=self._current_page,
            page_size=self._page_size,
        )

    def _update_kpis(self, stats: dict) -> None:
        total_expected = int(stats.get("total_expected", 0))
        total_paid = int(stats.get("total_paid", 0))
        total_outstanding = int(stats.get("total_outstanding", 0))
        total_prepaid = int(stats.get("total_prepaid", 0))
        total_debt_students = int(stats.get("total_students_with_debt", 0))
        total_unconfigured = int(stats.get("total_unconfigured_tuition", 0))
        self.expected_kpi.setText(f"Đã phát sinh lũy kế: {total_expected:,.0f} VND")
        self.paid_kpi.setText(f"Đã thu lũy kế: {total_paid:,.0f} VND")
        self.outstanding_kpi.setText(f"Còn nợ: {total_outstanding:,.0f} VND")
        self.prepaid_kpi.setText(f"Trả trước: {total_prepaid:,.0f} VND")
        self.debt_students_kpi.setText(f"HS còn nợ: {total_debt_students}")
        self.unconfigured_kpi.setText(f"Chưa cấu hình HP: {total_unconfigured}")
        self._show_as_of(stats.get("as_of_date"))

    def _show_as_of(self, day: Optional[date]) -> None:
        self._as_of_date = day
        text = f"Tính đến {day:%d/%m/%Y}" if day else ""
        if day and self._view() != OutstandingService.VIEW_PERIOD_ACTIVITY:
            text += " · không phụ thuộc kỳ đang chọn"
        self.as_of_label.setText(text)

    def _on_page_requested(self, page: int, page_size: int) -> None:
        self._current_page = page
        self._page_size = page_size
        load_rows(self, self._load_page, self.data_table)

    def _on_sort(self, key: str, ascending: bool) -> None:
        allowed = {
            "student_code",
            "student_name",
            "class_name",
            "expected_tuition",
            "paid",
            "outstanding",
            "status",
            "enrollment_status",
        }
        if key not in allowed:
            return
        self._sort_by = key
        self._sort_ascending = ascending
        self._current_page = 1
        load_rows(self, self._load_page, self.data_table)

    def _row_actions(self, row: int) -> list[RowAction]:
        if not (0 <= row < len(self._items)):
            return []
        item = self._items[row]
        actions = [RowAction("Xem chi tiết học phí", lambda: self._show_detail(item), main=True)]
        records = RecordNavigator.of(self)
        if records is not None:
            actions += [
                *records.student_action(item.student_id),
                *records.class_action(item.class_id),
                RowAction("Các khoản đã thu của em này", lambda: records.view_payments(
                    item.student_id, item.student_name, self
                )),
            ]
        return actions

    @in_background()
    def _show_detail(self, item: OutstandingDTO) -> None:
        if item.enrollment_id is None:
            self._notify("Không xác định được Enrollment để mở chi tiết học phí.", "warning")
            return
        dialog = yield from open_tuition_detail(
            self._detail_service, item.enrollment_id, self, as_of_date=self._as_of_date,
            can_open_student=has_capability(Capability.STUDENT_VIEW),
        )
        if dialog is not None and dialog.student_requested:
            self.student_selected.emit(item.student_id)

    def _clear_filters(self) -> None:
        status_blocked = self.status_combo.blockSignals(True)
        enrollment_blocked = self.enrollment_combo.blockSignals(True)
        class_blocked = self.class_combo.blockSignals(True)
        self.search_bar.clear()
        self.status_combo.setCurrentIndex(0)
        self.enrollment_combo.setCurrentIndex(0)
        self.class_combo.setCurrentIndex(0)
        self.status_combo.blockSignals(status_blocked)
        self.enrollment_combo.blockSignals(enrollment_blocked)
        self.class_combo.blockSignals(class_blocked)
        self._search_debounce.stop()
        self._current_page = 1
        load_rows(self, self._load_page, self.data_table)

    @in_background()
    def _open_movement_report(self) -> None:
        """Explicit ledger movement window, separate from cumulative balances."""
        if (self._period_configured is False or self._period_start is None
                or self._period_end is None):
            QMessageBox.information(
                self, "Chưa có kỳ tài chính",
                "Cần chọn kỳ tài chính có ngày bắt đầu và kết thúc để xem biến động."
            )
            return
        try:
            (yield opening(
                lambda: TuitionPeriodMovementDialog(
                    self._tuition_period_movement_service,
                    self._period_start,
                    self._period_end,
                    class_id=self.class_combo.currentData(),
                    parent=self,
                ),
                lambda: at_once(Read(
                    self._tuition_period_movement_service, "build",
                    period_start=self._period_start, period_end=self._period_end,
                    class_id=self.class_combo.currentData(),
                )),
                title="Biến động công nợ học phí theo kỳ", size=(1150, 660),
            )).exec()
        except Exception as exc:
            logger.exception("Tuition period movement report failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi báo cáo biến động", str(exc))

    @in_background("Đang xuất…")
    def _export_csv(self) -> None:
        if self._period_configured is False and self._view() == OutstandingService.VIEW_PERIOD_ACTIVITY:
            self._notify("Finance period is not configured.", "warning")
            return
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất Outstanding CSV",
            "outstanding_export.csv",
            "CSV files (*.csv)",
        )
        if not filename:
            return
        if not filename.lower().endswith(".csv"):
            filename += ".csv"
        try:
            csv_text = yield lambda: self._service.export_outstanding_csv(
                **self._filter_kwargs(),
                period_start=self._period_start,
                on_date=self._target_date,
                sort_by=self._sort_by,
                ascending=self._sort_ascending,
                hide_settled_inactive=True,
                view=self._view(),
            )
            Path(filename).write_text(csv_text, encoding="utf-8-sig")
            self._notify("Xuất công nợ CSV thành công.")
        except Exception as exc:
            logger.exception("Outstanding CSV export failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi xuất CSV", str(exc))

    def set_write_enabled(self, enabled: bool) -> None:
        del enabled
        # Outstanding and Tuition Detail are read-only derived read models.
