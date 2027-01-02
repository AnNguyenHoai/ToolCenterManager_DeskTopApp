# -*- coding: utf-8 -*-
"""
ClassScheduleWidget - the sessions of a class and their status.
"""
import logging
from collections.abc import Generator
from typing import Any, Optional, List

from PySide6.QtCore import Qt, Signal

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QTableWidget, QTableWidgetItem, QHeaderView, QPushButton,
    QMessageBox
)

from centermanager.core.clock import get_clock
from centermanager.models.session import Session, session_title
from centermanager.services.session_service import SessionService
from centermanager.services.class_service import ClassService
from centermanager.services.attendance_service import AttendanceService
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from centermanager.platform.collaboration import CollaborationManager
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.edit_access import can
from centermanager.ui.page_loading import show_change
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.remote_errors import shown_by_main_window

logger = logging.getLogger(__name__)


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

        self._setup_ui()
        self._show_empty()


    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.warning_label = QLabel()
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet(
            "color: #854d0e; background: #fef3c7; padding: 8px; "
            "border-radius: 4px;"
        )
        layout.addWidget(self.warning_label)
        self.warning_label.hide()

        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels([
            "Session", "Date", "Time", "Title", "Session Status", "Actions"
        ])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        # The status ends with the number of unmarked students, so it must not be cut off.
        for column in (0, 4, 5):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        offer_row_actions(self.table, self._row_actions)
        layout.addWidget(self.table)

        # Refresh button
        refresh_btn = QPushButton("🔄 Refresh Schedule")
        refresh_btn.clicked.connect(lambda: show_change(self, self.refresh))
        layout.addWidget(refresh_btn, alignment=Qt.AlignmentFlag.AlignRight)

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
            self._sessions = self._session_service.get_sessions_for_class(self._class_id)
            self._update_table()
        except Exception as e:
            logger.exception("Error loading sessions")
            self._show_empty()

    def set_write_enabled(self, enabled: bool) -> None:
        # WRITE mode alone never authorizes edits within an archived class.
        # The owning class detail page passes False for archived history.
        self._historical_read_only = not enabled

    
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

    def _update_table(self) -> None:
        overdue = self.incomplete_past_sessions(self._sessions)
        if overdue:
            details = ", ".join(
                f"#{session.session_number} ({session.scheduled_date:%d/%m/%Y})"
                for session in overdue[:12]
            )
            if len(overdue) > 12:
                details += f" và {len(overdue) - 12} buổi khác"
            self.warning_label.setText(
                f"⚠ {len(overdue)} buổi đã qua vẫn Scheduled: {details}. "
                "Mở View để kiểm tra và xác nhận Completed khi đã dạy xong. "
                "Các buổi này chưa phát sinh học phí."
            )
            self.warning_label.show()
        else:
            self.warning_label.hide()
        self.table.setRowCount(len(self._sessions))
        if not self._sessions:
            self._show_empty()
            return

        missing_attendance = (
            self._attendance_service.get_missing_attendance_counts(self._class_id)
            if can("AttendanceService.get_missing_attendance_counts") else {}
        )

        for row, sess in enumerate(self._sessions):
            # Session number
            number = QTableWidgetItem(f"#{sess.session_number}")
            number.setData(Qt.ItemDataRole.UserRole, sess.id)
            self.table.setItem(row, 0, number)
            # Date
            self.table.setItem(row, 1, QTableWidgetItem(sess.scheduled_date.strftime("%d/%m/%Y")))
            # Time
            time_str = ""
            if sess.start_time and sess.end_time:
                time_str = f"{sess.start_time.strftime('%H:%M')} - {sess.end_time.strftime('%H:%M')}"
            self.table.setItem(row, 2, QTableWidgetItem(time_str))
            self.table.setItem(row, 3, QTableWidgetItem(session_title(sess)))

            lifecycle = QTableWidgetItem(sess.status)
            if sess in overdue:
                lifecycle.setText("⚠ Scheduled (quá hạn)")
                lifecycle.setToolTip(
                    "Buổi học chưa Completed nên chưa được tính học phí."
                )
            elif sess.id in missing_attendance:
                lifecycle.setText(f"{sess.status} · Thiếu điểm danh: {missing_attendance[sess.id]}")
                lifecycle.setToolTip(
                    f"Còn {missing_attendance[sess.id]} học sinh chưa điểm danh. "
                    "Buổi vẫn được tính học phí. Mở View để điểm danh bù."
                )
            self.table.setItem(row, 4, lifecycle)

            action_widget = QWidget()
            action_layout = QHBoxLayout(action_widget)
            action_layout.setContentsMargins(2, 0, 2, 0)
            action_layout.setSpacing(4)

            view_btn = QPushButton("View")
            view_btn.setFixedWidth(60)
            view_btn.clicked.connect(lambda checked=False, sid=sess.id: self._open_session_detail(sid))
            action_layout.addWidget(view_btn)

            self.table.setCellWidget(row, 5, action_widget)

        self.table.setVisible(True)

    def _show_empty(self, message: str = "No sessions scheduled") -> None:
        self.warning_label.hide()
        self.table.setRowCount(1)
        self.table.setItem(0, 0, QTableWidgetItem(message))
        self.table.setItem(0, 1, QTableWidgetItem(""))
        self.table.setItem(0, 2, QTableWidgetItem(""))
        self.table.setItem(0, 3, QTableWidgetItem(""))
        self.table.setItem(0, 4, QTableWidgetItem(""))
        self.table.setCellWidget(0, 5, None)
        self.table.setVisible(True)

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
                QMessageBox.critical(self, "Error", f"Could not open session: {str(e)}")
        return bool(saved)

    def refresh(self) -> None:
        if self._class_id:
            self._load_sessions()
