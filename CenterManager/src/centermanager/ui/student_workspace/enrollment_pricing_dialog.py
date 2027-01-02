# -*- coding: utf-8 -*-
"""Enrollment pricing preview dialog for mid-course joins."""
from __future__ import annotations

from decimal import Decimal
from collections.abc import Generator, Iterator
from typing import Collection

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
)

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog
from centermanager.client.read_ahead import Read
from centermanager.core.capabilities import Capability
from centermanager.core.current_user import get_current_user
from centermanager.services.authorization_service import AuthorizationService
from centermanager.services.enrollment_service import EnrollmentValidationError
from centermanager.services.tuition_discount_policy import TuitionDiscountPolicy
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine
from centermanager.ui.words import money_text


class EnrollmentPricingDialog(AppDialog):
    """Shows deterministic remaining-session pricing before an enrollment save."""

    @staticmethod
    def reads(
        enrollment_service, class_id: int, student_ids: Collection[int] = ()
    ) -> Iterator[list[Read]]:
        """What the constructor reads."""
        yield [Read(
            enrollment_service, "preview_enrollment_pricing", int(class_id),
            student_ids=[int(student_id) for student_id in student_ids],
        )]

    def __init__(
        self, enrollment_service, class_id: int, parent=None, *, student_ids: Collection[int] = ()
    ) -> None:
        super().__init__(parent)
        self._student_ids = [int(student_id) for student_id in student_ids]
        self._service = enrollment_service
        self._class_id = int(class_id)
        self._preview = None
        self._mixed_starts = False
        self._can_discount = AuthorizationService.allows(
            get_current_user(), Capability.TUITION_ENROLLMENT_OVERRIDE
        )
        self.setWindowTitle("Học phí khi ghi danh")
        self.setMinimumWidth(480)
        self._build_ui()
        self._load_default_preview()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"], SPACING["lg"], SPACING["lg"])
        layout.setSpacing(SPACING["md"])

        form = QFormLayout()
        self.start_session = QSpinBox(self)
        self.start_session.setMinimum(1)
        self.start_session.valueChanged.connect(self._on_terms_changed)
        form.addRow("Bắt đầu từ buổi", self.start_session)

        self.session_range = QLabel("—", self)
        form.addRow("Các buổi của hợp đồng", self.session_range)
        self.remaining_sessions = QLabel("—", self)
        form.addRow("Số buổi", self.remaining_sessions)
        self.unit_fee = QLabel("—", self)
        form.addRow("Học phí mỗi buổi", self.unit_fee)
        self.suggested_fee = QLabel("—", self)
        form.addRow("Học phí trước giảm", self.suggested_fee)
        self.discount_amount_label = QLabel("—", self)
        form.addRow("Giảm giá", self.discount_amount_label)
        self.net_fee = QLabel("—", self)
        form.addRow("Học phí sau giảm", self.net_fee)
        layout.addLayout(form)
        self.start_note = QLabel("", self)
        self.start_note.setWordWrap(True)
        self.start_note.setVisible(False)
        layout.addWidget(self.start_note)

        self.discount_enabled = QCheckBox("Giảm học phí cho lần ghi danh này", self)
        self.discount_enabled.setVisible(self._can_discount)
        self.discount_enabled.toggled.connect(self._update_discount_state)
        self.discount_enabled.toggled.connect(self._on_terms_changed)
        layout.addWidget(self.discount_enabled)

        discount_form = QFormLayout()
        self.discount_type = QComboBox(self)
        self.discount_type.addItem("Số tiền", "FIXED")
        self.discount_type.addItem("Phần trăm", "PERCENT")
        self.discount_type.currentIndexChanged.connect(self._on_terms_changed)
        discount_form.addRow("Kiểu giảm", self.discount_type)
        self.discount_value = QLineEdit(self)
        self.discount_value.setPlaceholderText("Số tiền hoặc phần trăm")
        self.discount_value.textChanged.connect(self._on_terms_changed)
        discount_form.addRow("Mức giảm", self.discount_value)
        self.discount_reason = QLineEdit(self)
        self.discount_reason.setPlaceholderText("Bắt buộc nhập")
        discount_form.addRow("Lý do giảm", self.discount_reason)
        layout.addLayout(discount_form)
        self._update_discount_state(False)

        self.error_label = QLabel("", self)
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        # The caller saves after this dialog is accepted, and opens it again
        # with this line when the server could not be reached.
        self.unsaved_line = UnsavedLine(self)
        layout.addWidget(self.unsaved_line)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok,
            parent=self,
        )
        ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_button.setText("Ghi danh")
        set_role(ok_button, "primary")
        self.buttons.accepted.connect(self._accept_if_valid)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    @staticmethod
    def _money_text(value) -> str:
        return money_text(Decimal(value))

    def _discount_preview_kwargs(self) -> dict:
        if not self.discount_enabled.isChecked():
            return {}
        raw_value = self.discount_value.text().replace(",", "").strip()
        value = Decimal(raw_value) if raw_value else Decimal("0")
        return {
            "discount_type": self.discount_type.currentData(),
            "discount_value": value,
            "discount_source": TuitionDiscountPolicy.SOURCE_MANUAL,
            "discount_reason": self.discount_reason.text().strip() or None,
        }

    def _load_default_preview(self) -> None:
        try:
            preview = self._service.preview_enrollment_pricing(
                self._class_id, student_ids=self._student_ids
            )
            self._mixed_starts = preview["mixed_starts"]
            self.start_session.blockSignals(True)
            self.start_session.setMaximum(preview["class_last_session"])
            self.start_session.setValue(preview["enrolled_from_session"])
            self.start_session.blockSignals(False)
            self._apply_preview(preview)
        except Exception as exc:
            if shown_by_main_window(exc):
                close_unloaded(self)
            else:
                self.error_label.setText(str(exc))
            self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)

    @in_background(locks=False)
    def _on_terms_changed(self) -> Generator:
        # What is shown belongs to the terms before; it cannot be accepted any more.
        self._preview = None
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        yield self._reload_preview

    def _reload_preview(self) -> None:
        try:
            preview = self._service.preview_enrollment_pricing(
                self._class_id,
                enrolled_from_session=self.start_session.value(),
                **self._discount_preview_kwargs(),
            )
            self._apply_preview(preview)
        except Exception as exc:
            self._preview = None
            self.error_label.setText("" if shown_by_main_window(exc) else str(exc))
            self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)

    def _apply_preview(self, preview: dict) -> None:
        self._preview = preview
        self.error_label.setText("")
        self.session_range.setText(
            f"{preview['enrolled_from_session']}–{preview['enrolled_until_session']}"
        )
        self.remaining_sessions.setText(str(preview["planned_sessions"]))
        self.unit_fee.setText(self._money_text(preview["unit_fee"]))
        self.suggested_fee.setText(self._money_text(preview["suggested_agreed_course_fee"]))
        self.discount_amount_label.setText(self._money_text(preview["discount_amount"]))
        self.net_fee.setText(self._money_text(preview["net_course_fee"]))
        self._show_start_note(preview["taught_sessions"])
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(True)

    def _show_start_note(self, taught: list) -> None:
        notes = []
        if taught:
            notes.append(
                f"{len(taught)} buổi đã dạy sẽ tính học phí ngay: "
                f"{', '.join(map(str, taught))}."
            )
        if self._mixed_starts:
            notes.append(
                "Trong các em đã chọn có em vừa hết hợp đồng, nên bắt đầu sớm hơn các em khác. "
                "Hãy ghi danh riêng các em đó để không bỏ trống buổi đã học."
            )
        self.start_note.setText(" ".join(notes))
        self.start_note.setVisible(bool(notes))

    def _update_discount_state(self, enabled: bool) -> None:
        self.discount_type.setEnabled(enabled)
        self.discount_value.setEnabled(enabled)
        self.discount_reason.setEnabled(enabled)
        if not enabled:
            self.discount_value.clear()
            self.discount_reason.clear()

    def _accept_if_valid(self) -> None:
        self.unsaved_line.clear()
        if self._preview is None:
            return
        if self.discount_enabled.isChecked() and self._preview["discount_amount"] > 0:
            if not self.discount_reason.text().strip():
                self.error_label.setText("Hãy nhập lý do giảm giá.")
                return
        self.accept()

    def enrollment_kwargs(self) -> dict:
        if self._preview is None:
            raise EnrollmentValidationError("Chưa tính được học phí của lần ghi danh này.")
        # The service sets the last session, also when a session was cancelled meanwhile.
        result = {"enrolled_from_session": self._preview["enrolled_from_session"]}
        if self.discount_enabled.isChecked():
            result.update(self._discount_preview_kwargs())
        return result
