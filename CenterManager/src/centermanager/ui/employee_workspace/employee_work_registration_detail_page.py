from __future__ import annotations

from datetime import timedelta

from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from centermanager.core.based_on import based_on
from centermanager.core.data_areas import DataArea
from centermanager.models.employee_work_registration import EmployeeWorkRegistration
from centermanager.models.employee_work_registration_period import EmployeeWorkRegistrationPeriod
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.words import WORK_TYPES, choice_text, work_state_text
from centermanager.ui.background_action import in_background
from centermanager.ui.employee_workspace.table_layout import (
    CENTER,
    LEFT,
    RIGHT,
    EmployeeTableColumn,
    configure_employee_table,
    set_employee_row,
)
from centermanager.ui.employee_workspace.saving_dialog import save_from_dialog
from centermanager.ui.page_loading import Read, show_change
from centermanager.ui.remote_errors import shown_by_main_window


DETAIL_COLUMNS = [
    EmployeeTableColumn("fixed", 118, CENTER),
    EmployeeTableColumn("fixed", 82, CENTER),
    EmployeeTableColumn("fixed", 82, CENTER),
    EmployeeTableColumn("fixed", 78, RIGHT),
    EmployeeTableColumn("fixed", 118, CENTER),
    EmployeeTableColumn("stretch", None, LEFT),
]


