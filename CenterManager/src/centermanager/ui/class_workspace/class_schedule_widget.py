# -*- coding: utf-8 -*-
"""
ClassScheduleWidget - the sessions of a class and their status.
"""
import logging
from collections.abc import Generator
from datetime import date
from typing import Any, Optional, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QHBoxLayout, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.models.session import Session, session_title
from centermanager.services.session_service import SessionService
from centermanager.services.class_service import ClassService
from centermanager.services.attendance_service import AttendanceService
from centermanager.ui.session.session_attendance_widget import SAVE_METHOD
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from centermanager.platform.collaboration import CollaborationManager
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.page import NoticeStrip
from centermanager.ui.design_system.tokens import COLORS, SPACING
from centermanager.ui.edit_access import can, holds
from centermanager.ui.shared.column_widths import dress_table
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.words import SHORT_WEEKDAYS, WEEKDAYS, state_text

logger = logging.getLogger(__name__)

_COLUMNS = ["Buổi", "Ngày", "Giờ", "Tiêu đề", "Điểm danh", "Trạng thái", ""]
_STATE_COLORS = {
    "Completed": "state_success", "Cancelled": "state_danger", "Postponed": "state_warning",
}


class ClassScheduleWidget(QWidget):
    session_updated = Signal()

    def __init__(
        self,
        session_service: SessionService,
        class_service: ClassService,
        attendance_service: AttendanceService,
        collaboration_manager: CollaborationManager,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._session_service = session_service
        self._class_service = class_service
        self._attendance_service = attendance_service
        self._collaboration_manager = collaboration_manager

        self._historical_read_only = False
        self._class_id: Optional[int] = None
        self._sessions: List[Session] = []
        self._shown: List[Session] = []
        self._due_buttons: List[QPushButton] = []

        self._setup_ui()
        self._show_empty()


    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["sm"])

        self.warning_strip = NoticeStrip(parent=self)
        self.warning_label = self.warning_strip.label
        layout.addWidget(self.warning_strip)
        self.warning_strip.hide()

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        dress_table(self.table)
        offer_row_actions(self.table, self._row_actions)
        layout.addWidget(self.table)

    def set_class(self, class_id: int) -> None:
        self._class_id = class_id
        self._load_sessions()

    def _load_sessions(self) -> None:
        if self._class_id is None:
            self._show_empty()
            return
        if not can("SessionService.get_sessions_for_class"):
            self._show_empty("Tài khoản của bạn không có quyền xem buổi học")
            return

        try:
            self._sessions = []
            self._sessions = self._session_service.get_sessions_for_class(self._class_id)
            self._update_table()
        except Exception as e:
            logger.exception("Error loading sessions")
            self._show_empty()

    def set_write_enabled(self, enabled: bool) -> None:
        # WRITE mode alone never authorizes edits within an archived class.
        # The owning class detail page passes False for archived history.
        self._historical_read_only = not enabled
        self._name_due_buttons()

    def _name_due_buttons(self) -> None:
        """A lesson that is due asks for its attendance, if the user may mark it."""
        marks = (
            not self._historical_read_only and can(SAVE_METHOD)
            and holds(Capability.ATTENDANCE_CREATE.value)
        )
        for button in self._due_buttons:
            button.setText("Điểm danh" if marks else "Mở")
            set_role(button, "primary" if marks else "link")

    @staticmethod
    def incomplete_past_sessions(sessions, today=None):
        """Pure read-only alert projection. Postponed/Cancelled are intentional."""
        today = today or get_clock().today()
        return sorted(
            (
                session for session in sessions
                if session.status == "Scheduled"
                and session.scheduled_date < today
            ),
            key=lambda session: (session.scheduled_date, session.session_number),
        )

    def schedule_text(self) -> str:
        """The days and the time of the lessons to come, or of the last ones."""
        planned = [item for item in self._sessions if item.status == "Scheduled"]
        lessons = (planned or [item for item in self._sessions if item.status == "Completed"])[-8:]
        if not lessons:
            return "Chưa có buổi học"
        days = sorted({item.scheduled_date.weekday() for item in lessons})
        hours = {
            f"{item.start_time:%H:%M}–{item.end_time:%H:%M}"
            for item in lessons if item.start_time and item.end_time
        }
        text = ", ".join(WEEKDAYS[day] for day in days)
        return f"{text} · {hours.pop()}" if len(hours) == 1 else text

    def taught_count(self) -> int:
        return sum(item.status == "Completed" for item in self._sessions)

    @staticmethod
    def _day_text(day: date, today: date) -> str:
        if day == today:
            return f"Hôm nay, {day:%d/%m/%Y}"
        return f"{SHORT_WEEKDAYS[day.weekday()]}, {day:%d/%m/%Y}"

    def _update_table(self) -> None:
        overdue = self.incomplete_past_sessions(self._sessions)
        if overdue:
            details = ", ".join(
                f"{session.session_number} ({session.scheduled_date:%d/%m/%Y})"
                for session in overdue[:12]
            )
            if len(overdue) > 12:
                details += f" và {len(overdue) - 12} buổi khác"
            self.warning_strip.say(
                f"{len(overdue)} buổi đã qua chưa hoàn thành: {details}. "
                "Mở buổi để điểm danh và hoàn thành khi đã dạy xong. "
                "Các buổi này chưa phát sinh học phí."
            )
        else:
            self.warning_strip.hide()
        self._due_buttons = []
        self._shown = sorted(
            self._sessions, key=lambda item: (item.scheduled_date, item.session_number),
            reverse=True,
        )
        self.table.clearSpans()
        self.table.setRowCount(len(self._shown))
        if not self._shown:
            self._show_empty()
            return

        missing_attendance = (
            self._attendance_service.get_missing_attendance_counts(self._class_id)
            if can("AttendanceService.get_missing_attendance_counts") else None
        )
        today = get_clock().today()

        for row, sess in enumerate(self._shown):
            is_due = sess.status == "Scheduled" and sess.scheduled_date <= today
            hours = ""
            if sess.start_time and sess.end_time:
                hours = f"{sess.start_time:%H:%M}–{sess.end_time:%H:%M}"
            number = QTableWidgetItem(str(sess.session_number))
            number.setData(Qt.ItemDataRole.UserRole, sess.id)
            title = QTableWidgetItem(session_title(sess))
            title.setToolTip(title.text())

            attendance, state = QTableWidgetItem(), QTableWidgetItem(state_text(sess.status))
            state.setForeground(QColor(COLORS[_STATE_COLORS.get(sess.status, "text_secondary")]))
            if is_due:
                state.setText("Chờ điểm danh")
                state.setToolTip("Buổi học chưa hoàn thành nên chưa được tính học phí.")
                state.setForeground(QColor(COLORS["action_primary_hover"]))
            elif missing_attendance is not None and sess.status == "Completed":
                missing = missing_attendance.get(sess.id)
                attendance.setText(f"Thiếu {missing} em" if missing else "Đủ")
                if missing:
                    attendance.setForeground(QColor(COLORS["state_warning"]))
                    attendance.setToolTip(
                        f"Còn {missing} học sinh chưa điểm danh. "
                        "Buổi vẫn được tính học phí. Mở buổi để điểm danh bù."
                    )
            cells = (
                number, QTableWidgetItem(self._day_text(sess.scheduled_date, today)),
                QTableWidgetItem(hours), title, attendance, state,
            )
            strong = QFont(self.table.font())
            strong.setWeight(QFont.Weight.DemiBold)
            for column, cell in enumerate(cells):
                if column == 0 or is_due:
                    cell.setFont(strong)
                self.table.setItem(row, column, cell)

            button = set_role(QPushButton("Mở"), "link")
            button.setAccessibleName(f"Mở buổi {sess.session_number}")
            button.clicked.connect(lambda checked=False, sid=sess.id: self._open_session_detail(sid))
            if is_due:
                self._due_buttons.append(button)
            # Centred in its cell, lower than the row, so that the lines stay visible.
            frame = QWidget()
            inside = QHBoxLayout(frame)
            inside.setContentsMargins(SPACING["sm"], 0, SPACING["sm"], 0)
            inside.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.table.setCellWidget(row, len(_COLUMNS) - 1, frame)
        self._name_due_buttons()

    def _show_empty(self, message: str = "Chưa có buổi học nào") -> None:
        self.warning_strip.hide()
        self._due_buttons = []
        self.table.setRowCount(1)
        self.table.setItem(0, 0, QTableWidgetItem(message))
        for column in range(1, len(_COLUMNS) - 1):
            self.table.setItem(0, column, QTableWidgetItem(""))
        self.table.setCellWidget(0, len(_COLUMNS) - 1, None)
        self.table.setSpan(0, 0, 1, len(_COLUMNS))

    def _row_actions(self, row: int) -> list[RowAction]:
        session_id = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        if session_id is None:  # The row says why there are no sessions.
            return []
        return [RowAction("Xem buổi học", lambda: self._open_session_detail(session_id), main=True)]

    @in_background()
    def _open_session_detail(self, session_id: int) -> None:
        if (yield from self.show_session(session_id, editable=not self._historical_read_only)):
            # The page of the class reads this list again together with the rest.
            self.session_updated.emit()

    def show_session(self, session_id: int, *, editable: bool) -> Generator[Any, Any, bool]:
        """Open the window of a session; True if something was saved in it.

        Steps of a handler ``in_background``: ``yield from`` them.
        """
        saved = []
        try:
            dialog = yield opening(
                lambda: SessionDetailDialog(
                    self._session_service,
                    self._class_service,
                    self._attendance_service,
                    session_id,
                    # The live right to write; an archived class has none.
                    write_guard=self._collaboration_manager.ensure_write if editable else None,
                    parent=self,
                ),
                lambda: SessionDetailDialog.reads(
                    self._session_service, self._attendance_service, session_id
                ),
                title="Buổi học", size=(920, 640),
            )
            if not dialog.is_loaded():  # The dialog has said why.
                return False
            dialog.session_updated.connect(lambda: saved.append(True))
            dialog.exec()
        except Exception as e:
            logger.exception("Error opening session %s", session_id)
            if not shown_by_main_window(e):
                QMessageBox.critical(self, "Chưa mở được", f"Chưa mở được buổi học: {e}")
        return bool(saved)

    def refresh(self) -> None:
        if self._class_id:
            self._load_sessions()
