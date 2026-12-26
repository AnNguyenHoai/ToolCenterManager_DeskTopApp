# -*- coding: utf-8 -*-
"""
Dialog for adding/editing a session.
"""
import logging
from datetime import date, time
from typing import Optional

from PySide6.QtCore import Qt, QDate, QTime
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QLineEdit, QDateEdit,
    QTimeEdit, QComboBox, QPushButton, QHBoxLayout,
    QMessageBox, QPlainTextEdit, QWidget
)

from centermanager.core.based_on import based_on
from centermanager.models.session import Session, SessionStatus
from centermanager.services.session_service import SessionService, SessionValidationError
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine

logger = logging.getLogger(__name__)

_DEFAULT_START, _DEFAULT_END = QTime(8, 0), QTime(9, 0)


class SessionDialog(QDialog):
    def __init__(
        self,
        session_service: SessionService,
        class_id: int,
        session_id: Optional[int] = None,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._service = session_service
        self._class_id = class_id
        self._session_id = session_id
        self._is_edit = session_id is not None
        self._session: Optional[Session] = None

        self.setWindowTitle("Edit Session" if self._is_edit else "Add Session")
        self.setMinimumWidth(450)
        self.setModal(True)

        self._setup_ui()
        if self._is_edit:
            self._load_session()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(8)

        # Title
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Session title")
        form.addRow("Title *", self.title_edit)

        # Lesson Topic
        self.topic_edit = QLineEdit()
        self.topic_edit.setPlaceholderText("Lesson topic (optional)")
        form.addRow("Lesson Topic", self.topic_edit)

        # Scheduled Date
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd/MM/yyyy")
        self.date_edit.setDate(QDate.currentDate())
        form.addRow("Scheduled Date *", self.date_edit)

        # Start Time
        self.start_time_edit = QTimeEdit()
        self.start_time_edit.setDisplayFormat("HH:mm")
        self.start_time_edit.setTime(_DEFAULT_START)
        form.addRow("Start Time", self.start_time_edit)

        # End Time
        self.end_time_edit = QTimeEdit()
        self.end_time_edit.setDisplayFormat("HH:mm")
        self.end_time_edit.setTime(_DEFAULT_END)
        form.addRow("End Time", self.end_time_edit)

        # Actual Date (optional)
        self.actual_date_edit = QDateEdit()
        self.actual_date_edit.setCalendarPopup(True)
        self.actual_date_edit.setDisplayFormat("dd/MM/yyyy")
        self.actual_date_edit.setDate(QDate.currentDate())
        self.actual_date_edit.setSpecialValueText("")
        form.addRow("Actual Date", self.actual_date_edit)

        # Status
        self.status_combo = QComboBox()
        for s in SessionStatus.choices():
            self.status_combo.addItem(s)
        form.addRow("Status", self.status_combo)

        # Note
        self.note_edit = QPlainTextEdit()
        self.note_edit.setPlaceholderText("Optional note")
        self.note_edit.setMaximumHeight(80)
        form.addRow("Note", self.note_edit)

        layout.addLayout(form)

        self.unsaved_line = UnsavedLine(self, reload=self._reload)
        layout.addWidget(self.unsaved_line)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        self.save_btn = QPushButton("Save")
        self.save_btn.setFixedWidth(100)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setFixedWidth(100)
        btn_layout.addWidget(self.save_btn)
        btn_layout.addWidget(self.cancel_btn)
        layout.addLayout(btn_layout)

        self.save_btn.clicked.connect(self._save)
        self.cancel_btn.clicked.connect(self.reject)

    def _load_session(self) -> None:
        try:
            self._reload()
        except Exception as e:
            logger.exception("Error loading session")
            if shown_by_main_window(e):
                close_unloaded(self)
                return
            QMessageBox.critical(self, "Error", "Could not load session data.")
            self.reject()

    def _reload(self) -> None:
        self._show_session(self._service.get_session(self._session_id))

    def _show_session(self, session: Session) -> None:
        self._session = session
        self.title_edit.setText(session.title)
        self.topic_edit.setText(session.lesson_topic or "")
        qdate = QDate(session.scheduled_date.year, session.scheduled_date.month, session.scheduled_date.day)
        self.date_edit.setDate(qdate)
        start, end = session.start_time, session.end_time
        self.start_time_edit.setTime(QTime(start.hour, start.minute) if start else _DEFAULT_START)
        self.end_time_edit.setTime(QTime(end.hour, end.minute) if end else _DEFAULT_END)
        if session.actual_date:
            qdate2 = QDate(session.actual_date.year, session.actual_date.month, session.actual_date.day)
            self.actual_date_edit.setDate(qdate2)
        else:
            self.actual_date_edit.setDate(QDate(2000, 1, 1))
        self.status_combo.setCurrentIndex(max(self.status_combo.findText(session.status), 0))
        cancelled = session.status == SessionStatus.CANCELLED.value
        self.status_combo.setEnabled(not cancelled)
        self.status_combo.setToolTip(
            "Buổi đã hủy không mở lại được. Muốn dạy lại, hãy tạo buổi mới." if cancelled else ""
        )
        self.note_edit.setPlainText(session.note or "")

    def _confirm_cancellation(self, status: str) -> bool:
        if status != SessionStatus.CANCELLED.value or status == self._session.status:
            return True
        return QMessageBox.question(
            self,
            "Hủy buổi học",
            "Hủy buổi này? Buổi đã hủy không mở lại được; muốn dạy lại thì tạo buổi mới.\n\n"
            "Buổi hủy không tính học phí. Các ghi danh đang học được cộng thêm một buổi ở cuối.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    def _save(self) -> None:
        self.unsaved_line.clear()
        title = self.title_edit.text().strip()
        topic = self.topic_edit.text().strip() or None
        scheduled_date = self.date_edit.date().toPython()
        start_time = self.start_time_edit.time().toPython()
        end_time = self.end_time_edit.time().toPython()
        actual_date = self.actual_date_edit.date().toPython() if self.actual_date_edit.date().isValid() else None
        status = self.status_combo.currentText()
        note = self.note_edit.toPlainText().strip() or None

        if not title:
            QMessageBox.warning(self, "Validation Error", "Title is required.")
            return
        if scheduled_date is None:
            QMessageBox.warning(self, "Validation Error", "Scheduled date is required.")
            return
        if start_time and end_time and start_time >= end_time:
            QMessageBox.warning(self, "Validation Error", "Start time must be before end time.")
            return

        if self._is_edit and not self._confirm_cancellation(status):
            return

        try:
            if self._is_edit:
                with based_on(self._session):
                    self._service.update_session(
                        session_id=self._session_id,
                        title=title,
                        lesson_topic=topic,
                        scheduled_date=scheduled_date,
                        start_time=start_time,
                        end_time=end_time,
                        actual_date=actual_date,
                        status=status,
                        note=note,
                    )
            else:
                self._service.create_session(
                    class_id=self._class_id,
                    title=title,
                    lesson_topic=topic,
                    scheduled_date=scheduled_date,
                    start_time=start_time,
                    end_time=end_time,
                    actual_date=actual_date,
                    status=status,
                    note=note,
                )
            self.accept()
        except SessionValidationError as e:
            QMessageBox.warning(self, "Validation Error", str(e))
        except Exception as e:
            logger.exception("Error saving session")
            if not self.unsaved_line.explain(e):
                QMessageBox.critical(self, "Error", f"An unexpected error occurred: {str(e)}")