from __future__ import annotations

import logging
from calendar import monthrange
from datetime import date, time

from PySide6.QtCore import QDate, QTime, Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTableWidget,
    QPushButton, QComboBox, QDateEdit, QTimeEdit, QFormLayout, QLineEdit,
    QMessageBox, QLabel, QDialogButtonBox,
)

from centermanager.core.based_on import based_on
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.models.employee_working_time import EmployeeWorkingTimeEntry
from centermanager.ui.words import WORK_TYPES, add_choices, choice_text, work_state_text
from centermanager.ui.background_action import in_background
from centermanager.ui.employee_workspace.error_boundary import (
    execute_ui_operation,
    ui_operation,
)
from centermanager.ui.employee_workspace.saving_dialog import SavingDialog, save_from_dialog
from centermanager.ui.employee_workspace.table_layout import (
    CENTER,
    RIGHT,
    EmployeeTableColumn,
    configure_employee_table,
    set_employee_row,
)

from centermanager.ui.page_loading import Read, load_rows, show_change
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.optional_date import OptionalTimeEdit
from centermanager.ui.remote_errors import NOT_LOADED_TITLE, shown_by_main_window
from centermanager.ui.unsaved_line import found

logger = logging.getLogger(__name__)


WORKING_TIME_COLUMNS = [
    EmployeeTableColumn("fixed", 118, CENTER),
    EmployeeTableColumn("fixed", 82, CENTER),
    EmployeeTableColumn("fixed", 82, CENTER),
    EmployeeTableColumn("fixed", 78, RIGHT),
    EmployeeTableColumn("fixed", 112, CENTER),
    EmployeeTableColumn("fixed", 110, CENTER),
    EmployeeTableColumn("stretch", None, CENTER),
]


class WorkingTimeBookingDialog(SavingDialog):
    def __init__(self, parent=None, entry=None, default_date=None):
        super().__init__(parent)
        self.setWindowTitle("Giờ làm")
        self.setMinimumWidth(420)
        form = QFormLayout(self)
        self.day = QDateEdit()
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("dd/MM/yyyy")
        d = default_date or get_clock().today()
        self.day.setDate(QDate(d.year, d.month, d.day))
        self.start = QTimeEdit()
        self.start.setDisplayFormat("HH:mm")
        self.start.setTime(QTime(9, 0))
        # Empty while the employee has not checked out.
        self.end = OptionalTimeEdit(suggest=time(17, 0))
        self.end.set_value(time(17, 0))
        self.typ = QComboBox()
        add_choices(self.typ, WORK_TYPES)
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("Không bắt buộc")
        form.addRow("Ngày", self.day)
        form.addRow("Bắt đầu", self.start)
        form.addRow("Kết thúc", self.end)
        form.addRow("Loại việc", self.typ)
        form.addRow("Ghi chú", self.notes)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.add_unsaved_line(form)
        form.addRow(buttons)
        if entry:
            self.show_entry(entry)

    def show_entry(self, entry):
        self.entry = entry
        self.day.setDate(QDate(entry.work_date.year, entry.work_date.month, entry.work_date.day))
        self.start.setTime(QTime(entry.start_time.hour, entry.start_time.minute))
        self.end.set_value(entry.end_time)
        self.typ.setCurrentIndex(self.typ.findData(entry.work_type))
        self.notes.setText(entry.notes or "")

    def values(self):
        return (
            self.day.date().toPython(),
            self.start.time().toPython(),
            self.end.value(),
            self.typ.currentData(),
            self.notes.text().strip() or None,
        )


def _month(year, month):
    return date(year, month, 1), date(year, month, monthrange(year, month)[1])


def working_time_reads(service, employee_id, month_start):
    """What the widget reads for a month; a new one shows the present month."""
    start, end = _month(month_start.year, month_start.month)
    return [
        Read(service, "list_entries", employee_id, start, end),
        Read(service, "monthly_summary", employee_id, start.year, start.month),
    ]


