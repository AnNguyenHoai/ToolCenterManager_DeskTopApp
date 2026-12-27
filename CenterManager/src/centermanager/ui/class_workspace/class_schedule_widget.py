# -*- coding: utf-8 -*-
"""
ClassScheduleWidget - display weekly schedule with assessment view.
"""
import logging
from typing import Optional, List

from PySide6.QtCore import Qt, Signal, QUrl
from PySide6.QtGui import QDesktopServices

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame,
    QTableWidget, QTableWidgetItem, QHeaderView, QPushButton,
    QMessageBox
)

from centermanager.core.clock import get_clock
from centermanager.models.session import Session
from centermanager.services.session_service import SessionService
from centermanager.services.session_note_service import SessionNoteService
from centermanager.services.student_highlight_service import StudentHighlightService
from centermanager.services.student_service import StudentService
from centermanager.services.class_service import ClassService
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.session_report_service import SessionReportService
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.notification import NotificationService
from centermanager.ui.edit_access import can, restrict, server_mode
from centermanager.ui.file_transfer import FileTransfer
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.remote_errors import shown_by_main_window

logger = logging.getLogger(__name__)


class ClassScheduleWidget(QWidget):
    session_updated = Signal()

    def __init__(
        self,
        session_service: SessionService,
        note_service: SessionNoteService,
        highlight_service: StudentHighlightService,
        student_service: StudentService,
        class_service: ClassService,
        attendance_service: AttendanceService,
        collaboration_manager: CollaborationManager,
        notification_service: NotificationService,
        parent: Optional[QWidget] = None,
        *,
        session_report_service: Optional[SessionReportService],
    ) -> None:
        super().__init__(parent)
        self._session_service = session_service
        self._note_service = note_service
        self._highlight_service = highlight_service
        self._student_service = student_service
        self._class_service = class_service
        self._attendance_service = attendance_service
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._session_report_service = session_report_service

        self._historical_read_only = False
        self._class_id: Optional[int] = None
        self._sessions: List[Session] = []

        self._setup_ui()
        self._show_empty()


    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # Lifecycle status must not be confused with teaching assessment.
        self.warning_label = QLabel()
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet(
            "color: #854d0e; background: #fef3c7; padding: 8px; "
            "border-radius: 4px;"
        )
        layout.addWidget(self.warning_label)
        self.warning_label.hide()

        self.table = QTableWidget()
        self.table.setColumnCount(7)
        self.table.setHorizontalHeaderLabels([
            "Session", "Date", "Time", "Topic", "Assessment",
            "Session Status", "Actions"
        ])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        # The status ends with the number of unmarked students, so it must not be cut off.
        for column in (0, 5, 6):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        offer_row_actions(self.table, self._row_actions)
        self.transfer = FileTransfer(self, title="Export PDF")
        layout.addWidget(self.transfer)
        layout.addWidget(self.table)

        # Refresh button
        refresh_btn = QPushButton("🔄 Refresh Schedule")
        refresh_btn.clicked.connect(self.refresh)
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

        session_ids = [sess.id for sess in self._sessions]
        notes = self._note_service.get_notes_for_sessions(session_ids)
        highlights = self._highlight_service.get_highlights_for_sessions(session_ids)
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
            # Topic
            self.table.setItem(row, 3, QTableWidgetItem(sess.lesson_topic or sess.title))

            # Assessment status: check if note exists
            note = notes.get(sess.id)
            has_highlights = bool(highlights[sess.id])
            status_text = "✅ Has assessment" if note else "❌ No assessment"
            if note and has_highlights:
                status_text = "✅ Complete"
            elif note:
                status_text = "📝 Note only"
            elif has_highlights:
                status_text = "⭐ Highlights only"
            self.table.setItem(row, 4, QTableWidgetItem(status_text))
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
            self.table.setItem(row, 5, lifecycle)

            # Actions: View + manual parent-group PDF export.
            action_widget = QWidget()
            action_layout = QHBoxLayout(action_widget)
            action_layout.setContentsMargins(2, 0, 2, 0)
            action_layout.setSpacing(4)

            view_btn = QPushButton("View")
            view_btn.setFixedWidth(60)
            view_btn.clicked.connect(lambda checked=False, sid=sess.id: self._open_session_detail(sid))
            action_layout.addWidget(view_btn)

            export_btn = QPushButton("Export PDF")
            export_btn.setFixedWidth(95)
            restrict(export_btn, "SessionReportService.get_session_report_data")
            export_btn.clicked.connect(lambda checked=False, sid=sess.id: self._export_session_pdf(sid))
            action_layout.addWidget(export_btn)

            self.table.setCellWidget(row, 6, action_widget)

        self.table.setVisible(True)

    def _show_empty(self, message: str = "No sessions scheduled") -> None:
        self.warning_label.hide()
        self.table.setRowCount(1)
        self.table.setItem(0, 0, QTableWidgetItem(message))
        self.table.setItem(0, 1, QTableWidgetItem(""))
        self.table.setItem(0, 2, QTableWidgetItem(""))
        self.table.setItem(0, 3, QTableWidgetItem(""))
        self.table.setItem(0, 4, QTableWidgetItem(""))
        self.table.setItem(0, 5, QTableWidgetItem(""))
        self.table.setCellWidget(0, 6, None)
        self.table.setVisible(True)

    def _export_session_pdf(self, session_id: int) -> None:
        """Manual export is read-only and is therefore available outside WRITE mode."""
        if server_mode():
            lesson = next(item for item in self._sessions if item.id == session_id)
            self.transfer.export(
                "Lưu báo cáo buổi học",
                f"Buoi_{lesson.session_number}_{lesson.title or lesson.lesson_topic or ''}.pdf",
                lambda path: self._session_report_service.write_report(session_id, path),
            )
            return
        try:
            output_path = self._session_report_service.generate_session_report(session_id)
            self._notification_service.notify(
                "Session PDF generated successfully.",
                "success",
            )
            self._show_export_success_dialog(output_path)
            logger.info("Manual session PDF export completed: session_id=%s path=%s", session_id, output_path)
        except Exception as e:
            logger.exception("Could not export session PDF for session %s", session_id)
            QMessageBox.critical(self, "Export PDF Error", f"Could not generate session PDF: {str(e)}")

    def _show_export_success_dialog(self, output_path) -> None:
        """Let the user immediately open the exact folder containing latest.pdf."""
        message = QMessageBox(self)
        message.setIcon(QMessageBox.Icon.Information)
        message.setWindowTitle("Export PDF Complete")
        message.setText("Session PDF generated successfully.")
        message.setInformativeText(
            f"File: {output_path.name}\nLocation: {output_path.parent}"
        )

        open_folder_button = message.addButton(
            "Open Save Location",
            QMessageBox.ButtonRole.ActionRole,
        )
        message.addButton(QMessageBox.StandardButton.Close)
        message.exec()

        if message.clickedButton() is open_folder_button:
            opened = QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(output_path.parent))
            )
            if not opened:
                QMessageBox.warning(
                    self,
                    "Open Save Location",
                    f"Could not open the folder automatically:\n{output_path.parent}",
                )

    def _row_actions(self, row: int) -> list[RowAction]:
        session_id = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        if session_id is None:  # The row says why there are no sessions.
            return []
        return [RowAction("Xem buổi học", lambda: self._open_session_detail(session_id), main=True)]

    def open_session(self, session_id: int) -> None:
        self._open_session_detail(session_id)

    def _open_session_detail(self, session_id: int) -> None:
        logger.info(f"Opening session detail for session {session_id}")
        try:
            dialog = SessionDetailDialog(
                self._session_service,
                self._note_service,
                self._highlight_service,
                self._student_service,
                self._class_service,
                self._attendance_service,
                session_id,
                parent=self
            )
            if not dialog.is_loaded():  # The dialog has said why.
                return
            if self._historical_read_only:
                dialog.set_historical_read_only(True)
            # Attendance mutations use the same live collaboration authority as
            # the owning Class workspace. Missing/invalid WRITE authority fails closed.
            dialog.attendance_widget.set_write_guard(
                self._collaboration_manager.ensure_write,
                self._notification_service,
            )
            # Completion banner is created before the parent supplies the live
            # WRITE guard. Refresh once after binding, and update this list even
            # if the dialog is subsequently closed with X/Esc.
            dialog.refresh_completion_controls()
            dialog.session_updated.connect(self._load_sessions)
            dialog.session_updated.connect(lambda: self.session_updated.emit())
            if dialog.exec() == SessionDetailDialog.DialogCode.Accepted:
                self._load_sessions()
                self.session_updated.emit()
        except Exception as e:
            logger.exception(f"Error opening session detail: {e}")
            if not shown_by_main_window(e):
                QMessageBox.critical(self, "Error", f"Could not open session: {str(e)}")

    def refresh(self) -> None:
        if self._class_id:
            self._load_sessions()
