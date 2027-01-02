from __future__ import annotations

import logging
from datetime import timedelta

from PySide6.QtCore import QDate, QTime, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from centermanager.core.based_on import based_on
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.models.employee_work_registration import EmployeeWorkRegistration
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.words import WORK_TYPES, add_choices, choice_text, work_state_text
from centermanager.ui.background_action import in_background
from centermanager.ui.employee_workspace.saving_dialog import SavingDialog, save_from_dialog
from centermanager.ui.employee_workspace.table_layout import (
    CENTER,
    LEFT,
    RIGHT,
    EmployeeTableColumn,
    configure_employee_table,
    set_employee_row,
)

from centermanager.ui.page_loading import Read, show_change
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.remote_errors import NOT_LOADED_TITLE, shown_by_main_window

logger = logging.getLogger(__name__)


REGISTRATION_COLUMNS = [
    EmployeeTableColumn("fixed", 118, CENTER),
    EmployeeTableColumn("fixed", 82, CENTER),
    EmployeeTableColumn("fixed", 82, CENTER),
    EmployeeTableColumn("fixed", 78, RIGHT),
    EmployeeTableColumn("fixed", 118, CENTER),
    EmployeeTableColumn("stretch", None, LEFT),
]


class WorkRegistrationDialog(SavingDialog):
    def __init__(self, parent=None, entry=None, default_date=None, min_date=None, max_date=None):
        super().__init__(parent)
        self.setWindowTitle("Thêm ca rảnh" if entry is None else "Sửa ca rảnh")
        self.setMinimumWidth(430)
        form = QFormLayout(self)

        self.day = QDateEdit()
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("dd/MM/yyyy")
        d = default_date or get_clock().today()
        self.day.setDate(QDate(d.year, d.month, d.day))
        if min_date:
            self.day.setMinimumDate(QDate(min_date.year, min_date.month, min_date.day))
        if max_date:
            self.day.setMaximumDate(QDate(max_date.year, max_date.month, max_date.day))

        self.start = QTimeEdit()
        self.start.setDisplayFormat("HH:mm")
        self.start.setTime(QTime(9, 0))
        self.end = QTimeEdit()
        self.end.setDisplayFormat("HH:mm")
        self.end.setTime(QTime(17, 0))
        self.typ = QComboBox()
        add_choices(self.typ, WORK_TYPES)
        self.notes = QLineEdit()
        self.notes.setMaxLength(500)
        self.notes.setPlaceholderText("Không bắt buộc")

        for label, widget in (
            ("Ngày rảnh", self.day),
            ("Từ", self.start),
            ("Đến", self.end),
            ("Loại việc", self.typ),
            ("Ghi chú", self.notes),
        ):
            form.addRow(label, widget)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        self.add_unsaved_line(form)
        form.addRow(buttons)

        if entry:
            self.show_entry(entry)

    def show_entry(self, entry):
        self.entry = entry
        self.day.setDate(QDate(entry.work_date.year, entry.work_date.month, entry.work_date.day))
        self.start.setTime(QTime(entry.start_time.hour, entry.start_time.minute))
        self.end.setTime(QTime(entry.end_time.hour, entry.end_time.minute))
        self.typ.setCurrentIndex(self.typ.findData(entry.work_type))
        self.notes.setText(entry.notes or "")

    def _accept_if_valid(self):
        if self.start.time() >= self.end.time():
            QMessageBox.warning(self, "Giờ chưa đúng", "Giờ kết thúc phải sau giờ bắt đầu.")
            return
        self.accept()

    def values(self):
        return (
            self.day.date().toPython(),
            self.start.time().toPython(),
            self.end.time().toPython(),
            self.typ.currentData(),
            self.notes.text().strip() or None,
        )


def stored_block(service, employee_id, week_start, block_id):
    """The block as it is stored now, or None if it is gone."""
    registration = service.list_for_employee(employee_id, week_start)
    blocks = registration.blocks if registration else ()
    return next((block for block in blocks if block.id == block_id), None)


def registration_reads(service, employee_id):
    """What the widget reads, also before it exists."""
    week_start = service.next_week()
    return [
        Read(service, "list_for_employee", employee_id, week_start),
        Read(service, "get_period", week_start),
    ]


