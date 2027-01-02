# -*- coding: utf-8 -*-
"""
Dialog for adding/editing a parent.
"""
import logging
from typing import Optional

from PySide6.QtWidgets import (
    QVBoxLayout, QFormLayout, QLineEdit, QComboBox,
    QPushButton, QHBoxLayout, QMessageBox, QCheckBox, QPlainTextEdit
)

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.core.based_on import based_on
from centermanager.models.parent import Parent, RelationshipType
from centermanager.services.parent_service import ParentService, ParentValidationError
from centermanager.ui.background_action import in_background
from centermanager.ui.save_errors import save_error_text
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine, found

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

        self.setWindowTitle("Edit Parent" if self._is_edit else "Add Parent")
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
        self.name_edit.setPlaceholderText("Guardian name")
        form.addRow("Name *", self.name_edit)

        # Relationship (dropdown)
        self.relationship_combo = QComboBox()
        self.relationship_combo.addItem("")  # empty
        for rel in RelationshipType.choices():
            self.relationship_combo.addItem(rel)
        form.addRow("Relationship", self.relationship_combo)

        # Phone
        self.phone_edit = QLineEdit()
        self.phone_edit.setPlaceholderText("Phone number")
        form.addRow("Phone", self.phone_edit)

        # Email
        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("Email address")
        form.addRow("Email", self.email_edit)

        # Occupation
        self.occupation_edit = QLineEdit()
        self.occupation_edit.setPlaceholderText("Occupation")
        form.addRow("Occupation", self.occupation_edit)

        self.address_edit = QLineEdit()
        self.address_edit.setPlaceholderText("Address")
        form.addRow("Address", self.address_edit)

        # Notes (multiline)
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setPlaceholderText("Additional notes (optional)")
        self.notes_edit.setMaximumHeight(80)
        form.addRow("Notes", self.notes_edit)

        # Primary contact checkbox
        self.primary_check = QCheckBox("Primary Contact")
        form.addRow("", self.primary_check)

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

    def _load_parent(self) -> None:
        """Load parent data for editing."""
        try:
            parent = self._read_parent()
            if parent is None:
                QMessageBox.warning(self, "Not Found", "Parent not found.")
                self.reject()
                return
            self._show_parent(parent)
        except Exception as e:
            logger.exception("Error loading parent")
            if shown_by_main_window(e):
                close_unloaded(self)
                return
            QMessageBox.critical(self, "Error", "Could not load parent data.")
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
        if self.relationship_combo.findText(relation_type) < 0:
            # Shown as blank, it would be cleared by the next save.
            self.relationship_combo.addItem(relation_type)
        self.relationship_combo.setCurrentIndex(self.relationship_combo.findText(relation_type))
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
        relationship = self.relationship_combo.currentText()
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
            QMessageBox.warning(self, "Validation Error", str(e))
        except Exception as e:
            logger.exception("Error saving parent")
            if not self.unsaved_line.explain(e):
                QMessageBox.critical(
                    self, "Error", save_error_text(e, "An unexpected error occurred.")
                )