# -*- coding: utf-8 -*-
"""
TeacherFormDialog - create or edit a teacher.
"""
import logging
from datetime import date
from typing import Optional

from PySide6.QtWidgets import (
    QVBoxLayout, QFormLayout, QLineEdit,
    QComboBox, QPlainTextEdit, QPushButton, QHBoxLayout,
    QMessageBox, QWidget
)

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.core.based_on import based_on
from centermanager.core.clock import get_clock
from centermanager.models.teacher import Teacher
from centermanager.services.teacher_service import TeacherService, TeacherValidationError
from centermanager.ui.background_action import in_background
from centermanager.ui.optional_date import OptionalDateEdit
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine


logger = logging.getLogger(__name__)


class TeacherFormDialog(AppDialog):
    def __init__(
        self,
        teacher_service: TeacherService,
        teacher_id: Optional[int] = None,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._service = teacher_service
        self._teacher_id = teacher_id
        self._is_edit = teacher_id is not None
        self._teacher: Optional[Teacher] = None

        self.setWindowTitle("Edit Teacher" if self._is_edit else "Add Teacher")
        self.setMinimumWidth(450)
        self.setModal(True)

        self._setup_ui()
        if self._is_edit:
            self._load_teacher()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        # Full Name
        self.full_name_edit = QLineEdit()
        self.full_name_edit.setPlaceholderText("Enter full name")
        form.addRow("Full Name *", self.full_name_edit)

        # Gender
        self.gender_combo = QComboBox()
        self.gender_combo.addItems(["", "Male", "Female", "Other"])
        form.addRow("Gender", self.gender_combo)

        # Date of Birth
        self.dob_edit = OptionalDateEdit(suggest=lambda: date(2000, 1, 1))
        form.addRow("Date of Birth", self.dob_edit)

        # Phone
        self.phone_edit = QLineEdit()
        self.phone_edit.setPlaceholderText("Phone number")
        form.addRow("Phone", self.phone_edit)

        # Email
        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("Email address")
        form.addRow("Email", self.email_edit)

        # Address
        self.address_edit = QPlainTextEdit()
        self.address_edit.setPlaceholderText("Address (optional)")
        self.address_edit.setMaximumHeight(80)
        form.addRow("Address", self.address_edit)

        # Join Date
        self.join_date_edit = OptionalDateEdit(clearable=False)
        self.join_date_edit.set_value(get_clock().today())
        form.addRow("Join Date *", self.join_date_edit)

        # Status
        self.status_combo = QComboBox()
        self.status_combo.addItems(["ACTIVE", "INACTIVE"])
        form.addRow("Status", self.status_combo)

        layout.addLayout(form)

        self.unsaved_line = UnsavedLine(self, reload=self._reload)
        layout.addWidget(self.unsaved_line)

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

    def _load_teacher(self) -> None:
        try:
            self._reload()
        except Exception as e:
            logger.exception("Error loading teacher")
            if not shown_by_main_window(e):
                QMessageBox.critical(self, "Error", "Could not load teacher data.")
            close_unloaded(self)

    def _reload(self) -> None:
        self._show_teacher(self._service.get_teacher(self._teacher_id))

    def _show_teacher(self, teacher: Teacher) -> None:
        self._teacher = teacher
        self.full_name_edit.setText(teacher.full_name)
        self.gender_combo.setCurrentIndex(
            max(self.gender_combo.findText(teacher.gender or ""), 0)
        )
        self.dob_edit.set_value(teacher.date_of_birth)
        self.phone_edit.setText(teacher.phone or "")
        self.email_edit.setText(teacher.email or "")
        self.address_edit.setPlainText(teacher.address or "")
        self.join_date_edit.set_value(teacher.join_date)
        self.status_combo.setCurrentIndex(
            max(self.status_combo.findText(teacher.status or "ACTIVE"), 0)
        )

    @in_background("Đang lưu…", done="Đã lưu", button="save_btn")
    def _save(self) -> None:
        self.unsaved_line.clear()
        full_name = self.full_name_edit.text().strip()
        gender = self.gender_combo.currentText().strip() or None
        dob = self.dob_edit.value()
        phone = self.phone_edit.text().strip() or None
        email = self.email_edit.text().strip() or None
        address = self.address_edit.toPlainText().strip() or None
        join_date = self.join_date_edit.value()
        status = self.status_combo.currentText()

        try:
            if self._is_edit:
                with based_on(self._teacher):
                    yield lambda: self._service.update_teacher(
                        teacher_id=self._teacher_id,
                        full_name=full_name,
                        gender=gender,
                        date_of_birth=dob,
                        phone=phone,
                        email=email,
                        address=address,
                        join_date=join_date,
                        status=status,
                    )
            else:
                yield lambda: self._service.create_teacher(
                    full_name=full_name,
                    gender=gender,
                    date_of_birth=dob,
                    phone=phone,
                    email=email,
                    address=address,
                    join_date=join_date,
                    status=status,
                )
            self.accept()
        except TeacherValidationError as e:
            QMessageBox.warning(self, "Validation Error", str(e))
        except Exception as e:
            logger.exception("Error saving teacher")
            if not self.unsaved_line.explain(e):
                QMessageBox.critical(self, "Error", "An unexpected error occurred.")