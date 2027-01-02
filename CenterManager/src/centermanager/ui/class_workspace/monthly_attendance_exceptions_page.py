"""Monthly attendance exceptions table — read-only operations report."""
from PySide6.QtCore import Qt, Signal
from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
    QPushButton, QSpinBox, QDoubleSpinBox, QFileDialog, QMessageBox, QHeaderView,
)
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.services.monthly_attendance_exception_service import MonthlyAttendanceExceptionService
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import Tabs
from centermanager.ui.design_system.page import HeadBar
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.page_loading import Read, refresh_page
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared import DataTable
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions, run_main
from centermanager.ui.class_workspace.student_month_sessions_dialog import StudentMonthSessionsDialog
from centermanager.ui.edit_access import can, restrict, server_mode
from centermanager.ui.file_transfer import FileTransfer
from centermanager.ui.remote_errors import shown_by_main_window


class MonthlyAttendanceExceptionsPage(QWidget):
    SHOWN_AREAS = frozenset({
        DataArea.CLASSES, DataArea.ENROLLMENTS, DataArea.SESSIONS, DataArea.STUDENTS,
        DataArea.TEACHERS,
    })

    session_requested = Signal(int, int)  # class id, session id

    def __init__(self, service: MonthlyAttendanceExceptionService, class_service, parent=None):
        super().__init__(parent)
        self._service = service
        self._classes = class_service
        self._rows = []
        self._sessions = []
        self._archived: set[int] = set()
        today = get_clock().today()
        self._shown_month = (today.year, today.month)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["md"])
        self.head_bar = HeadBar()
        toolbar = QHBoxLayout()
        toolbar.setSpacing(SPACING["sm"])
        self.year = QSpinBox()
        self.year.setRange(2000, 2100)
        self.year.setValue(today.year)
        self.month = QSpinBox()
        self.month.setRange(1, 12)
        self.month.setValue(today.month)
        self.class_filter = QComboBox()
        self.class_filter.addItem("Tất cả lớp", None)
        self.issue = QComboBox()
        self.issue.addItem("Tất cả trường hợp", "ALL")
        self.issue.addItem("Tỷ lệ có mặt dưới ngưỡng", "LOW_ATTENDANCE")
        self.issue.addItem("Thiếu ghi nhận điểm danh", "MISSING_RECORDS")
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(0, 100)
        self.threshold.setValue(80)
        self.threshold.setSuffix("%")
        for title, widget in (
            ("Năm", self.year), ("Tháng", self.month),
            ("Lớp", self.class_filter), ("Loại", self.issue),
            ("Ngưỡng có mặt", self.threshold),
        ):
            toolbar.addWidget(set_role(QLabel(title), "quiet"))
            toolbar.addWidget(widget)
        toolbar.addStretch()
        refresh = self.head_bar.add(QPushButton("Xem"))
        set_role(refresh, "primary")
        refresh.setToolTip("Đọc lại theo tháng, lớp và ngưỡng đang chọn")
        refresh.clicked.connect(lambda: refresh_page(self))
        export = QPushButton("Xuất CSV")
        export.clicked.connect(self.export_csv)
        self.export_btn = export
        restrict(
            export,
            "MonthlyAttendanceExceptionService.list_rows",
            "MonthlyAttendanceExceptionService.list_sessions",
        )
        self.head_bar.add(export)
        layout.addLayout(toolbar)
        self.summary = QLabel("Chọn tháng để xem học sinh cần theo dõi.")
        layout.addWidget(self.summary)
        self.transfer = FileTransfer(self, title="Xuất CSV")
        self.transfer.busy_changed.connect(lambda busy: export.setEnabled(not busy))
        layout.addWidget(self.transfer)
        self.tabs = Tabs(self)
        layout.addWidget(self.tabs, 1)
        columns = [
            {
                "key": key, "label": title, "sortable": False,
                "align": "left" if key in {"student_code", "student_name", "class_name"} else "right",
            }
            for key, title in [
                ("student_code", "Mã HS"), ("student_name", "Học sinh"),
                ("class_name", "Lớp"), ("required", "Buổi phải học"),
                ("present", "Có mặt"), ("absent", "Vắng"),
                ("missing", "Chưa nhập"), ("attendance_rate", "Có mặt %"),
                ("recording_rate", "Đã ghi nhận %"),
            ]
        ]
        # Nine attendance columns cannot safely fit into a narrow window.
        self.table = self._scrolling_table(columns, (110, 190, 175, 125, 90, 85, 105, 115, 135))
        offer_row_actions(self.table, self._student_actions)
        self.tabs.addTab(self.table, "Theo học sinh")
        self.tabs.addTab(self._session_tab(), "")
        self._show_session_count()

    @staticmethod
    def _scrolling_table(columns, widths) -> DataTable:
        table = DataTable(columns, page_size=100)
        grid = table.table
        grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        grid.horizontalHeader().setStretchLastSection(False)
        grid.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        grid.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        for index, width in enumerate(widths):
            grid.setColumnWidth(index, width)
        return table

    def _session_tab(self) -> QWidget:
        """Completed sessions with missing records, each a double click from its sheet."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        hint = QLabel(
            "Buổi đã hoàn thành vẫn được tính học phí khi chưa điểm danh. "
            "Mở buổi để điểm danh bù; đủ rồi thì buổi rời danh sách."
        )
        hint.setWordWrap(True)
        header.addWidget(hint, 1)
        self.open_session_btn = QPushButton("Mở buổi học")
        self.open_session_btn.clicked.connect(self._open_selected_session)
        header.addWidget(self.open_session_btn)
        layout.addLayout(header)
        self.session_table = self._scrolling_table(
            [
                {"key": key, "label": title, "sortable": False}
                for key, title in [
                    ("date", "Ngày"), ("class_name", "Lớp"), ("session", "Buổi"),
                    ("teacher_name", "Giáo viên"), ("missing", "Số em thiếu"),
                ]
            ],
            (100, 210, 250, 180, 120),
        )
        self.session_table.selection_changed.connect(self._update_open_button)
        offer_row_actions(self.session_table, self._session_actions)
        layout.addWidget(self.session_table)
        self._update_open_button()
        return tab

    def _show_session_count(self) -> None:
        self.tabs.setTabText(1, f"Buổi thiếu điểm danh ({len(self._sessions)})")

    def _update_open_button(self, _rows=None) -> None:
        self.open_session_btn.setEnabled(len(self.session_table.selected_data_indices()) == 1)
        restrict(self.open_session_btn, "SessionService.get_session")

    def _open_selected_session(self) -> None:
        rows = self.session_table.selected_data_indices()
        if len(rows) == 1:
            run_main(self._session_actions(rows[0]))

    def _session_actions(self, row: int) -> list[RowAction]:
        session = self._sessions[row]
        actions = []
        if can("SessionService.get_session"):
            actions.append(RowAction("Mở buổi học", lambda: self.session_requested.emit(
                session["class_id"], session["session_id"]
            ), main=True))
        records = RecordNavigator.of(self)
        return actions + (records.class_action(session["class_id"]) if records is not None else [])

    def _student_actions(self, row: int) -> list[RowAction]:
        student = self._rows[row]
        actions = [
            RowAction("Xem các buổi trong tháng", lambda: self._show_sessions_of(student), main=True)
        ]
        records = RecordNavigator.of(self)
        if records is not None:
            actions += records.student_action(student["student_id"])
            actions += records.class_action(student["class_id"])
        return actions

    @in_background()
    def _show_sessions_of(self, student: dict) -> None:
        year, month = self._shown_month
        try:
            sessions = yield lambda: self._service.list_student_sessions(
                year=year, month=month,
                class_id=student["class_id"], student_id=student["student_id"],
            )
        except Exception as exc:
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Điểm danh tháng", str(exc))
            return
        StudentMonthSessionsDialog(
            f"{student['student_name']} · {student['class_name']} · tháng {month:02d}/{year}",
            sessions, self,
        ).exec()

    def page_reads(self):
        yield [
            Read(self._classes, "list_classes", include_archived=True),
            Read(self._service, "list_rows", **self._row_filters()),
            Read(self._service, "list_sessions", **self._session_filters()),
        ]

    def refresh(self):
        try:
            selected = self.class_filter.currentData()
            classes = self._classes.list_classes(include_archived=True)
            self._archived = {cls.id for cls in classes if cls.deleted_at is not None}
            previous = self.class_filter.blockSignals(True)
            self.class_filter.clear()
            self.class_filter.addItem("Tất cả lớp", None)
            for cls in classes:
                self.class_filter.addItem(cls.name, cls.id)
            index = self.class_filter.findData(selected)
            self.class_filter.setCurrentIndex(max(0, index))
            self.class_filter.blockSignals(previous)
            self._rows = self._service.list_rows(**self._row_filters())
            # The month box may be changed before the rows are read again.
            self._shown_month = (self.year.value(), self.month.value())
            self._sessions = self._service.list_sessions(**self._session_filters())
            rendered = []
            for row in self._rows:
                rendered.append({
                    **row,
                    "_id": (row["student_id"], row["class_id"]),
                    "attendance_rate": f'{row["attendance_rate"]:.1f}%',
                    "recording_rate": f'{row["recording_rate"]:.1f}%',
                })
            self.table.set_server_data(rendered, len(rendered), page=1, page_size=max(1, len(rendered)))
            self.session_table.set_server_data(
                [
                    {
                        **row,
                        "_id": row["session_id"],
                        "date": row["date"].strftime("%d/%m/%Y"),
                        "session": f'#{row["session_number"]} · {row["title"]}',
                    }
                    for row in self._sessions
                ],
                len(self._sessions), page=1, page_size=max(1, len(self._sessions)),
            )
            self._show_session_count()
            self.summary.setText(
                f'{len(self._rows)} học sinh cần theo dõi · '
                'Có mặt và thiếu ghi nhận là hai chỉ số độc lập.'
            )
        except Exception as exc:
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Điểm danh tháng", str(exc))

    def is_archived(self, class_id: int) -> bool:
        return class_id in self._archived

    def _row_filters(self) -> dict:
        return dict(
            self._session_filters(),
            minimum_rate=self.threshold.value(), issue=self.issue.currentData(),
        )

    def _session_filters(self) -> dict:
        """Threshold and kind of issue are about students only."""
        return dict(
            year=self.year.value(), month=self.month.value(),
            class_id=self.class_filter.currentData(),
        )

    def export_csv(self):
        # Requery without pagination to avoid a stale subset or partial table export.
        try:
            filters = dict(
                year=self.year.value(), month=self.month.value(),
                class_id=self.class_filter.currentData(),
                minimum_rate=self.threshold.value(), issue=self.issue.currentData(),
            )
            proposed = f'attendance_exceptions_{self.year.value()}_{self.month.value():02d}.csv'
            if server_mode():
                self.transfer.export(
                    "Xuất CSV điểm danh tháng", proposed,
                    lambda path: self._service.write_csv(path, **filters),
                )
                return
            rows = self._service.list_rows(**filters)
            sessions = self._service.list_sessions(**self._session_filters())
            filename, _ = QFileDialog.getSaveFileName(
                self, "Xuất CSV điểm danh tháng",
                proposed,
                "Tệp CSV (*.csv)",
            )
            if filename:
                path = Path(filename if filename.lower().endswith(".csv") else filename + ".csv")
                path.write_text(self._service.to_csv(rows, sessions), encoding="utf-8-sig")
        except Exception as exc:
            QMessageBox.critical(self, "Xuất CSV", str(exc))
