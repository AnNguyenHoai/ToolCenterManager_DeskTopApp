# -*- coding: utf-8 -*-
"""Outstanding Workspace - read-only, period-aware tuition balance management."""
import logging
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QFileDialog, QLabel, QMessageBox, QVBoxLayout, QWidget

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
from centermanager.ui.design_system import PrimaryButton, SecondaryButton
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.flow import FlowRow
from centermanager.ui.design_system.page import HeadBar, NoticeStrip, Segments
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.edit_access import can, restrict, server_mode
from centermanager.ui.finance_workspace.action_state import has_capability
from centermanager.ui.finance_workspace.list_parts import FinanceSearch, choice_box, clear_button
from centermanager.ui.finance_workspace.tuition_detail_dialog import open_tuition_detail
from centermanager.ui.finance_workspace.tuition_period_movement_dialog import TuitionPeriodMovementDialog
from centermanager.ui.page_loading import Read, at_once, load_rows, refresh_page, show_change
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.remote_errors import show_not_loaded, shown_by_main_window
from centermanager.ui.shared import DataTable
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.words import amount_text, dates_text, money_text, state_text

logger = logging.getLogger(__name__)

_ENROLLMENT_STATUSES = ("ACTIVE", "COMPLETED", "WITHDRAWN")
_BALANCES = (
    ("Còn nợ", BALANCE_STATE_OWED), ("Trả trước", BALANCE_STATE_PREPAID), ("Tất cả", None),
    ("Đã đóng đủ", BALANCE_STATE_PAID),
    ("Chưa cấu hình học phí", BALANCE_STATE_NO_TUITION_CONFIGURED),
)
_UNCONFIGURED_ENTRY = "Các ghi danh chưa cấu hình học phí"
# Everybody for the sums, then who owes after the end of a contract, to count the students.
_CENTER_TOTALS = (
    dict(view=OutstandingService.VIEW_COURSE_BALANCES, limit=1),
    *(
        dict(view=OutstandingService.VIEW_OPEN_RECEIVABLES, enrollment_status=status, limit=None)
        for status in _ENROLLMENT_STATUSES[1:]
    ),
)


