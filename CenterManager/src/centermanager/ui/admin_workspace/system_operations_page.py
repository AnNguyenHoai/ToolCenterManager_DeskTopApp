# -*- coding: utf-8 -*-
import re

from PySide6.QtWidgets import (
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from centermanager.ui.design_system.page import HeadBar
from centermanager.ui.admin_workspace.data_management_panel import DataManagementPanel
from centermanager.ui.design_system.tokens import SPACING


_COMPONENTS = {
    "Database": "Cơ sở dữ liệu", "Runtime": "Thư mục dữ liệu", "Collaboration": "Làm việc chung",
    "Git Sync": "Đồng bộ Git", "Storage": "Ổ đĩa",
}
_STATES = {"HEALTHY": "Tốt", "WARNING": "Cần xem", "ERROR": "Lỗi", "UNKNOWN": "Chưa rõ"}
_SUMMARIES = (
    (r"SQLite available \(([\d,]+) bytes\)", r"Dùng được (\1 byte)"),
    (r"Missing: (.*)", r"Thiếu: \1"),
    (r"Runtime structure is available", "Đủ thư mục"),
    (r"Manager not available|Not available", "Không dùng"),
    (r"Mode: (.*)", r"Chế độ: \1"),
    (r"Diagnostics unavailable|Status unavailable", "Chưa đọc được"),
    (r"Free space: ([\d,]+) bytes", r"Còn trống: \1 byte"),
    (r"Unable to inspect storage", "Chưa đọc được"),
)


def health_text(summary: str) -> str:
    """The sentence of ``SystemOperationsService`` in Vietnamese; any other text as it is."""
    for pattern, words in _SUMMARIES:
        found = re.fullmatch(pattern, str(summary))
        if found:
            return found.expand(words)
    return str(summary)


class SystemOperationsPage(QWidget):
    def __init__(
        self,
        service,
        data_reset_service=None,
        notification_service=None,
        parent=None,
    ):
        super().__init__(parent)
        self._service = service
        self._snapshot = None
        self._data_reset_service = data_reset_service
        self._notification_service = notification_service
        self.data_management_panel = None
        self._setup()
        self.refresh()

    def _setup(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["md"])

        self.head_bar = HeadBar()
        self.head_bar.more.add("Kiểm tra lại", self.refresh)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Thành phần", "Tình trạng", "Tóm tắt"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.itemSelectionChanged.connect(self._show_details)
        layout.addWidget(self.table, 1)

        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("Chọn một dòng để xem chi tiết")
        self.details.setMaximumHeight(160)
        layout.addWidget(self.details)

        if self._data_reset_service is not None:
            self.data_management_panel = DataManagementPanel(
                self._data_reset_service,
                self._notification_service,
                self,
            )
            layout.addWidget(self.data_management_panel)

    def refresh(self):
        self._snapshot = self._service.snapshot()
        comps = self._snapshot["components"]
        self.table.setRowCount(len(comps))
        bad = 0
        for row, component in enumerate(comps):
            self.table.setItem(row, 0, QTableWidgetItem(_COMPONENTS.get(component["name"], component["name"])))
            self.table.setItem(row, 1, QTableWidgetItem(_STATES.get(component["status"], component["status"])))
            self.table.setItem(row, 2, QTableWidgetItem(health_text(component["summary"])))
            if component["status"] in ("ERROR", "WARNING"):
                bad += 1
        stamp = self._snapshot["generated_at"].strftime("%d/%m/%Y %H:%M:%S")
        overall = (
            "HEALTHY"
            if not bad
            else (
                "WARNING"
                if all(c["status"] != "ERROR" for c in comps)
                else "ERROR"
            )
        )
        self.summary.setText(
            f"Tình trạng chung: <b>{_STATES[overall]}</b> · Kiểm tra lúc: {stamp} · {len(comps)} thành phần"
        )
        self.details.clear()

    def set_write_enabled(self, enabled: bool) -> None:
        if self.data_management_panel is not None:
            self.data_management_panel.set_write_enabled(enabled)

    def _show_details(self):
        rows = self.table.selectionModel().selectedRows()
        if rows and self._snapshot:
            self.details.setPlainText(
                self._snapshot["components"][rows[0].row()]["details"]
            )