class EmployeeWorkRegistrationWidget(QWidget):
    """Employee self-service weekly availability registration."""

    SHOWN_AREAS = frozenset({DataArea.EMPLOYEES})

    def __init__(self, service, employee, editable=False, parent=None):
        super().__init__(parent)
        self.service = service
        self.employee = employee
        self.editable = bool(editable)
        self.registration = None
        self._last_error = None
        self._loaded = False
        self._setup()
        self.refresh()

    def _setup(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(16)

        desc = QLabel(
            "Ghi các ngày và giờ anh/chị làm được trong tuần tới, "
            "rồi gửi cả tuần để quản lý xếp lịch."
        )
        desc.setWordWrap(True)
        set_role(desc, "quiet")
        root.addWidget(desc)

        summary = QGroupBox("Tóm tắt đăng ký")
        grid = QGridLayout(summary)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)
        self.week = QLabel("—")
        self.status = QLabel("—")
        self.blocks_summary = QLabel("0 ca")
        self.hours_summary = QLabel("0.00 giờ")
        self.deadline_summary = QLabel("—")
        set_role(self.status, "strong")
        grid.addWidget(QLabel("Tuần"), 0, 0)
        grid.addWidget(self.week, 0, 1)
        grid.addWidget(QLabel("Tình trạng"), 0, 2)
        grid.addWidget(self.status, 0, 3)
        grid.addWidget(QLabel("Ca rảnh"), 1, 0)
        grid.addWidget(self.blocks_summary, 1, 1)
        grid.addWidget(QLabel("Tổng số giờ"), 1, 2)
        grid.addWidget(self.hours_summary, 1, 3)
        grid.addWidget(QLabel("Hạn gửi"), 2, 0)
        grid.addWidget(self.deadline_summary, 2, 1, 1, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        root.addWidget(summary)

        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setMinimumHeight(42)
        root.addWidget(self.message)

        actions = QHBoxLayout()
        self.add = QPushButton("Thêm ca rảnh")
        self.edit = QPushButton("Sửa")
        self.delete = QPushButton("Xóa")
        self.submit = QPushButton("Gửi đăng ký cả tuần")
        for button in (self.add, self.edit, self.delete):
            actions.addWidget(button)
        actions.addStretch()
        actions.addWidget(self.submit)
        root.addLayout(actions)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Ngày", "Từ", "Đến", "Số giờ", "Loại việc", "Ghi chú"])
        configure_employee_table(
            self.table,
            REGISTRATION_COLUMNS,
            row_height=36,
            minimum_height=280,
        )
        root.addWidget(self.table, 1)

        self.add.clicked.connect(self._add)
        self.edit.clicked.connect(self._edit)
        self.delete.clicked.connect(self._delete)
        self.submit.clicked.connect(self._submit_week)
        self.table.itemSelectionChanged.connect(self._update_actions)
        offer_row_actions(self.table, self._row_actions)
        self.set_editable(self.editable)

    def page_reads(self):
        yield registration_reads(self.service, self.employee.id)

    def _range(self):
        start = self.service.next_week()
        return start, start + timedelta(days=6)

    def set_editable(self, enabled):
        self.editable = bool(enabled)
        self._update_actions()

    def _is_draft(self):
        return self.registration is None or self.registration.status == EmployeeWorkRegistration.STATUS_DRAFT

    def _selected(self):
        return self._block_at(self.table.currentRow())

    def _block_at(self, row):
        if row < 0 or not self.registration:
            return None
        block_id = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        return next((block for block in self.registration.blocks if block.id == block_id), None)

    def _can_edit(self):
        return self.editable and self._loaded and self._is_draft()

    def _row_actions(self, row):
        block = self._block_at(row)
        if block is None:
            return []
        if not self._can_edit():
            return [RowAction(
                "Xem chi tiết",
                lambda: WorkRegistrationDialog(self, block).show_only("Ca rảnh"), main=True,
            )]
        return [
            RowAction("Sửa", lambda: self._edit_block(block), main=True),
            RowAction("Xóa", lambda: self._delete_block(block)),
        ]

    def _update_actions(self):
        can_edit = self._can_edit()
        selected = self._selected() is not None
        self.add.setEnabled(can_edit)
        self.edit.setEnabled(can_edit and selected)
        self.delete.setEnabled(can_edit and selected)
        self.submit.setEnabled(can_edit and bool(self.registration and self.registration.blocks))

    def refresh(self):
        try:
            start, end = self._range()
            self.week.setText(f"{start:%d/%m/%Y} – {end:%d/%m/%Y} (tuần tới)")
            self.registration = self.service.list_for_employee(self.employee.id, start)
            status = (
                self.registration.status
                if self.registration
                else EmployeeWorkRegistration.STATUS_DRAFT
            )
            self.status.setText(work_state_text(status))
            self.table.setRowCount(0)
            minutes = 0

            if self.registration:
                for block in sorted(
                    self.registration.blocks,
                    key=lambda item: (item.work_date, item.start_time),
                ):
                    row = self.table.rowCount()
                    self.table.insertRow(row)
                    duration = (
                        block.end_time.hour * 60 + block.end_time.minute
                    ) - (
                        block.start_time.hour * 60 + block.start_time.minute
                    )
                    minutes += duration
                    values = [
                        block.work_date.strftime("%d/%m/%Y"),
                        block.start_time.strftime("%H:%M"),
                        block.end_time.strftime("%H:%M"),
                        f"{duration/60:.2f}",
                        choice_text(WORK_TYPES, block.work_type),
                        block.notes or "",
                    ]
                    set_employee_row(
                        self.table,
                        row,
                        values,
                        REGISTRATION_COLUMNS,
                        row_user_data=block.id,
                    )

            count = len(self.registration.blocks) if self.registration else 0
            self.blocks_summary.setText(f"{count} ca")
            self.hours_summary.setText(f"{minutes/60:.2f} giờ")
            period = self.service.get_period(start)
            self.deadline_summary.setText(
                period.submission_deadline.strftime("%d/%m/%Y")
                if period.submission_deadline
                else "Chưa đặt"
            )
            self.message.setText(
                {
                    "DRAFT": "Bản nháp: còn sửa được trước khi gửi.",
                    "SUBMITTED": "Đã gửi cho quản lý. Muốn sửa thì quản lý phải mở lại.",
                    "ACCEPTED": "Quản lý đã duyệt. Đăng ký của tuần này đã khóa.",
                }.get(status, "")
            )
            self._loaded = True
            self._update_actions()
        except Exception as exc:
            self.registration = None
            self._loaded = False
            self.table.setRowCount(0)
            for label in (
                self.status, self.blocks_summary, self.hours_summary, self.deadline_summary
            ):
                label.setText("—")
            self.message.setText(
                NOT_LOADED_TITLE if shown_by_main_window(exc)
                else f"Chưa tải được đăng ký ca làm. {exc}"
            )
            logger.exception("weekly registration refresh failed")
            self._update_actions()

    def _mutate(self, fn, title):
        """Steps of a handler ``in_background`` whose service call is ``fn``."""
        try:
            yield fn
        except Exception as exc:
            if not self._may_show_changes_after(exc, title):
                return
        show_change(self, self.refresh)

    def _may_show_changes_after(self, exc, title) -> bool:
        if shown_by_main_window(exc):
            return False
        QMessageBox.warning(self, title, str(exc))
        return True

    def _save_entered(self, dialog, save, read=None):
        title = "Đăng ký ca làm"
        try:
            if not save_from_dialog(dialog, save, read):
                return  # The user cancelled the dialog.
        except Exception as exc:
            if not self._may_show_changes_after(exc, title):
                return
        show_change(self, self.refresh)

    def _add(self):
        start, end = self._range()
        dialog = WorkRegistrationDialog(
            self,
            default_date=start,
            min_date=start,
            max_date=end,
        )
        self._save_entered(
            dialog,
            lambda: self.service.create(
                self.employee.id,
                *dialog.values(),
                week_start=start,
            ),
        )

    def _edit(self):
        block = self._selected()
        if block:
            self._edit_block(block)

    def _edit_block(self, block):
        start, end = self._range()
        dialog = WorkRegistrationDialog(self, block, min_date=start, max_date=end)

        def save():
            values = dialog.values()
            with based_on(dialog.entry):
                self.service.update(
                    block.id,
                    work_date=values[0],
                    start_time=values[1],
                    end_time=values[2],
                    work_type=values[3],
                    notes=values[4],
                )

        self._save_entered(
            dialog, save, lambda: stored_block(self.service, self.employee.id, start, block.id)
        )

    def _delete(self):
        block = self._selected()
        if block:
            self._delete_block(block)

    @in_background("Đang xóa…", done="Đã xóa")
    def _delete_block(self, block):
        if QMessageBox.question(
            self,
            "Xóa ca rảnh",
            "Xóa ca rảnh này?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes:
            yield from self._mutate(lambda: self.service.delete(block.id), "Đăng ký ca làm")

    @in_background("Đang gửi…", done="Đã gửi")
    def _submit_week(self):
        start, end = self._range()
        if self.registration and QMessageBox.question(
            self,
            "Gửi đăng ký",
            f"Gửi đăng ký cho tuần {start:%d/%m/%Y} – {end:%d/%m/%Y}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes:
            yield from self._mutate(
                lambda: self.service.submit_week(self.employee.id, start),
                "Gửi đăng ký",
            )
