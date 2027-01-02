# -*- coding: utf-8 -*-
"""
Dialog for adding/editing a parent.
"""
import logging
from typing import Optional

from PySide6.QtWidgets import (
    QVBoxLayout, QFormLayout, QLineEdit, QComboBox,
    QPushButton, QMessageBox, QCheckBox, QPlainTextEdit
)

from centermanager.ui.design_system.foundation import AppDialog, button_row
from centermanager.core.based_on import based_on
from centermanager.models.parent import Parent
from centermanager.services.parent_service import ParentService, ParentValidationError
from centermanager.ui.background_action import in_background
from centermanager.ui.save_errors import save_error_text
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine, found
from centermanager.ui.words import RELATIONS

logger = logging.getLogger(__name__)


class ParentDialog(AppDialog):
    """Dialog to create or edit a parent."""

    def __init__(
        self,
        parent_service: ParentService,
        student_id: int,
        parent_id: Optional[int] = None,
        parent_widget=None
    ) -> None:
        super().__init__(parent_widget)
        self._service = parent_service
        self._student_id = student_id
        self._parent_id = parent_id
        self._is_edit = parent_id is not None
        self._parent: Optional[Parent] = None

        self.setWindowTitle("Sửa phụ huynh" if self._is_edit else "Thêm phụ huynh")
        self.setMinimumWidth(400)
        self.setModal(True)

        self._setup_ui()
        if self._is_edit:
            self._load_parent()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        # Name (required)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Họ tên phụ huynh")
        form.addRow("Họ tên *", self.name_edit)

        # Relationship (dropdown)
        self.relationship_combo = QComboBox()
        for text, value in RELATIONS:
            self.relationship_combo.addItem(text, value)
        form.addRow("Quan hệ", self.relationship_combo)

        # Phone
        self.phone_edit = QLineEdit()
        self.phone_edit.setPlaceholderText("Ví dụ: 0900 000 012")
        form.addRow("Điện thoại", self.phone_edit)

        # Email
        self.email_edit = QLineEdit()
        form.addRow("Email", self.email_edit)

        # Occupation
        self.occupation_edit = QLineEdit()
        form.addRow("Nghề nghiệp", self.occupation_edit)

        self.address_edit = QLineEdit()
        form.addRow("Địa chỉ", self.address_edit)

        # Notes (multiline)
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setPlaceholderText("Không bắt buộc")
        self.notes_edit.setMaximumHeight(80)
        form.addRow("Ghi chú", self.notes_edit)

        # Primary contact checkbox
        self.primary_check = QCheckBox("Là người liên hệ chính")
        form.addRow("", self.primary_check)

        layout.addLayout(form)

        self.unsaved_line = UnsavedLine(self, reload=self._reload)
        layout.addWidget(self.unsaved_line)

        # Buttons
        self.save_btn = QPushButton("Lưu")
        self.cancel_btn = QPushButton("Hủy")
        layout.addLayout(button_row(self.cancel_btn, main=self.save_btn))

        self.save_btn.clicked.connect(self._save)
        self.cancel_btn.clicked.connect(self.reject)

    def _load_parent(self) -> None:
        """Load parent data for editing."""
        try:
            parent = self._read_parent()
            if parent is None:
                QMessageBox.warning(self, "Không tìm thấy", "Phụ huynh này không còn nữa.")
                self.reject()
                return
            self._show_parent(parent)
        except Exception as e:
            logger.exception("Error loading parent")
            if shown_by_main_window(e):
                close_unloaded(self)
                return
            QMessageBox.critical(self, "Lỗi", "Chưa tải được thông tin phụ huynh.")
            self.reject()

    def _read_parent(self) -> Optional[Parent]:
        parents = self._service.get_parents_for_student(self._student_id)
        return next((p for p in parents if p.id == self._parent_id), None)

    def _reload(self) -> None:
        self._show_parent(found(self._read_parent()))

    def _show_parent(self, parent: Parent) -> None:
        self._parent = parent
        self.name_edit.setText(parent.name or "")
        relation_type = parent.relation_type or ""
        if self.relationship_combo.findData(relation_type) < 0:
            # Shown as blank, it would be cleared by the next save.
            self.relationship_combo.addItem(relation_type, relation_type)
        self.relationship_combo.setCurrentIndex(self.relationship_combo.findData(relation_type))
        self.phone_edit.setText(parent.phone or "")
        self.email_edit.setText(parent.email or "")
        self.occupation_edit.setText(parent.occupation or "")
        self.address_edit.setText(parent.address or "")
        self.notes_edit.setPlainText(parent.notes or "")
        self.primary_check.setChecked(parent.is_primary_contact)

    @in_background("Đang lưu…", button="save_btn")
    def _save(self) -> None:
        self.unsaved_line.clear()
        name = self.name_edit.text().strip()
        # An emptied field is sent as "": to update_parent None means "not changed".
        relationship = self.relationship_combo.currentData()
        phone = self.phone_edit.text().strip()
        email = self.email_edit.text().strip()
        occupation = self.occupation_edit.text().strip()
        address = self.address_edit.text().strip()
        notes = self.notes_edit.toPlainText().strip()
        is_primary = self.primary_check.isChecked()

        try:
            if self._is_edit:
                if relationship == self._parent.relation_type:
                    relationship = None  # An old value may not be one of the choices.
                with based_on(self._parent):
                    yield lambda: self._service.update_parent(
                        parent_id=self._parent_id,
                        name=name,
                        relationship=relationship,
                        phone=phone,
                        email=email,
                        occupation=occupation,
                        address=address,
                        notes=notes,
                        is_primary_contact=is_primary,
                    )
            else:
                yield lambda: self._service.create_parent(
                    student_id=self._student_id,
                    name=name,
                    relationship=relationship,
                    phone=phone,
                    email=email,
                    occupation=occupation,
                    address=address,
                    notes=notes,
                    is_primary_contact=is_primary,
                )
            self.accept()
        except ParentValidationError as e:
            QMessageBox.warning(self, "Kiểm tra lại thông tin", str(e))
        except Exception as e:
            logger.exception("Error saving parent")
            if not self.unsaved_line.explain(e):
                QMessageBox.critical(
                    self, "Lỗi", save_error_text(e, "Chưa lưu được phụ huynh.")
                )