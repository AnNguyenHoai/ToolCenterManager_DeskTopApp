# -*- coding: utf-8 -*-
"""The sessions behind one row of the monthly attendance report, to look at (FEAT-018)."""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QVBoxLayout, QWidget

from centermanager.models.attendance import AttendanceStatus
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared import DataTable, TableDensity
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions

_STATUS_LABELS = {
    AttendanceStatus.PRESENT.value: "Có mặt",
    AttendanceStatus.LATE.value: "Đi muộn",
    AttendanceStatus.ABSENT.value: "Vắng",
    AttendanceStatus.EXCUSED.value: "Vắng có phép",
    None: "Chưa nhập",
}


class StudentMonthSessionsDialog(QDialog):
    def __init__(self, title: str, sessions: list[dict], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"], SPACING["lg"], SPACING["lg"])
        self.data_table = DataTable(
            [
                {"key": "date", "label": "Ngày", "sortable": True},
                {"key": "session", "label": "Buổi", "sortable": True},
                {"key": "status", "label": "Điểm danh", "sortable": True},
            ],
            density=TableDensity.COMPACT, empty_title="Không còn buổi nào", empty_message="",
            sort_local_data=True, parent=self,
        )
        offer_row_actions(self.data_table, self._row_actions)
        self.data_table.set_data([{
            "_id": item["session_id"],
            "date": f"{item['date']:%d/%m/%Y}",
            "session": f"#{item['session_number']} · {item['title']}",
            "status": _STATUS_LABELS[item["status"]],
            "_sort": {"date": item["date"], "session": item["session_number"]},
        } for item in sessions], len(sessions))
        layout.addWidget(self.data_table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _row_actions(self, row: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        if records is None or not records.can_view_session():
            return []
        session_id = self.data_table.row_data(row)["_id"]
        return [
            RowAction("Xem buổi học", lambda: records.view_session(session_id, self), main=True)
        ]


__all__ = ["StudentMonthSessionsDialog"]
