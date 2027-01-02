# -*- coding: utf-8 -*-
"""
ReportListWidget - displays list of generated reports for a student.
"""
import os
import sys
from pathlib import PurePath
import subprocess
from typing import Optional, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QMessageBox, QFrame
)

from centermanager.models.report import Report
from centermanager.services.report_service import ReportService
from centermanager.ui.design_system.desktop import ElidedLabel, set_role
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.edit_access import restrict, server_mode

STUDENT_REPORT_METHOD = "StudentReportService.get_student_report_data"
ON_REQUEST_TEXT = (
    "Ở chế độ server, báo cáo được tạo từ dữ liệu mới nhất mỗi khi bạn bấm Xuất.\n"
    "Máy chủ không lưu lịch sử báo cáo."
)


_EVENTS = {
    "progress_50": "50% tiến độ", "progress_100": "Hoàn thành", "midterm": "Giữa kỳ",
    "final": "Cuối kỳ", "monthly": "Hàng tháng", "daily": "Hàng ngày",
}


class ReportListWidget(QWidget):
    report_changed = Signal()
    export_clicked = Signal()

    def __init__(self, report_service: ReportService, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._service = report_service
        self._student_id: Optional[int] = None
        self._reports: List[Report] = []
        self._write_enabled = False

        self._setup_ui()
        self._show_empty()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING['sm'])

        layout.addWidget(set_role(QLabel("Báo cáo PDF"), "sectionTitle"))
        self.container = QWidget()
        self.container_layout = QVBoxLayout(self.container)
        self.container_layout.setContentsMargins(0, 0, 0, 0)
        self.container_layout.setSpacing(SPACING['sm'])
        layout.addWidget(self.container)

        # The server keeps no reports and makes none by itself (D-019).
        self.export_btn = QPushButton("Xuất báo cáo PDF")
        self.export_btn.clicked.connect(self.export_clicked.emit)
        restrict(self.export_btn, STUDENT_REPORT_METHOD)
        self.export_btn.setVisible(server_mode())
        layout.addWidget(self.export_btn, alignment=Qt.AlignmentFlag.AlignLeft)

    def _clear(self):
        while self.container_layout.count():
            widget = self.container_layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()  # It is only deleted by the next round of events.
                widget.hide()  # It is only deleted by the next round of events.
                widget.deleteLater()

    def _show_empty(self):
        self._clear()
        label = set_role(
            QLabel(ON_REQUEST_TEXT if server_mode() else "Chưa có báo cáo nào."), "quiet"
        )
        label.setWordWrap(True)
        self.container_layout.addWidget(label)

    def set_student(self, student_id: int):
        self._student_id = student_id
        self._load_reports()

    def _load_reports(self):
        if self._student_id is None or server_mode():
            self._show_empty()
            return
        try:
            self._reports = self._service.get_student_reports(self._student_id)
            self._update_list()
        except Exception as e:
            self._show_empty()

    def _update_list(self):
        if not self._reports:
            self._show_empty()
            return
        self._clear()
        for report in self._reports:
            self.container_layout.addWidget(self._create_report_item(report))

    def _create_report_item(self, report: Report) -> QWidget:
        widget = set_role(QFrame(), "card")
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(SPACING["md"], SPACING["sm"], SPACING["md"], SPACING["sm"])

        # A path of this computer, so the separator may be either.
        filename = PurePath(report.file_path.replace("\\", "/")).name or "Báo cáo"
        layout.addWidget(set_role(ElidedLabel(filename, parent=widget), "strong"), 1)
        about = [
            {"manual": "Xuất tay", "automatic": "Tự động"}.get(report.report_type, report.report_type),
            f"{report.generated_at:%d/%m/%Y %H:%M}", report.generated_by,
            _EVENTS.get(report.trigger_event, report.trigger_event),
        ]
        layout.addWidget(set_role(QLabel(" · ".join(filter(None, about))), "quiet"))

        open_btn = set_role(QPushButton("Mở"), "link")
        open_btn.clicked.connect(lambda: self._open_report(report.id))
        layout.addWidget(open_btn)

        delete_btn = set_role(QPushButton("Xóa"), "link")
        delete_btn.setEnabled(self._write_enabled)
        delete_btn.clicked.connect(lambda: self._delete_report(report.id))
        layout.addWidget(delete_btn)
        return widget

    def _open_report(self, report_id: int):
        file_path = self._service.get_report_file_path(report_id)
        if file_path is None or not file_path.exists():
            QMessageBox.warning(self, "Lỗi", "Không tìm thấy file báo cáo.")
            return
        try:
            if sys.platform == 'win32':
                os.startfile(str(file_path))
            elif sys.platform == 'darwin':
                subprocess.run(['open', str(file_path)])
            else:
                subprocess.run(['xdg-open', str(file_path)])
        except Exception as e:
            QMessageBox.critical(self, "Lỗi", f"Không thể mở file: {str(e)}")

    def _delete_report(self, report_id: int):
        if not self._write_enabled:
            QMessageBox.warning(self, "Đang ở chế độ chỉ xem", "Bấm “Bắt đầu sửa” trước khi xóa báo cáo.")
            return
        if QMessageBox.question(
            self, "Xác nhận xóa", "Xóa báo cáo này?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self._service.delete_report(report_id)
            self._load_reports()
            self.report_changed.emit()
        except Exception as e:
            QMessageBox.critical(self, "Lỗi", f"Không thể xóa báo cáo: {e}")

    def set_write_enabled(self, enabled: bool) -> None:
        """Reports list is read-only; keep API consistent with workspace."""
        self._write_enabled = enabled
        if self._student_id is not None:
            self._update_list()