class OutstandingListPage(QWidget):
    SHOWN_AREAS = frozenset({
        DataArea.FINANCE, DataArea.STUDENTS, DataArea.CLASSES, DataArea.ENROLLMENTS,
        DataArea.SESSIONS,
    })

    STATUS_NO_TUITION_CONFIGURED = BALANCE_STATE_NO_TUITION_CONFIGURED
    student_selected = Signal(int)
    period_need_changed = Signal()  # see needs_period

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
        self._write_enabled = False
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["md"])

        self.head_bar = HeadBar()
        self.as_of_label = self.head_bar.note_label
        self.export_btn = self.head_bar.add(SecondaryButton("Xuất CSV"))
        self.export_btn.clicked.connect(self._export_csv)
        restrict(self.export_btn, "OutstandingService.export_outstanding_csv")
        self.collect_btn = self.head_bar.add(PrimaryButton("Ghi thu học phí"))
        self.collect_btn.clicked.connect(lambda: self._collect(""))
        more = self.head_bar.more
        self.refresh_action = more.add("Tải lại", lambda: refresh_page(self))
        more.actions_menu.addSeparator()
        self.period_view_action = more.add("Chỉ các ghi danh có học trong kỳ")
        self.period_view_action.setCheckable(True)
        self.period_view_action.toggled.connect(self._view_changed)
        self.paid_action = more.add(
            "Các ghi danh đã đóng đủ", lambda: self._show_state(BALANCE_STATE_PAID)
        )
        self.unconfigured_action = more.add(
            _UNCONFIGURED_ENTRY, lambda: self._show_state(BALANCE_STATE_NO_TUITION_CONFIGURED)
        )
        more.actions_menu.addSeparator()
        self.movement_action = more.add("Biến động công nợ trong kỳ…", self._open_movement_report)
        restrict(self.movement_action, "TuitionPeriodMovementService.build")

        totals = FlowRow(self)
        self.debt_kpi = self._total(totals, "Tổng còn nợ", main=True)
        self.debt_students_kpi = self._total(totals, "Số em còn nợ")
        self.ended_debt_kpi = self._total(totals, "Trong đó đã kết thúc khóa")
        self.prepaid_kpi = self._total(totals, "Phụ huynh trả trước")
        layout.addWidget(totals)

        filters = FlowRow(self)
        self.balance_choice = filters.add(Segments("Tình trạng học phí", self))
        for text, state in _BALANCES:
            self.balance_choice.add(
                text, state,
                hidden=state in (BALANCE_STATE_PAID, BALANCE_STATE_NO_TUITION_CONFIGURED),
            )
        self.balance_choice.changed.connect(self._filters_changed)
        self.search_bar = filters.add(
            FinanceSearch("Tìm theo tên học sinh, mã, lớp hoặc khóa học", self)
        )
        self.search_bar.search_changed.connect(self._search_changed)
        # Server mode asks once the user stops typing: each read is a round trip.
        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(300)
        self._search_debounce.timeout.connect(self._filters_changed)
        self.class_combo = filters.add(
            choice_box("Lớp", [("Mọi lớp", None)], self._filters_changed, self)
        )
        self.enrollment_combo = filters.add(choice_box("Ghi danh", [
            ("Đang học và đã kết thúc", None),
            *((state_text(status), status) for status in _ENROLLMENT_STATUSES),
        ], self._filters_changed, self))
        self.clear_btn = filters.add(clear_button(self._clear_filters, self))
        layout.addWidget(filters)

        self.period_strip = NoticeStrip(tone="info", parent=self)
        self.period_strip.action_clicked.connect(lambda: self.period_view_action.setChecked(False))
        self.period_strip.hide()
        layout.addWidget(self.period_strip)

        self.data_table = DataTable([
            {"key": "student_name", "label": "Học sinh", "sortable": True, "strong": True},
            {"key": "student_code", "label": "Mã", "sortable": True},
            {"key": "class_name", "label": "Lớp", "sortable": True},
            {"key": "enrollment_status", "label": "Ghi danh", "sortable": True},
            {"key": "expected_tuition", "label": "Học phí đến nay", "sortable": True, "align": "right"},
            {"key": "paid", "label": "Đã đóng", "sortable": True, "align": "right"},
            {"key": "outstanding", "label": "Còn lại", "sortable": True, "align": "right"},
        ], page_size=self._page_size, empty_title="Không có ghi danh nào")
        self.data_table.setToolTip("Nhấp đúp một dòng để xem chi tiết học phí; chuột phải để xem thêm.")
        self.data_table.sort_requested.connect(self._on_sort)
        self.data_table.page_requested.connect(self._on_page_requested)
        offer_row_actions(self.data_table, self._row_actions)
        layout.addWidget(self.data_table, 1)
        self._apply_action_state()

    @staticmethod
    def _total(row: FlowRow, name: str, *, main: bool = False) -> QLabel:
        box = QWidget(row)
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, SPACING["xl"], 0)
        column.setSpacing(0)
        column.addWidget(set_role(QLabel(name, box), "quiet"))
        value = set_role(QLabel("—", box), "bigDebt" if main else "bigValue")
        column.addWidget(value)
        row.add(box)
        return value

    def _notify(self, message: str, level: str = "info") -> None:
        if self._notification_service is not None and hasattr(
            self._notification_service, "notify"
        ):
            self._notification_service.notify(message, level)
        else:
            logger.info("Outstanding notification: %s", message)

    def _view(self) -> str:
        return (
            OutstandingService.VIEW_PERIOD_ACTIVITY if self.period_view_action.isChecked()
            else OutstandingService.VIEW_COURSE_BALANCES
        )

    def needs_period(self) -> bool:
        """Whether the chosen finance period decides what is shown."""
        return self._view() == OutstandingService.VIEW_PERIOD_ACTIVITY

    def _view_changed(self, *_args) -> None:
        self._current_page = 1
        self.period_need_changed.emit()
        load_rows(self, self.refresh, self.data_table)

    def _show_state(self, state: str) -> None:
        self.balance_choice.choose(state)
        self._filters_changed()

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
        return self._period_configured is False and self.needs_period()

    def page_reads(self, **scope):
        self._take_scope(**scope)
        reads = [Read(self._service, "get_outstanding_page", **kwargs) for kwargs in _CENTER_TOTALS]
        if not self._has_nothing_to_show():
            reads += [
                Read(self._service, "list_outstanding_classes", **self._classes_request()),
                Read(self._service, "get_outstanding_page", **self._page_request()),
            ]
        yield reads

    def _row_reads(self):
        """Another filter, order or page changes the rows and their sum, nothing above."""
        if not self._has_nothing_to_show():
            yield [Read(self._service, "get_outstanding_page", **self._page_request())]

    def refresh(self, *_args, **scope) -> None:
        self._take_scope(**scope)
        try:
            self._show_center_totals(*(
                self._service.get_outstanding_page(**kwargs) for kwargs in _CENTER_TOTALS
            ))
            self._load_class_filter(
                [] if self._has_nothing_to_show()
                else self._service.list_outstanding_classes(**self._classes_request())
            )
            self._load_page()
        except Exception as exc:
            logger.exception("Outstanding refresh failed")
            self.show_not_loaded()
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi", "Chưa tải được công nợ.")

    def _show_center_totals(self, everybody, *ended) -> None:
        """Of the whole center, whatever is filtered below; debt and prepaid never netted."""
        _rows, _total, stats = everybody
        students = {row.student_id for rows, _total, _stats in ended for row in rows}
        ended_debt = sum((part["total_outstanding"] for _r, _t, part in ended), Decimal("0"))
        self.debt_kpi.setText(money_text(stats.get("total_outstanding", 0)))
        self.debt_students_kpi.setText(f"{stats.get('total_students_with_debt', 0)} em")
        self.ended_debt_kpi.setText(
            f"{len(students)} em · {money_text(ended_debt)}" if students else "Không có"
        )
        self.prepaid_kpi.setText(money_text(stats.get("total_prepaid", 0)))
        unconfigured = stats.get("total_unconfigured_tuition", 0)
        self.unconfigured_action.setText(
            f"{_UNCONFIGURED_ENTRY} ({unconfigured})" if unconfigured else _UNCONFIGURED_ENTRY
        )
        day = stats.get("as_of_date")
        self.head_bar.set_note(f"Tính đến hôm nay, {day:%d/%m/%Y}" if day else "")

    def _load_class_filter(self, classes) -> None:
        selected = self.class_combo.currentData()
        previous = self.class_combo.blockSignals(True)
        self.class_combo.clear()
        self.class_combo.addItem("Mọi lớp", None)
        for class_id, class_name in classes:
            self.class_combo.addItem(class_name, class_id)
        selected_index = self.class_combo.findData(selected)
        self.class_combo.setCurrentIndex(selected_index if selected_index >= 0 else 0)
        self.class_combo.blockSignals(previous)

    def _filter_kwargs(self) -> dict:
        return {
            "class_id": self.class_combo.currentData(),
            "status_filter": self.balance_choice.current(),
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
        load_rows(self, self._load_page, self.data_table, self._row_reads)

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
            self._populate_table({})
            return

        items, total, stats = self._service.get_outstanding_page(**self._page_request())
        max_page = max(1, (total + self._page_size - 1) // self._page_size)
        if self._current_page > max_page:
            self._current_page = max_page
            items, total, stats = self._service.get_outstanding_page(**self._page_request())

        self._items = items
        self._total_rows = total
        self._populate_table(stats)

    def show_not_loaded(self) -> None:
        self._items = []
        self._total_rows = 0
        self._as_of_date = None
        self.data_table.set_totals(None)
        show_not_loaded(self.data_table)
        for label in (
            self.debt_kpi, self.debt_students_kpi, self.ended_debt_kpi, self.prepaid_kpi,
        ):
            label.setText("—")
        self.head_bar.set_note("")
        self.period_strip.hide()

    @staticmethod
    def _balance_text(item: OutstandingDTO) -> str:
        if not item.tuition_configured:
            return "Chưa xác định"
        if item.balance_state == BALANCE_STATE_OWED:
            return f"Nợ {amount_text(item.debt_amount)}"
        if item.balance_state == BALANCE_STATE_PREPAID:
            return f"Trả trước {amount_text(item.prepaid_amount)}"
        return "Đã đủ"

    def _populate_table(self, stats: dict) -> None:
        self._as_of_date = stats.get("as_of_date")
        self.data_table.set_server_data(
            [{
                "student_name": item.student_name,
                "student_code": item.student_code,
                "class_name": item.class_name,
                "enrollment_status": state_text(item.enrollment_status),
                "expected_tuition": amount_text(item.expected_tuition)
                if item.tuition_configured else "Chưa cấu hình",
                "paid": amount_text(item.paid),
                "outstanding": self._balance_text(item),
                "_tones": {"outstanding": "state_danger"}
                if item.tuition_configured and item.balance_state == BALANCE_STATE_OWED else {},
                "_id": item.enrollment_id or item.student_id,
            } for item in self._items],
            self._total_rows,
            page=self._current_page,
            page_size=self._page_size,
        )
        self._show_sums(stats)
        self._show_period_strip()

    def _show_sums(self, stats: dict) -> None:
        """Of every row found, also those on other pages."""
        if not stats:
            self.data_table.set_totals(None)
            return
        debt, prepaid = stats["total_outstanding"], stats["total_prepaid"]
        parts = []
        if debt or not prepaid:
            parts.append(f"Nợ {amount_text(debt)}")
        if prepaid:
            parts.append(f"Trả trước {amount_text(prepaid)}")
        self.data_table.set_totals({
            "student_name": f"Tổng {self._total_rows} ghi danh",
            "expected_tuition": amount_text(stats["total_expected"]),
            "paid": amount_text(stats["total_paid"]),
            "outstanding": " · ".join(parts),
        }, {"outstanding": "state_danger"} if debt else None)

    def _show_period_strip(self) -> None:
        if not self.needs_period():
            self.period_strip.hide()
        elif self._period_start is None:
            self.period_strip.say("Chưa có kỳ tài chính để lọc.", "Xem mọi ghi danh")
        else:
            until = f", số dư tính đến {self._as_of_date:%d/%m/%Y}" if self._as_of_date else ""
            self.period_strip.say(
                "Chỉ các ghi danh có học trong kỳ "
                f"{dates_text(self._period_start, self._period_end)}{until}.",
                "Xem mọi ghi danh",
            )

    def _on_page_requested(self, page: int, page_size: int) -> None:
        self._current_page = page
        self._page_size = page_size
        load_rows(self, self._load_page, self.data_table, self._row_reads)

    def _on_sort(self, key: str, ascending: bool) -> None:
        allowed = {
            "student_code",
            "student_name",
            "class_name",
            "expected_tuition",
            "paid",
            "outstanding",
            "enrollment_status",
        }
        if key not in allowed:
            return
        self._sort_by = key
        self._sort_ascending = ascending
        self._current_page = 1
        load_rows(self, self._load_page, self.data_table, self._row_reads)

    def _row_actions(self, row: int) -> list[RowAction]:
        if not (0 <= row < len(self._items)):
            return []
        item = self._items[row]
        actions = [RowAction("Xem chi tiết học phí", lambda: self._show_detail(item), main=True)]
        records = RecordNavigator.of(self)
        if records is not None:
            actions += [
                *self._collect_action(item),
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
            self._notify("Không xác định được ghi danh để mở chi tiết học phí.", "warning")
            return
        dialog = yield from open_tuition_detail(
            self._detail_service, item.enrollment_id, self, as_of_date=self._as_of_date,
            can_open_student=has_capability(Capability.STUDENT_VIEW),
        )
        if dialog is not None and dialog.student_requested:
            self.student_selected.emit(item.student_id)

    def _may_collect(self) -> bool:
        return has_capability(Capability.FINANCE_INCOME_CREATE)

    def _collect_action(self, item: OutstandingDTO) -> list[RowAction]:
        if not (self._may_collect() and self._write_enabled and can("IncomeService.create_income")):
            return []
        return [RowAction("Ghi thu học phí", lambda: self._collect(item.student_code))]

    @in_background()
    def _collect(self, student_code: str) -> None:
        """The form for a payment; with ``student_code`` it looks for this student."""
        records = RecordNavigator.of(self)
        if records is None or not self._may_collect():
            return
        if self._collaboration_manager is not None and not self._collaboration_manager.ensure_write():
            self._notify("Bấm “Bắt đầu sửa” trước khi ghi thu.", "warning")
            return
        if (yield from records.record_income(student_code, self)):
            self._notify("Đã ghi khoản thu.", "success")
            show_change(self, self.refresh)

    def _apply_action_state(self) -> None:
        self.collect_btn.setVisible(self._may_collect())
        self.collect_btn.setEnabled(self._write_enabled)
        restrict(self.collect_btn, "IncomeService.create_income")

    def _clear_filters(self) -> None:
        for box in (self.search_bar, self.enrollment_combo, self.class_combo):
            previous = box.blockSignals(True)
            box.clear() if box is self.search_bar else box.setCurrentIndex(0)
            box.blockSignals(previous)
        self.balance_choice.choose(BALANCE_STATE_OWED)
        self._filters_changed()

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
        if self._has_nothing_to_show():
            self._notify("Chưa cấu hình kỳ tài chính.", "warning")
            return
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất công nợ",
            "cong_no.csv",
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
        """Balances are only read here; the one thing to write is a payment."""
        self._write_enabled = bool(enabled)
        self._apply_action_state()
