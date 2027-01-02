# -*- coding: utf-8 -*-
"""Read-only Student attendance projection using Design System V2 data states."""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from centermanager.models.session import session_title
from centermanager.services.attendance_service import AttendanceService
from centermanager.ui.attendance_labels import ATTENDANCE_LABELS
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.feedback import FeedbackController
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared import DataTable
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions

logger = logging.getLogger(__name__)


class StudentAttendanceWidget(QWidget):
    """Attendance history with canonical loading/empty/error table states."""

    def __init__(
        self,
        attendance_service: AttendanceService,
        parent: Optional[QWidget] = None,
        feedback_controller: Optional[FeedbackController] = None,
    ) -> None:
        super().__init__(parent)
        self._attendance_service = attendance_service
        self._feedback = feedback_controller or FeedbackController(self)
        self._student_id: Optional[int] = None
        self._setup_ui()
        self._show_empty()

    def set_feedback_controller(self, controller: FeedbackController) -> None:
        self._feedback = controller

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, SPACING["md"], 0, 0)
        layout.setSpacing(SPACING["md"])
        self.rate_label = set_role(QLabel("", self), "sectionTitle")
        layout.addWidget(self.rate_label)

        self.data_table = DataTable(
            [
                {"key": "date", "label": "Ngày", "sortable": True},
                {"key": "class", "label": "Lớp", "sortable": True},
                {"key": "session", "label": "Buổi", "sortable": False},
                {"key": "status", "label": "Điểm danh", "sortable": True},
                {"key": "note", "label": "Ghi chú", "sortable": False},
            ],
            page_size=20,
            empty_title="Chưa có buổi nào được điểm danh",
            empty_message="Điểm danh được ghi trong từng buổi học của lớp.",
            sort_local_data=True,
            parent=self,
        )
        offer_row_actions(self.data_table, self._row_actions)
        layout.addWidget(self.data_table, 1)
        # Compatibility alias retained for callers/tests that previously inspected table.
        self.table = self.data_table.table

    def _row_actions(self, row: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        if records is None:
            return []
        shown = self.data_table.row_data(row)
        actions = []
        if records.can_view_session():
            actions.append(RowAction(
                "Xem buổi học", lambda: records.view_session(shown["_session_id"], self), main=True
            ))
        return actions + records.class_action(shown["_class_id"])

    def _show_empty(self) -> None:
        self.data_table.set_data([], 0)
        self.rate_label.setText("Tỷ lệ có mặt: —")

    def set_student(self, student_id: int) -> None:
        self._student_id = student_id
        self._load_data()

    def _load_data(self) -> None:
        if self._student_id is None:
            self._show_empty()
            return
        self.data_table.set_loading(True)
        try:
            attendances = self._attendance_service.get_attendance_for_student(self._student_id)
            rows = []
            for attendance in attendances:
                session = attendance.session
                class_name = session.class_.name if session.class_ else "—"
                rows.append(
                    {
                        "_id": attendance.id,
                        "date": session.scheduled_date.strftime("%d/%m/%Y"),
                        "class": class_name,
                        "session": f"{session.session_number} · {session_title(session)}",
                        "status": ATTENDANCE_LABELS.get(attendance.status, attendance.status),
                        "note": attendance.teacher_note or "",
                        "_tones": {"status": "state_danger"}
                        if attendance.status in ("Absent", "Excused") else {},
                        "_sort": {
                            "date": session.scheduled_date,
                            "class": session.class_.name if session.class_ else None,
                        },
                        "_session_id": session.id,
                        "_class_id": session.class_id,
                    }
                )
            self.data_table.set_data(rows, len(rows))
            if rows:
                rate = self._attendance_service.get_attendance_rate_for_student(self._student_id)
                self.rate_label.setText(f"Tỷ lệ có mặt: {rate:.1f}%")
            else:
                self.rate_label.setText("Tỷ lệ có mặt: —")
            logger.info("Loaded %s attendance records for student %s", len(rows), self._student_id)
        except Exception as exc:
            logger.exception("Failed to load student attendance")
            self.rate_label.setText("Chưa tải được điểm danh")
            self.data_table.set_error(
                "Chưa tải được điểm danh của học sinh.",
                title="Chưa tải được",
                retry_callback=self._load_data,
            )
            self._feedback.system_error(
                exc,
                message="Chưa tải được điểm danh của học sinh.",
                retry_action_id="student-attendance-refresh",
                key="student-attendance-load",
            )

    def refresh(self) -> None:
        self._load_data()

    def set_write_enabled(self, _enabled: bool) -> None:
        """Attendance is intentionally read-only from the Student workspace."""
        return
