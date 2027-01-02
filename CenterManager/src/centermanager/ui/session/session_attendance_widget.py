# -*- coding: utf-8 -*-
"""The attendance sheet inside the session window (FEAT-021).

The window reads the sheet, decides who may edit it and has the save buttons. This
widget shows the rows, knows what was entered and saves it as one sheet.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from centermanager.core.based_on import based_on
from centermanager.core.capabilities import Capability
from centermanager.models.attendance import Attendance, AttendanceStatus
from centermanager.models.student import Student
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.class_service import ClassService
from centermanager.ui.attendance_labels import ATTENDANCE_LABELS
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.contract_renewal_dialog import ContractRenewalDialog, may_renew
from centermanager.ui.design_system.tokens import COLORS, SPACING
from centermanager.ui.edit_access import can, holds, restrict
from collections.abc import Generator

SAVE_METHOD = "AttendanceService.save_session_attendance"

_COLUMNS = ("Học sinh", "Điểm danh", "Giờ đến", "Ghi chú")
_MOST_OUTSIDE_HEIGHT = 110
_NAMES_IN_A_MESSAGE = 5


def _time_text(value: Any) -> str:
    """``18:05`` as it was entered; seconds only if somebody stored them."""
    text = "" if value is None else str(value)
    return text.removesuffix(":00") if text.count(":") == 2 else text


class SessionAttendanceWidget(QWidget):
    roster_changed = Signal()  # a renewal has changed who belongs to the session

    def __init__(
        self,
        attendance_service: AttendanceService,
        class_service: ClassService,
        parent: Optional[QWidget] = None,
        *,
        write_guard: Optional[Callable[[], bool]] = None,
    ) -> None:
        """``write_guard`` tells whether the app may write now; without one nobody edits."""
        super().__init__(parent)
        self._attendance_service = attendance_service
        self._class_service = class_service
        self._write_guard = write_guard
        self._session_id: Optional[int] = None
        self._class_id: Optional[int] = None
        self._students: List[Student] = []
        # The saved rows that the sheet shows.
        self._attendances: List[Attendance] = []
        self._status_combos: List[QComboBox] = []
        self._time_edits: List[QLineEdit] = []
        self._note_edits: List[QLineEdit] = []
        self._loaded: List[tuple] = []  # what the rows showed after they were read
        self._ran_out: List[int] = []  # students that a renewal would bring in
        self._status_permits = False
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["sm"])

        bar = QHBoxLayout()
        self.mark_all_btn = QPushButton("Tất cả có mặt")
        self.mark_all_btn.setAutoDefault(False)
        self.mark_all_btn.clicked.connect(self._mark_all_present)
        bar.addWidget(self.mark_all_btn)
        self.count_label = QLabel()
        bar.addWidget(self.count_label, 1)
        layout.addLayout(bar)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 150), (2, 90)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(column, width)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        layout.addWidget(self.table, 1)

        # Who belongs to the class but not to this session
        self.outside_warning = self._outside_line(
            f"padding: 6px; background: {COLORS['warning_bg']}; "
            f"color: {COLORS['text_primary']}; border-radius: 4px;"
        )
        self.outside_note = self._outside_line(f"color: {COLORS['text_secondary']};")
        self.renew_btn = QPushButton("Gia hạn hợp đồng…")
        self.renew_btn.setAutoDefault(False)
        self.renew_btn.setVisible(False)
        self.renew_btn.clicked.connect(self._renew)
        outside = QWidget()
        lines = QVBoxLayout(outside)
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(SPACING["xs"])
        lines.addWidget(self.outside_warning)
        lines.addWidget(self.outside_note)
        lines.addStretch()
        # Many names must not push the sheet out of the window.
        self.outside_area = QScrollArea()
        self.outside_area.setFrameShape(QFrame.Shape.NoFrame)
        self.outside_area.setWidgetResizable(True)
        self.outside_area.setWidget(outside)
        self.outside_area.setVisible(False)
        layout.addWidget(self.outside_area)
        layout.addWidget(self.renew_btn, 0, Qt.AlignmentFlag.AlignLeft)

    @staticmethod
    def _outside_line(style: str) -> QLabel:
        label = QLabel()
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setStyleSheet(style)
        label.setVisible(False)
        return label

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_outside_area()

    def _fit_outside_area(self) -> None:
        width = self.width() - self.outside_area.verticalScrollBar().sizeHint().width()
        wanted = self.outside_area.widget().layout().totalHeightForWidth(max(width, 1))
        # Without any line shown the layout answers -1.
        self.outside_area.setFixedHeight(max(0, min(wanted, _MOST_OUTSIDE_HEIGHT)))

    # ---- What the sheet shows ----

    def show_sheet(self, session_id: int, class_id: int, sheet: Dict[str, Any]) -> None:
        """Replace everything by ``sheet``, an answer of ``get_session_sheet``."""
        self._session_id, self._class_id = session_id, class_id
        self._students = sheet["students"]
        self._attendances = sheet["attendances"]
        self._status_permits = sheet["editable"]
        self._show_outside(sheet["outside"])
        self._fill_table(explained=bool(sheet["outside"]))
        self._loaded = self._entered()
        self._show_counts()
        self.refresh_access()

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
        self.outside_area.setVisible(bool(rows))
        self._fit_outside_area()
        self._ran_out = [row["student_id"] for row in rows if row["ran_out"]]

    def _fill_table(self, *, explained: bool) -> None:
        self._status_combos, self._time_edits, self._note_edits = [], [], []
        self.table.clearSpans()
        self.table.setRowCount(0)
        if not self._students:
            self.table.setRowCount(1)
            self.table.setItem(0, 0, QTableWidgetItem(
                "Không có học sinh nào thuộc buổi này."
                + (" Xem lý do bên dưới." if explained else "")
            ))
            self.table.setSpan(0, 0, 1, len(_COLUMNS))
            return
        saved = {item.student_id: item for item in self._attendances}
        self.table.setRowCount(len(self._students))
        for row, student in enumerate(self._students):
            self.table.setItem(row, 0, QTableWidgetItem(student.full_name))
            attendance = saved.get(student.id)

            combo = QComboBox()
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            # A new row is intentionally not marked as present.
            for status in (None, *AttendanceStatus.choices()):
                combo.addItem(ATTENDANCE_LABELS[status], status)
            if attendance is not None:
                combo.setCurrentIndex(max(combo.findData(attendance.status), 0))
            combo.currentIndexChanged.connect(self._show_counts)
            self.table.setCellWidget(row, 1, combo)
            self._status_combos.append(combo)

            time_edit = QLineEdit(_time_text(getattr(attendance, "arrival_time", None)))
            time_edit.setPlaceholderText("HH:MM")
            self.table.setCellWidget(row, 2, time_edit)
            self._time_edits.append(time_edit)

            note_edit = QLineEdit(getattr(attendance, "teacher_note", None) or "")
            self.table.setCellWidget(row, 3, note_edit)
            self._note_edits.append(note_edit)

    def _show_counts(self, *_index) -> None:
        if not self._students:
            self.count_label.clear()
            return
        marks = Counter(combo.currentData() for combo in self._status_combos)
        self.count_label.setText(" · ".join(
            f"{ATTENDANCE_LABELS[status]}: {marks[status]}"
            for status in (*AttendanceStatus.choices(), None)
        ))

    # ---- Who may edit it ----

    def _may_write_now(self) -> bool:
        return self._write_guard is not None and self._write_guard()

    def may_edit(self) -> bool:
        return (
            self._may_write_now() and self._status_permits and bool(self._students)
            and can(SAVE_METHOD) and holds(Capability.ATTENDANCE_CREATE.value)
        )

    def refresh_access(self) -> None:
        enabled = self.may_edit()
        self.mark_all_btn.setVisible(self._write_guard is not None)
        self.mark_all_btn.setEnabled(enabled)
        restrict(self.mark_all_btn, SAVE_METHOD, needs=Capability.ATTENDANCE_CREATE.value)
        for widget in (*self._status_combos, *self._time_edits, *self._note_edits):
            widget.setEnabled(enabled)
        self.renew_btn.setVisible(
            bool(self._ran_out) and self._write_guard is not None and may_renew()
        )
        self.renew_btn.setEnabled(self._may_write_now())

    def _mark_all_present(self) -> None:
        for combo in self._status_combos:
            combo.setCurrentIndex(combo.findData(AttendanceStatus.PRESENT.value))

    # ---- What was entered ----

    def _entered(self) -> List[tuple]:
        return [
            (combo.currentData(), time_edit.text(), note_edit.text())
            for combo, time_edit, note_edit in zip(
                self._status_combos, self._time_edits, self._note_edits
            )
        ]

    def has_unsaved_input(self) -> bool:
        return self._entered() != self._loaded

    def unmarked_students(self) -> List[Student]:
        return [
            student for student, combo in zip(self._students, self._status_combos)
            if combo.currentData() is None
        ]

    def problem(self) -> Optional[str]:
        """Why the entered sheet cannot be saved yet: it is saved as a whole."""
        unmarked = self.unmarked_students()
        if not self.has_unsaved_input() or not unmarked:
            return None
        names = ", ".join(student.full_name for student in unmarked[:_NAMES_IN_A_MESSAGE])
        if len(unmarked) > _NAMES_IN_A_MESSAGE:
            names += f" và {len(unmarked) - _NAMES_IN_A_MESSAGE} em khác"
        return f"Hãy điểm danh đủ mọi học sinh rồi lưu. Còn thiếu: {names}."

    def save(self) -> Generator:
        """Save the whole sheet over the rows it was filled from, or raise.

        Steps of a handler ``in_background``: ``yield from`` them.
        """
        entered = self._entered()
        with based_on(*self._attendances):
            self._attendances = yield lambda: self._attendance_service.save_session_attendance(
                session_id=self._session_id,
                attendance_rows={
                    student.id: {
                        "status": status,
                        "arrival_time": arrival_time.strip() or None,
                        "teacher_note": note.strip() or None,
                    }
                    for student, (status, arrival_time, note) in zip(self._students, entered)
                },
            )
        self._loaded = entered

    @in_background()
    def _renew(self) -> None:
        if self.has_unsaved_input():
            QMessageBox.information(
                self, "Gia hạn hợp đồng", "Hãy lưu điểm danh đang nhập trước khi gia hạn."
            )
            return
        dialog = yield opening(
            lambda: ContractRenewalDialog(
                self._class_service, self._class_id, self, student_ids=self._ran_out
            ),
            lambda: ContractRenewalDialog.reads(self._class_service, self._class_id),
            title="Gia hạn hợp đồng", size=(1040, 480),
        )
        renewed = []
        dialog.renewed.connect(lambda: renewed.append(True))
        dialog.exec()
        if renewed:
            self.roster_changed.emit()


__all__ = ["SAVE_METHOD", "SessionAttendanceWidget"]
