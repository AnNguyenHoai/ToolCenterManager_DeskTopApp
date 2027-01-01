# -*- coding: utf-8 -*-
"""
SessionAttendanceWidget - Attendance management for a specific session.
"""
import logging
from typing import Optional, List, Dict, Callable, Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QComboBox,
    QLineEdit, QMessageBox, QFrame, QSizePolicy
)

from centermanager.core.based_on import based_on
from centermanager.models.attendance import Attendance, AttendanceStatus
from centermanager.models.student import Student
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.class_service import ClassService
from centermanager.ui.contract_renewal_dialog import ContractRenewalDialog, may_renew
from centermanager.ui.design_system.tokens import COLORS, SPACING
from centermanager.ui.edit_access import can, restrict
from centermanager.ui.save_errors import save_error_text
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine

logger = logging.getLogger(__name__)

_SAVE = "AttendanceService.save_session_attendance"


class SessionAttendanceWidget(QWidget):
    attendance_changed = Signal()
    UNMARKED_STATUS = "Not Marked"

    def __init__(
        self,
        attendance_service: AttendanceService,
        class_service: ClassService,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._attendance_service = attendance_service
        # Kept for constructor compatibility with the existing Session composition.
        self._class_service = class_service
        self._session_id: Optional[int] = None
        self._class_id: Optional[int] = None
        self._students: List[Student] = []
        # The saved rows that the sheet shows.
        self._attendances: List[Attendance] = []
        self._status_combos: Dict[int, QComboBox] = {}
        self._time_edits: Dict[int, QLineEdit] = {}
        self._note_edits: Dict[int, QLineEdit] = {}
        self._loaded: List[tuple] = []  # what the rows showed after they were read
        self._write_guard: Optional[Callable[[], bool]] = None
        self._notification_service: Optional[Any] = None
        self._session_lifecycle_allows_write = False

        self._setup_ui()
        self._apply_write_state()
        self._show_empty()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING['sm'])

        # Toolbar
        toolbar = QWidget()
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.setSpacing(SPACING['sm'])

        self.mark_all_btn = QPushButton("Mark All Present")
        self.mark_all_btn.setFixedHeight(32)
        self.mark_all_btn.clicked.connect(self._mark_all_present)
        toolbar_layout.addWidget(self.mark_all_btn)

        toolbar_layout.addStretch()

        self.save_btn = QPushButton("Save Attendance")
        self.save_btn.setFixedHeight(32)
        self.save_btn.setStyleSheet(f"""
            QPushButton {{
                background: {COLORS['primary']};
                color: white;
                border: none;
                border-radius: 4px;
                padding: 4px 16px;
                font-weight: 500;
            }}
            QPushButton:hover {{
                background: {COLORS['primary_dark']};
            }}
        """)
        self.save_btn.clicked.connect(self._save_attendance)
        toolbar_layout.addWidget(self.save_btn)

        layout.addWidget(toolbar)

        self.unsaved_line = UnsavedLine(self, reload=self._reload)
        layout.addWidget(self.unsaved_line)

        # Table
        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["Student", "Status", "Arrival Time", "Teacher Note"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(40)
        layout.addWidget(self.table)

        # Who belongs to the class but not to this session
        self.outside_warning = self._outside_line(
            f"padding: 6px; background: {COLORS['warning_bg']}; "
            f"color: {COLORS['text_primary']}; border-radius: 4px;"
        )
        self.outside_note = self._outside_line(f"color: {COLORS['text_secondary']};")
        layout.addWidget(self.outside_warning)
        self._ran_out: List[int] = []  # students that a renewal would bring in
        self.renew_btn = QPushButton("Gia hạn hợp đồng…")
        self.renew_btn.setVisible(False)
        self.renew_btn.clicked.connect(self._renew)
        layout.addWidget(self.renew_btn, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.outside_note)

        # Summary
        self.summary_label = QLabel()
        self.summary_label.setStyleSheet("padding: 4px; background: #f5f5f5; border-radius: 4px;")
        layout.addWidget(self.summary_label)

        # Spacer
        layout.addStretch()

    @staticmethod
    def _outside_line(style: str) -> QLabel:
        label = QLabel()
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setStyleSheet(style)
        label.setVisible(False)
        return label

    def _show_outside(self, rows: List[Dict[str, Any]]) -> None:
        """Name the students of the class who are missing from the sheet, by reason."""
        for label, warning, title in (
            (self.outside_warning, True, "Đang học trong lớp nhưng không có trong buổi này:"),
            (self.outside_note, False, "Không thuộc buổi này:"),
        ):
            by_reason: Dict[str, List[str]] = {}
            for row in rows:
                if row["warning"] is warning:
                    by_reason.setdefault(row["reason"], []).append(
                        f"{row['student_name']} ({row['student_code']})"
                    )
            label.setText("\n".join([title, *(
                f"• {reason}: {', '.join(names)}" for reason, names in by_reason.items()
            )]))
            label.setVisible(bool(by_reason))
        self._ran_out = [row["student_id"] for row in rows if row["ran_out"]]
        self.renew_btn.setVisible(bool(self._ran_out) and may_renew())

    def _renew(self) -> None:
        if self._write_guard is None or not self._write_guard():
            self._notify_write_required()
            return
        if self.has_unsaved_input():
            QMessageBox.information(
                self, "Gia hạn hợp đồng", "Hãy lưu điểm danh đang nhập trước khi gia hạn."
            )
            return
        dialog = ContractRenewalDialog(
            self._class_service, self._class_id, self, student_ids=self._ran_out
        )
        renewed = []
        dialog.renewed.connect(lambda: renewed.append(True))
        dialog.exec()
        if renewed:
            self._load_data()
            self.attendance_changed.emit()

    def set_write_guard(
        self,
        write_guard: Callable[[], bool],
        notification_service: Optional[Any] = None,
    ) -> None:
        """Bind the live collaboration WRITE check owned by the parent workspace."""
        self._write_guard = write_guard
        self._notification_service = notification_service
        self._apply_write_state()

    def _can_write(self) -> bool:
        if not self._session_lifecycle_allows_write:
            return False
        if self._write_guard is None:
            return False
        try:
            return bool(self._write_guard())
        except Exception:
            logger.exception("Attendance WRITE guard failed")
            return False

    def _apply_write_state(self) -> None:
        enabled = self._can_write()
        self.mark_all_btn.setEnabled(enabled)
        restrict(self.mark_all_btn, _SAVE)
        self.save_btn.setEnabled(enabled)
        restrict(self.save_btn, _SAVE)
        enabled = enabled and can(_SAVE)
        for combo in self._status_combos.values():
            combo.setEnabled(enabled)
        for line_edit in self._time_edits.values():
            line_edit.setEnabled(enabled)
        for line_edit in self._note_edits.values():
            line_edit.setEnabled(enabled)

    def refresh_write_state(self) -> None:
        self._apply_write_state()

    def _notify_write_required(self) -> None:
        if not self._session_lifecycle_allows_write:
            message = "Attendance is read-only for Cancelled or Postponed sessions."
            title = "Attendance Read-only"
        else:
            message = "You must be in WRITE mode to save attendance."
            title = "Read-only"
        if self._notification_service is not None:
            try:
                self._notification_service.notify(message, "warning")
                return
            except Exception:
                logger.exception("Attendance WRITE warning notification failed")
        QMessageBox.warning(self, title, message)

    def _entered(self) -> List[tuple]:
        return [
            (combo.currentText(), self._time_edits[row].text(), self._note_edits[row].text())
            for row, combo in self._status_combos.items()
        ]

    def has_unsaved_input(self) -> bool:
        return self._entered() != self._loaded

    def load_new_version(self) -> None:
        """Replace the entered attendance; raises before that if it cannot be read."""
        self._session_lifecycle_allows_write = (
            self._attendance_service.can_edit_session_attendance(self._session_id)
        )
        self._reload()
        self.unsaved_line.clear()

    def _show_empty(self) -> None:
        self._show_outside([])
        self.table.clearSpans()
        self.table.setRowCount(1)
        self.table.setItem(0, 0, QTableWidgetItem("No students or no session selected"))
        self.table.setSpan(0, 0, 1, 4)
        self.summary_label.setText("")
        self._status_combos.clear()
        self._time_edits.clear()
        self._note_edits.clear()
        self._loaded = []
        self._apply_write_state()

    def set_session(self, session_id: int, class_id: int) -> None:
        """Set the session and load attendance data."""
        self._session_id = session_id
        self._class_id = class_id
        self.unsaved_line.clear()
        try:
            self._session_lifecycle_allows_write = (
                self._attendance_service.can_edit_session_attendance(session_id)
            )
        except Exception:
            logger.exception("Failed to resolve attendance lifecycle state")
            self._session_lifecycle_allows_write = False
        self._load_data()

    def _load_data(self) -> None:
        if self._session_id is None or self._class_id is None:
            self._show_empty()
            return

        try:
            self._reload()
        except Exception as e:
            logger.exception("Failed to load attendance")
            self._show_empty()
            if not shown_by_main_window(e):
                QMessageBox.warning(self, "Error", f"Could not load attendance: {str(e)}")

    def _reload(self) -> None:
        # Session owns Attendance. Roster eligibility is resolved by the
        # Attendance service for the Session date, not by today's class roster.
        students = self._attendance_service.get_roster_for_session(self._session_id)
        attendances = (
            self._attendance_service.get_attendance_for_session(self._session_id)
            if students else []
        )
        outside = self._attendance_service.get_students_outside_session(self._session_id)
        self._students, self._attendances = students, attendances
        self._show_outside(outside)
        if not students:
            self._show_no_students(bool(outside))
            return
        self._populate_table({a.student_id: a for a in attendances})
        self._update_summary(attendances)

    def _show_no_students(self, explained: bool) -> None:
        self.table.clearSpans()
        self.table.setRowCount(1)
        self.table.setItem(0, 0, QTableWidgetItem(
            "Không có học sinh nào thuộc buổi này. Xem lý do bên dưới." if explained
            else "Không có học sinh nào thuộc buổi này."
        ))
        self.table.setSpan(0, 0, 1, 4)
        self.summary_label.setText("")
        self._status_combos.clear()
        self._time_edits.clear()
        self._note_edits.clear()
        self._loaded = []
        self._apply_write_state()

    def _populate_table(self, att_map: Dict[int, Any]) -> None:
        self.table.clearSpans()
        self.table.setRowCount(len(self._students))
        self._status_combos.clear()
        self._time_edits.clear()
        self._note_edits.clear()

        for row, student in enumerate(self._students):
            # Student name
            name_item = QTableWidgetItem(student.full_name)
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, name_item)

            # Status combo. A new roster row is intentionally NOT pre-marked Present.
            combo = QComboBox()
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            combo.addItem(self.UNMARKED_STATUS)
            for status in AttendanceStatus.choices():
                combo.addItem(status)
            att = att_map.get(student.id)
            if att:
                idx = combo.findText(att.status)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
            else:
                combo.setCurrentIndex(0)
            self.table.setCellWidget(row, 1, combo)
            self._status_combos[row] = combo

            # Arrival time
            time_edit = QLineEdit()
            time_edit.setPlaceholderText("HH:MM")
            if att and att.arrival_time:
                time_edit.setText(str(att.arrival_time))
            self.table.setCellWidget(row, 2, time_edit)
            self._time_edits[row] = time_edit

            # Teacher note
            note_edit = QLineEdit()
            note_edit.setPlaceholderText("Note")
            if att and att.teacher_note:
                note_edit.setText(att.teacher_note)
            self.table.setCellWidget(row, 3, note_edit)
            self._note_edits[row] = note_edit

        self._loaded = self._entered()
        self._apply_write_state()

    def _update_summary(self, attendances: List) -> None:
        try:
            overview = self._attendance_service.get_session_attendance_overview(self._session_id)
        except Exception:
            overview = {
                "Present": 0,
                "Late": 0,
                "Absent": 0,
                "Excused": 0,
                "Unmarked": len(self._students),
                "AttendanceRate": 0.0,
            }

        present = overview.get("Present", 0)
        late = overview.get("Late", 0)
        absent = overview.get("Absent", 0)
        excused = overview.get("Excused", 0)
        unmarked = overview.get("Unmarked", 0)
        rate = overview.get("AttendanceRate", 0.0)

        suffix = ""
        if not self._session_lifecycle_allows_write:
            suffix = "  |  Read-only: Cancelled/Postponed session"
        self.summary_label.setText(
            f"Summary: Present {present}, Late {late}, Absent {absent}, Excused {excused}, "
            f"Unmarked {unmarked}  |  Attendance Rate: {rate:.1f}%{suffix}"
        )

    def _mark_all_present(self) -> None:
        for row, combo in self._status_combos.items():
            idx = combo.findText(AttendanceStatus.PRESENT.value)
            if idx >= 0:
                combo.setCurrentIndex(idx)

    def _save_attendance(self) -> None:
        self.unsaved_line.clear()
        # Runtime guard and Session lifecycle are authoritative even if visual state became stale.
        if not self._can_write():
            self._apply_write_state()
            self._notify_write_required()
            return

        if self._session_id is None or not self._students:
            QMessageBox.warning(self, "Error", "No session or students to save.")
            return

        unmarked_students = [
            self._students[row].full_name
            for row, combo in self._status_combos.items()
            if row < len(self._students) and combo.currentText() == self.UNMARKED_STATUS
        ]
        if unmarked_students:
            preview = ", ".join(unmarked_students[:5])
            if len(unmarked_students) > 5:
                preview += f" and {len(unmarked_students) - 5} more"
            QMessageBox.warning(
                self,
                "Incomplete Attendance",
                "Please mark attendance for every student before saving. "
                f"Unmarked: {preview}.",
            )
            return

        attendance_rows = {}
        for row, combo in self._status_combos.items():
            if row < len(self._students):
                student = self._students[row]
                attendance_rows[student.id] = {
                    "status": combo.currentText(),
                    "arrival_time": self._time_edits.get(row, QLineEdit()).text().strip() or None,
                    "teacher_note": self._note_edits.get(row, QLineEdit()).text().strip() or None,
                }

        try:
            with based_on(*self._attendances):
                saved = self._attendance_service.save_session_attendance(
                    session_id=self._session_id,
                    attendance_rows=attendance_rows,
                )
            self._attendances = saved
            success_count = len(saved)
            if success_count > 0:
                QMessageBox.information(self, "Success", f"Saved attendance for {success_count} students.")
                self.attendance_changed.emit()
                # Reload to update summary
                self._load_data()
            else:
                QMessageBox.critical(self, "Error", "No attendance records were saved.")
        except Exception as e:
            logger.exception("Failed to save attendance")
            if not self.unsaved_line.explain(e):
                QMessageBox.critical(self, "Error", save_error_text(e, str(e)))

    def refresh(self) -> None:
        if self._session_id is not None and self._class_id is not None:
            self.set_session(self._session_id, self._class_id)
        else:
            self._apply_write_state()