class EmployeeWorkingTimeWidget(QWidget):
    """Working-time booking, check-in/out and monthly summary."""

    SHOWN_AREAS = frozenset({DataArea.EMPLOYEES})

    def __init__(self, service, employee, editable=False, management=False, parent=None):
        super().__init__(parent)
        self.service = service
        self.employee = employee
        self.editable = bool(editable)
        self.management = bool(management)
        self._entries = {}
        self._build()
        self.refresh()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.month = QDateEdit()
        self.month.setCalendarPopup(True)
        self.month.setDisplayFormat("MM/yyyy")
        self.month.setDate(get_clock().today())
        self.month.dateChanged.connect(
            lambda _date: load_rows(self, self.refresh, self.table)
        )
        controls.addWidget(QLabel("Tháng"))
        controls.addWidget(self.month)

        self.summary = QLabel("—")
        self.summary.setWordWrap(True)
        controls.addWidget(self.summary, 1)

        self.checkin = QPushButton("Vào ca")
        self.checkout = QPushButton("Ra ca")
        self.add = QPushButton("Ghi giờ làm")
        self.edit = QPushButton("Sửa")
        self.delete = QPushButton("Xóa")
        for button in (self.checkin, self.checkout):
            controls.addWidget(button)
        if self.management:
            for button in (self.add, self.edit, self.delete):
                controls.addWidget(button)
        root.addLayout(controls)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Ngày", "Bắt đầu", "Kết thúc", "Số giờ", "Loại việc", "Nguồn", "Tình trạng"]
        )
        configure_employee_table(
            self.table,
            WORKING_TIME_COLUMNS,
            row_height=36,
            minimum_height=280,
        )
        root.addWidget(self.table, 1)
        offer_row_actions(self.table, self._row_actions)

        self.checkin.clicked.connect(self._check_in)
        self.checkout.clicked.connect(self._check_out)
        if self.management:
            self.add.clicked.connect(self._add)
            self.edit.clicked.connect(self._edit)
            self.delete.clicked.connect(self._delete)
        self.set_editable(self.editable)

    def set_editable(self, enabled):
        self.editable = bool(enabled)
        for button in (self.checkin, self.checkout):
            button.setEnabled(self.editable)
        if self.management:
            for button in (self.add, self.edit, self.delete):
                button.setEnabled(self.editable)

    def _entry_id_at(self, row):
        return self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def _row_actions(self, row):
        entry_id = self._entry_id_at(row)
        if not (self.management and self.editable):
            entry = self._entries[entry_id]
            return [RowAction(
                "Xem chi tiết",
                lambda: WorkingTimeBookingDialog(self, entry).show_only("Giờ làm"), main=True,
            )]
        return [
            RowAction("Sửa", lambda: self._edit_entry(entry_id), main=True),
            RowAction("Xóa", lambda: self._delete_entry(entry_id)),
        ]

    def _range(self):
        q = self.month.date()
        return _month(q.year(), q.month())

    def page_reads(self):
        yield working_time_reads(self.service, self.employee.id, self._range()[0])

    def _handle_error(self, title, exc):
        if shown_by_main_window(exc):
            return
        QMessageBox.warning(
            self,
            title,
            f"Chưa thực hiện được.\n\n{exc}",
        )

    def refresh(self):
        def action():
            start, end = self._range()
            rows = self.service.list_entries(self.employee.id, start, end)
            self._entries = {entry.id: entry for entry in rows}
            self.table.setRowCount(0)
            for entry in rows:
                row = self.table.rowCount()
                self.table.insertRow(row)
                minutes = self.service.minutes(entry.start_time, entry.end_time)
                values = [
                    entry.work_date.strftime("%d/%m/%Y"),
                    entry.start_time.strftime("%H:%M"),
                    entry.end_time.strftime("%H:%M") if entry.end_time else "Chưa ra ca",
                    f"{minutes / 60:.2f}",
                    choice_text(WORK_TYPES, entry.work_type),
                    work_state_text(entry.source),
                    work_state_text(entry.status),
                ]
                set_employee_row(
                    self.table,
                    row,
                    values,
                    WORKING_TIME_COLUMNS,
                    row_user_data=entry.id,
                )

            summary = self.service.monthly_summary(self.employee.id, start.year, start.month)
            self.summary.setText(
                f"Thực tế {summary['actual_minutes']/60:.2f} giờ  ·  "
                f"Theo lịch {summary['expected_minutes']/60:.2f} giờ  ·  "
                f"Làm thêm {summary['overtime_minutes']/60:.2f} giờ  ·  "
                f"Thiếu {summary['shortfall_minutes']/60:.2f} giờ"
            )

        def on_error(exc):
            # Nothing of another month may stay on the screen.
            self.table.setRowCount(0)
            self.summary.setText(NOT_LOADED_TITLE)
            self._handle_error("Giờ làm", exc)

        execute_ui_operation(
            logger_obj=logger,
            operation="working_time.refresh",
            action=action,
            on_error=on_error,
            employee_id=self.employee.id,
            capability="working_time.view",
        )

    def _add(self):
        dialog = WorkingTimeBookingDialog(self, default_date=get_clock().today())
        execute_ui_operation(
            logger_obj=logger,
            operation="working_time.create_booking",
            action=lambda: save_from_dialog(
                dialog, lambda: self.service.create_booking(self.employee.id, *dialog.values())
            ) and show_change(self, self.refresh),
            on_error=lambda exc: self._handle_error("Giờ làm", exc),
            employee_id=self.employee.id,
            capability="working_time.manage",
        )

    def _edit(self):
        row = self.table.currentRow()
        if row < 0:
            return
        self._edit_entry(self._entry_id_at(row))

    @in_background()
    def _edit_entry(self, entry_id):
        def read():
            entries = self.service.list_entries(self.employee.id)
            return next((e for e in entries if e.id == entry_id), None)

        entry = None

        def read_entry():
            nonlocal entry
            entry = found(read())

        def edit():
            dialog = WorkingTimeBookingDialog(self, entry)

            def save():
                values = dialog.values()
                with based_on(dialog.entry):
                    self.service.update_booking(
                        entry_id,
                        work_date=values[0],
                        start_time=values[1],
                        end_time=values[2],
                        work_type=values[3],
                        notes=values[4],
                    )

            if save_from_dialog(dialog, save, read):
                show_change(self, self.refresh)

        about = dict(
            logger_obj=logger,
            operation="working_time.update_booking",
            on_error=lambda exc: self._handle_error("Giờ làm", exc),
            employee_id=self.employee.id,
            record_id=entry_id,
            capability="working_time.manage",
        )
        if (yield from ui_operation(action=read_entry, **about)):
            execute_ui_operation(action=edit, **about)

    def _delete(self):
        row = self.table.currentRow()
        if row < 0:
            return
        self._delete_entry(self._entry_id_at(row))

    @in_background("Đang xóa…", done="Đã xóa")
    def _delete_entry(self, entry_id):
        if QMessageBox.question(
            self,
            "Xóa giờ làm",
            "Xóa lần ghi giờ làm này?",
        ) == QMessageBox.StandardButton.Yes:
            if (yield from ui_operation(
                logger_obj=logger,
                operation="working_time.delete_entry",
                action=lambda: self.service.delete_entry(entry_id),
                on_error=lambda exc: self._handle_error("Giờ làm", exc),
                employee_id=self.employee.id,
                record_id=entry_id,
                capability="working_time.manage",
            )):
                show_change(self, self.refresh)

    @in_background("Đang ghi…", done="Đã ghi giờ vào")
    def _check_in(self):
        if (yield from ui_operation(
            logger_obj=logger,
            operation="working_time.check_in",
            action=lambda: self.service.check_in(self.employee.id),
            on_error=lambda exc: self._handle_error("Vào ca", exc),
            employee_id=self.employee.id,
            capability="working_time.create.self",
        )):
            show_change(self, self.refresh)

    @in_background("Đang ghi…", done="Đã ghi giờ ra")
    def _check_out(self):
        def action():
            today = get_clock().today()
            rows = self.service.list_entries(self.employee.id, today, today)
            open_rows = [e for e in rows if e.status == EmployeeWorkingTimeEntry.STATUS_OPEN]
            if not open_rows:
                raise ValueError("Hôm nay chưa vào ca nên chưa ra ca được.")
            if len(open_rows) > 1:
                raise ValueError(
                    "Hôm nay có nhiều lần vào ca chưa ra ca. Hãy nhờ quản lý sửa giờ làm trước."
                )
            self.service.check_out(open_rows[0].id)

        if (yield from ui_operation(
            logger_obj=logger,
            operation="working_time.check_out",
            action=action,
            on_error=lambda exc: self._handle_error("Ra ca", exc),
            employee_id=self.employee.id,
            capability="working_time.create.self",
        )):
            show_change(self, self.refresh)