class EmployeeWorkRegistrationDetailPage(QWidget):
    """Manager detail view for one employee's weekly work registration."""

    SHOWN_AREAS = frozenset({DataArea.EMPLOYEES})

    def __init__(self, registration_service, registration, parent=None):
        super().__init__(parent)
        self._rs = registration_service
        self.registration = registration
        self._write_enabled = False
        self._period_status = EmployeeWorkRegistrationPeriod.STATUS_OPEN
        self._admin_override = False
        self._setup()
        self.refresh()

    def _setup(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        self.title = QLabel("Đăng ký ca làm")
        set_role(self.title, "sectionTitle")
        root.addWidget(self.title)

        self.summary = QLabel("—")
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)

        self.status = QLabel("Tình trạng: —")
        set_role(self.status, "strong")
        root.addWidget(self.status)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Ngày", "Từ", "Đến", "Số giờ", "Loại việc", "Ghi chú"]
        )
        configure_employee_table(
            self.table,
            DETAIL_COLUMNS,
            row_height=36,
            minimum_height=300,
        )
        root.addWidget(self.table, 1)

        actions = QHBoxLayout()
        self.back_btn = QPushButton("Quay lại")
        self.accept_btn = QPushButton("Duyệt")
        self.reopen_btn = QPushButton("Mở lại")
        self.edit_btn = QPushButton("Sửa")
        self.delete_btn = QPushButton("Xóa")
        actions.addWidget(self.back_btn)
        actions.addStretch()
        actions.addWidget(self.accept_btn)
        actions.addWidget(self.reopen_btn)
        actions.addWidget(self.edit_btn)
        actions.addWidget(self.delete_btn)
        root.addLayout(actions)

        self.back_btn.clicked.connect(self._back)
        self.accept_btn.clicked.connect(self._accept)
        self.reopen_btn.clicked.connect(self._reopen)
        self.edit_btn.clicked.connect(self._edit_selected)
        self.delete_btn.clicked.connect(self._delete_selected)
        self.table.itemSelectionChanged.connect(self._update_actions)

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self._update_actions()

    def refresh(self) -> None:
        can_override = getattr(self._rs, "can_admin_override", None)
        self._admin_override = bool(can_override()) if can_override is not None else False
        registration = self.registration
        employee = getattr(registration, "employee", None)
        name = getattr(employee, "full_name", None) or "—"
        code = getattr(employee, "employee_code", None) or "—"
        period = getattr(registration, "period", None)
        if period and getattr(period, "week_start", None):
            week_start = period.week_start
            week_end = getattr(period, "week_end", week_start + timedelta(days=6))
            period_text = f"{week_start:%d/%m/%Y} - {week_end:%d/%m/%Y}"
            self._period_status = getattr(
                period,
                "status",
                EmployeeWorkRegistrationPeriod.STATUS_OPEN,
            )
        else:
            period_text = "—"

        self.title.setText(f"{name} · Đăng ký ca làm")
        self.summary.setText(
            f"Nhân viên: {name} ({code})\n"
            f"Tuần: {period_text}\n"
            f"Số ca rảnh: {len(registration.blocks)}"
        )
        effective = (
            "Quản trị viên được sửa"
            if self._admin_override
            and self._period_status == EmployeeWorkRegistrationPeriod.STATUS_CLOSED
            else work_state_text(self._period_status)
        )
        self.status.setText(
            f"Tình trạng: {work_state_text(registration.status)} · Kỳ đăng ký: {work_state_text(self._period_status)} · Quyền sửa: {effective}"
        )

        self.table.setRowCount(0)
        total_minutes = 0
        for block in sorted(registration.blocks, key=lambda b: (b.work_date, b.start_time)):
            minutes = (
                block.end_time.hour * 60
                + block.end_time.minute
                - block.start_time.hour * 60
                - block.start_time.minute
            )
            total_minutes += minutes
            row = self.table.rowCount()
            self.table.insertRow(row)
            set_employee_row(
                self.table,
                row,
                [
                    block.work_date.strftime("%d/%m/%Y"),
                    block.start_time.strftime("%H:%M"),
                    block.end_time.strftime("%H:%M"),
                    f"{minutes / 60:.2f}",
                    choice_text(WORK_TYPES, block.work_type),
                    block.notes or "",
                ],
                DETAIL_COLUMNS,
                row_user_data=block.id,
            )

        self.table.setToolTip(f"Tổng thời gian rảnh: {total_minutes / 60:.2f} giờ")
        self._update_actions()

    def _update_actions(self) -> None:
        registration = self.registration
        period_open = self._period_status != EmployeeWorkRegistrationPeriod.STATUS_CLOSED
        can_override = self._admin_override
        self.accept_btn.setEnabled(
            self._write_enabled
            and period_open
            and registration.status == EmployeeWorkRegistration.STATUS_SUBMITTED
        )
        self.reopen_btn.setEnabled(
            self._write_enabled
            and registration.status == EmployeeWorkRegistration.STATUS_ACCEPTED
            and (period_open or can_override)
        )
        blocks = sorted(registration.blocks, key=lambda b: (b.work_date, b.start_time))
        has_selection = 0 <= self.table.currentRow() < len(blocks)
        can_edit = (
            self._write_enabled
            and has_selection
            and (period_open or can_override)
            and (
                registration.status == EmployeeWorkRegistration.STATUS_DRAFT
                or can_override
            )
        )
        self.edit_btn.setEnabled(can_edit)
        self.delete_btn.setEnabled(can_edit)

    def _week_start(self):
        period = getattr(self.registration, "period", None)
        week_start = getattr(period, "week_start", None)
        if week_start is None:
            raise ValueError("Chưa biết tuần của đăng ký này.")
        return week_start

    def page_reads(self):
        yield [Read(
            self._rs, "list_for_employee", self.registration.employee_id, self._week_start()
        )]

    def reload(self):
        """Read the registration again; the shown one stays if that fails."""
        try:
            self._reload()
        except Exception as exc:
            if not shown_by_main_window(exc):
                raise

    def _reload(self):
        week_start = self._week_start()
        self.registration = self._rs.list_for_employee(
            self.registration.employee_id,
            week_start,
        )
        self.refresh()

    @in_background("Đang duyệt…", done="Đã duyệt")
    def _accept(self):
        if not self._write_enabled:
            return
        try:
            yield lambda: self._rs.accept(self.registration.employee_id, self._week_start())
            show_change(self, self._reload)
        except Exception as exc:
            if not shown_by_main_window(exc):
                QMessageBox.warning(self, "Duyệt đăng ký", str(exc))

    @in_background("Đang mở lại…", done="Đã mở lại")
    def _reopen(self):
        if not self._write_enabled:
            return
        try:
            yield lambda: self._rs.reopen(self.registration.employee_id, self._week_start())
            show_change(self, self._reload)
        except Exception as exc:
            if not shown_by_main_window(exc):
                QMessageBox.warning(self, "Mở lại đăng ký", str(exc))

    def _selected_block(self):
        row = self.table.currentRow()
        blocks = sorted(self.registration.blocks, key=lambda b: (b.work_date, b.start_time))
        if row < 0 or row >= len(blocks):
            return None
        return blocks[row]

    @staticmethod
    def _ask_reason(parent, title, prompt):
        reason, accepted = QInputDialog.getText(parent, title, prompt)
        value = reason.strip() if accepted else ""
        return value if accepted and value else None

    def _edit_selected(self):
        block = self._selected_block()
        if block is None or not self.edit_btn.isEnabled():
            return
        from centermanager.ui.employee_workspace.employee_work_registration_widget import (
            WorkRegistrationDialog,
            stored_block,
        )

        period = self.registration.period
        min_date = period.week_start
        max_date = period.week_start + timedelta(days=6)
        dialog = WorkRegistrationDialog(
            self,
            block,
            min_date=min_date,
            max_date=max_date,
        )

        def save():
            work_date, start_time, end_time, work_type, notes = dialog.values()
            with based_on(dialog.entry):
                self._rs.update(
                    block.id,
                    work_date=work_date,
                    start_time=start_time,
                    end_time=end_time,
                    work_type=work_type,
                    notes=notes,
                )

        def read():
            return stored_block(
                self._rs, self.registration.employee_id, self._week_start(), block.id
            )

        try:
            if save_from_dialog(dialog, save, read):
                show_change(self, self._reload)
        except Exception as exc:
            if not shown_by_main_window(exc):
                QMessageBox.warning(self, "Sửa đăng ký", str(exc))

    @in_background("Đang xóa…", done="Đã xóa")
    def _delete_selected(self):
        block = self._selected_block()
        if block is None or not self.delete_btn.isEnabled():
            return
        reason = self._ask_reason(
            self,
            "Xóa ca rảnh",
            "Lý do xóa ca rảnh này:",
        )
        if not reason:
            return
        if QMessageBox.question(
            self,
            "Xóa ca rảnh",
            "Xóa ca rảnh này?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            yield lambda: self._rs.delete(block.id)
            refreshed = yield lambda: self._rs.list_for_employee(
                self.registration.employee_id,
                self._week_start(),
            )
            if refreshed is not None:
                self.registration = refreshed
                self.refresh()
            else:
                self._back()
        except Exception as exc:
            if not shown_by_main_window(exc):
                QMessageBox.warning(self, "Xóa ca rảnh", str(exc))

    def _back(self):
        # The page stack of the workspace is the direct parent.
        parent = self.parent()
        while parent is not None and not hasattr(parent, "close_registration_detail"):
            parent = parent.parent()
        if parent is not None:
            parent.close_registration_detail()
