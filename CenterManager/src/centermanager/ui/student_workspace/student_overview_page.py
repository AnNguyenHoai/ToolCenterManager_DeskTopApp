"""Read-only student overview for reception and center operations."""
from __future__ import annotations

from datetime import date
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
                               QSpinBox, QLineEdit, QPushButton, QMessageBox)
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.ui.page_loading import Read, load_rows, refresh_page
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared import DataTable, TableDensity
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.remote_errors import shown_by_main_window


class StudentOverviewPage(QWidget):
    SHOWN_AREAS = frozenset({
        DataArea.STUDENTS, DataArea.CLASSES, DataArea.ENROLLMENTS, DataArea.SESSIONS,
        DataArea.FINANCE,
    })

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self._service = service
        self._rows = []
        self._shown = []  # the rows of the table, in its order
        now = get_clock().today()
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.year = QSpinBox()
        self.year.setRange(2000, 2100)
        self.year.setValue(now.year)
        self.month = QSpinBox()
        self.month.setRange(1, 12)
        self.month.setValue(now.month)
        self.status = QComboBox()
        self.status.addItem("Tất cả trạng thái", None)
        self.status.addItem("Đang hoạt động", "ACTIVE")
        self.status.addItem("Archived", "ARCHIVED")
        # Operational views start with active students; historical data remains
        # selectable and included in independent finance/debt calculations.
        self.status.setCurrentIndex(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Tìm mã hoặc tên học sinh")
        for label, control in (("Năm", self.year), ("Tháng", self.month), ("Trạng thái", self.status)):
            bar.addWidget(QLabel(label))
            bar.addWidget(control)
        bar.addWidget(self.search)
        refresh = QPushButton("Làm mới")
        refresh.clicked.connect(lambda: refresh_page(self))
        bar.addWidget(refresh)
        layout.addLayout(bar)
        self.summary = QLabel("Tổng quan học sinh")
        layout.addWidget(self.summary)
        columns = [
            {"key": key, "label": title, "sortable": False} for key, title in (
                ("student_code", "Mã HS"), ("student_name", "Học sinh"),
                ("status", "Trạng thái"), ("classes", "Lớp đang học"),
                ("monthly_classes", "Lớp có buổi trong tháng"),
                ("due", "Buổi cần học"), ("present", "Có mặt"),
                ("absent", "Vắng"), ("missing", "Chưa nhập"),
                ("attendance_rate", "Có mặt %"), ("debt", "Còn nợ (VND)"),
            )
        ]
        self.table = DataTable(columns, page_size=50, density=TableDensity.COMPACT)
        offer_row_actions(self.table, self._row_actions)
        layout.addWidget(self.table)
        for control in (self.year, self.month):
            control.valueChanged.connect(
                lambda _value: load_rows(self, self.refresh, self.table)
            )
        self.status.currentIndexChanged.connect(self._render)
        self.search.textChanged.connect(self._render)

    def page_reads(self):
        yield [Read(
            self._service, "list_rows", year=self.year.value(), month=self.month.value()
        )]

    def refresh(self, *_args):
        try:
            self._rows = self._service.list_rows(year=self.year.value(), month=self.month.value())
            self._render()
        except Exception as exc:
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Student Overview", str(exc))

    def _render(self, *_args):
        keyword = self.search.text().strip().casefold()
        status = self.status.currentData()
        rows = [
            row for row in self._rows
            if (not keyword or keyword in (row["student_code"] or "").casefold()
                or keyword in (row["student_name"] or "").casefold())
            and (status is None or row["status"] == status)
        ]
        self._shown = rows
        rendered = [
            {
                **row,
                "_id": row["student_id"],
                "attendance_rate": "—" if row["attendance_rate"] is None
                    else f'{row["attendance_rate"]:.1f}%',
                "debt": "—" if row["debt"] is None else f'{row["debt"]:,}',
            }
            for row in rows
        ]
        self.table.set_server_data(rendered, len(rendered), page=1, page_size=max(1, len(rendered)))
        summary = f'{len(rows)} học sinh · {sum(row["missing"] for row in rows)} lượt chưa nhập'
        # The server withholds debt (None) from users without finance.view.
        if all(row["debt"] is not None for row in rows):
            summary += f' · {sum(row["debt"] for row in rows):,} VND công nợ'
        self.summary.setText(summary)

    def _row_actions(self, row: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        if records is None or not 0 <= row < len(self._shown):
            return []
        student = self._shown[row]
        actions = [
            *records.student_action(student["student_id"], main=True),
            *records.student_finance_action(student["student_id"]),
        ]
        for class_ in student.get("class_links", []):  # An older server does not send it.
            actions += records.class_action(class_["id"], f"Mở lớp {class_['name']}")
        return actions
