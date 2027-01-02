# -*- coding: utf-8 -*-
"""Dialog for creating or editing a student using Design System V2 form UX."""
from __future__ import annotations

import logging
from datetime import date
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog, button_row
from centermanager.core.based_on import based_on
from centermanager.models.student import Student
from centermanager.services.exceptions import (
    ConcurrentModificationError,
    StudentNotFoundError,
    StudentValidationError,
)
from centermanager.services.student_service import StudentService
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system import (
    Button,
    ButtonVariant,
    ComponentSize,
    FormField,
    FormSection,
    Input,
    Select,
)
from centermanager.ui.design_system.feedback import FeedbackController
from centermanager.ui.design_system.tokens import (
    SPACING,
)
from centermanager.ui.optional_date import OptionalDateEdit
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.save_errors import save_error_text
from centermanager.ui.unsaved_line import UnsavedLine
from centermanager.ui.words import GENDERS

logger = logging.getLogger(__name__)


class StudentFormDialog(AppDialog):
    """Create/edit Student form with inline validation and guarded save feedback."""

    def __init__(
        self,
        student_service: StudentService,
        student_id: Optional[int] = None,
        parent: Optional[QWidget] = None,
        feedback_controller: Optional[FeedbackController] = None,
    ) -> None:
        super().__init__(parent)
        self._service = student_service
        self._student_id = student_id
        self._is_edit = student_id is not None
        self._student: Optional[Student] = None
        self._feedback = feedback_controller or FeedbackController(self)
        self._save_operation_id = f"student-form-save-{student_id or 'new'}"

        self.setObjectName("StudentFormDialog")
        self.setWindowTitle("Sửa hồ sơ học sinh" if self._is_edit else "Thêm học sinh")
        self.setMinimumWidth(520)
        self.setModal(True)

        self._setup_ui()
        self._connect_signals()
        if self._is_edit:
            self._load_student()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["xl"], SPACING["xl"], SPACING["xl"], SPACING["lg"])
        layout.setSpacing(SPACING["lg"])

        self.description_label = set_role(
            QLabel("Chỉ cần họ tên, các thông tin khác bổ sung sau cũng được."), "quiet"
        )
        self.description_label.setWordWrap(True)
        layout.addWidget(self.description_label)

        self.status_label = QLabel("")
        self.status_label.setObjectName("StudentFormStatus")
        self.status_label.setWordWrap(True)
        self.status_label.hide()
        layout.addWidget(self.status_label)

        section = FormSection("Thông tin học sinh", parent=self)
        layout.addWidget(section)

        self.full_name_edit = Input("Ví dụ: Nguyễn Bảo An", clearable=True)
        self.full_name_field = section.add_field(FormField("Họ tên", self.full_name_edit, required=True))

        self.preferred_name_edit = Input("Không bắt buộc", clearable=True)
        self.preferred_name_field = section.add_field(FormField("Tên thường gọi", self.preferred_name_edit))

        # The button beside the box empties it.
        self.dob_edit = OptionalDateEdit(suggest=lambda: date(2000, 1, 1), clearable=False)
        self.dob_edit.setObjectName("StudentDobInput")

        dob_widget = QWidget()
        dob_layout = QHBoxLayout(dob_widget)
        dob_layout.setContentsMargins(0, 0, 0, 0)
        dob_layout.setSpacing(SPACING["sm"])
        dob_layout.addWidget(self.dob_edit, 1)
        self.clear_dob_btn = Button("Bỏ trống", variant=ButtonVariant.SECONDARY, size=ComponentSize.MEDIUM)
        dob_layout.addWidget(self.clear_dob_btn)
        self.dob_field = section.add_field(FormField("Ngày sinh", dob_widget))

        self.gender_combo = Select()
        for text, value in GENDERS:
            self.gender_combo.addItem(text, value)
        self.gender_field = section.add_field(FormField("Giới tính", self.gender_combo))

        self.level_edit = Input("Ví dụ: Robotics 1", clearable=True)
        self.level_field = section.add_field(FormField("Trình độ", self.level_edit))

        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setObjectName("StudentNotesInput")
        self.notes_edit.setPlaceholderText("Điều cần nhớ về em này")
        self.notes_edit.setMaximumHeight(100)
        self.notes_field = section.add_field(FormField("Ghi chú", self.notes_edit))

        # The form is as high as a small screen, so the line must not make it higher.
        self.unsaved_line = UnsavedLine(
            self, instead_of=self.description_label, reload=self._reload
        )
        self.cancel_btn = Button("Hủy", variant=ButtonVariant.SECONDARY)
        self.save_btn = Button("Lưu")
        buttons = button_row(self.cancel_btn, main=self.save_btn)
        buttons.insertWidget(0, self.unsaved_line, 1)
        layout.addLayout(buttons)

    def _connect_signals(self) -> None:
        self.clear_dob_btn.clicked.connect(self._clear_dob)
        self.save_btn.clicked.connect(self._save)
        self.cancel_btn.clicked.connect(self.reject)
        self.full_name_edit.textChanged.connect(self.full_name_field.clear_error)

    def _show_status(self, message: str, tone: str = "info") -> None:
        self.status_label.setText(message)
        set_role(self.status_label, "error" if tone == "danger" else "attention")
        self.status_label.show()

    def _clear_status(self) -> None:
        self.status_label.clear()
        self.status_label.hide()

    def _clear_dob(self) -> None:
        self.dob_edit.set_value(None)

    def _load_student(self) -> None:
        try:
            self._reload()
        except StudentNotFoundError:
            self._feedback.warning("Học sinh này không còn nữa.", title="Chưa mở được hồ sơ", key="student-form-load")
            self.reject()
        except Exception as exc:
            logger.exception("Error loading student")
            self._feedback.system_error(exc, message="Chưa tải được hồ sơ học sinh.", key="student-form-load")
            if shown_by_main_window(exc):
                close_unloaded(self)
            else:
                self.reject()

    def _reload(self) -> None:
        self._show_student(self._service.get_student(self._student_id))

    def _show_student(self, student: Student) -> None:
        self._student = student
        self.full_name_edit.setText(student.full_name)
        self.preferred_name_edit.setText(student.preferred_name or "")
        self.dob_edit.set_value(student.date_of_birth)

        gender_index = self.gender_combo.findData(student.gender or "", flags=Qt.MatchFlag.MatchFixedString)
        self.gender_combo.setCurrentIndex(max(gender_index, 0))
        self.level_edit.setText(student.current_level or "")
        self.notes_edit.setPlainText(student.notes or "")

    @in_background("Đang lưu…", button="save_btn")
    def _save(self) -> None:
        full_name = self.full_name_edit.text().strip()
        preferred_name = self.preferred_name_edit.text().strip() or None
        dob = self.dob_edit.value()
        gender = self.gender_combo.currentData() or None
        level = self.level_edit.text().strip() or None
        notes = self.notes_edit.toPlainText().strip() or None
        self.full_name_field.clear_error()
        self._clear_status()
        self.unsaved_line.clear()

        if not self._feedback.begin_save(self._save_operation_id):
            self._show_status("Còn một việc đang chạy. Chờ xong rồi thử lại.", "warning")
            return

        self.save_btn.setEnabled(False)
        self.save_btn.setText("Đang lưu…")
        try:
            if self._is_edit:
                with based_on(self._student):
                    yield lambda: self._service.update_student(
                        student_id=self._student_id,
                        full_name=full_name,
                        preferred_name=preferred_name,
                        date_of_birth=dob,
                        gender=gender,
                        current_level=level,
                        notes=notes,
                    )
                logger.info("Updated student %s", self._student_id)
            else:
                yield lambda: self._service.create_student(
                    full_name=full_name,
                    preferred_name=preferred_name,
                    date_of_birth=dob,
                    gender=gender,
                    status="ACTIVE",
                    current_level=level,
                    notes=notes,
                )
                logger.info("Created new student")
            self._feedback.save_succeeded(
                self._save_operation_id,
                message="Đã lưu hồ sơ học sinh",
                key="student-save",
            )
            self.accept()
        except StudentValidationError as exc:
            self._feedback.finish_operation(self._save_operation_id)
            message = str(exc)
            self.full_name_field.set_error(message)
            self.full_name_edit.setFocus()
            self._show_status(message, "warning")
            self._feedback.warning(message, title="Kiểm tra lại thông tin", key="student-save")
        except ConcurrentModificationError as exc:
            self._feedback.finish_operation(self._save_operation_id)
            self.unsaved_line.explain(exc)
        except Exception as exc:
            logger.exception("Unexpected error saving student")
            self._feedback.save_failed(
                self._save_operation_id,
                error=exc,
                message="Chưa lưu được hồ sơ học sinh. Hãy kiểm tra rồi thử lại.",
                key="student-save",
            )
            self.unsaved_line.explain(exc)
            if not shown_by_main_window(exc):
                self._show_status(
                    save_error_text(exc, "Chưa lưu được hồ sơ học sinh. Hãy thử lại."), "danger"
                )
        finally:
            if self.result() != QDialog.DialogCode.Accepted:
                self.save_btn.setEnabled(True)
                self.save_btn.setText("Lưu")
