# -*- coding: utf-8 -*-
"""Shared Enrollment transfer dialog used by Student and Class workspaces."""
from __future__ import annotations

from decimal import Decimal
from collections.abc import Generator, Iterator
from typing import Optional

from PySide6.QtWidgets import (
    QComboBox,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
)

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog
from centermanager.client.read_ahead import Read
from centermanager.models.enrollment import Enrollment
from centermanager.services.enrollment_transfer_service import (
    EnrollmentTransferError,
    EnrollmentTransferService,
)
from centermanager.ui.background_action import in_background
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine
from centermanager.ui.words import money_text


class EnrollmentTransferDialog(AppDialog):
    """One UI contract for transferring an ACTIVE Enrollment to another class."""

    @staticmethod
    def reads(class_service, source_enrollment: Enrollment) -> Iterator[list[Read]]:
        """What the constructor reads."""
        yield [
            Read(class_service, "get_student_enrollments", int(source_enrollment.student_id)),
            Read(class_service, "list_classes"),
        ]

    def __init__(
        self,
        transfer_service: EnrollmentTransferService,
        class_service,
        source_enrollment: Enrollment,
        *,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._transfer_service = transfer_service
        self._class_service = class_service
        self._source = source_enrollment
        self._preview: Optional[dict] = None

        self.setWindowTitle("Chuyển lớp")
        self.setMinimumWidth(520)

        root = QVBoxLayout(self)
        self._form = form = QFormLayout()
        root.addLayout(form)

        self.source_label = QLabel(
            source_enrollment.class_name or f"Lớp #{source_enrollment.class_id}"
        )
        form.addRow("Từ lớp", self.source_label)

        self.target_combo = QComboBox(self)
        self.target_combo.currentIndexChanged.connect(self._on_target_changed)
        form.addRow("Sang lớp", self.target_combo)

        self.source_balance_label = QLabel("—")
        form.addRow("Số dư ở lớp cũ", self.source_balance_label)

        self.available_credit_label = QLabel("—")
        form.addRow("Trả trước còn lại", self.available_credit_label)

        self.target_fee_label = QLabel("—")
        form.addRow("Học phí lớp mới", self.target_fee_label)

        self.kept_discount_label = QLabel("—")
        form.addRow("Giảm giá được giữ", self.kept_discount_label)

        self.net_fee_label = QLabel("—")
        form.addRow("Học phí sau giảm", self.net_fee_label)

        self.override_label = QLabel(
            "Lớp cũ có học phí thỏa thuận riêng. "
            "Lớp mới tính theo giá niêm yết của lớp mới."
        )
        self.override_label.setWordWrap(True)
        form.addRow(self.override_label)
        form.setRowVisible(self.override_label, False)

        self.credit_input = QDoubleSpinBox(self)
        self.credit_input.setDecimals(0)
        self.credit_input.setMinimum(0)
        self.credit_input.setMaximum(0)
        self.credit_input.setSingleStep(10000)
        self.credit_input.setSuffix(" đ")
        form.addRow("Số tiền chuyển theo", self.credit_input)

        self.full_credit_label = QLabel("Toàn bộ số dư trả trước (nếu có) sẽ được chuyển theo")
        self.full_credit_label.setWordWrap(True)
        form.addRow(self.full_credit_label)
        self._show_credit(True)

        self.reason_input = QPlainTextEdit(self)
        self.reason_input.setPlaceholderText("Vì sao chuyển lớp")
        self.reason_input.setMaximumHeight(100)
        form.addRow("Lý do *", self.reason_input)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        root.addWidget(self.error_label)
        self.unsaved_line = UnsavedLine(self)
        root.addWidget(self.unsaved_line)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Ok,
            parent=self,
        )
        self.transfer_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.transfer_button.setText("Chuyển lớp")
        set_role(self.transfer_button, "primary")
        self.transfer_button.clicked.connect(self._submit)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

        self._load_targets()

    def _show_credit(self, visible: bool) -> None:
        """Show the balances, or only that the whole credit moves along."""
        for row in (self.source_balance_label, self.available_credit_label, self.credit_input):
            self._form.setRowVisible(row, visible)
        self._form.setRowVisible(self.full_credit_label, not visible)

    def _credit_withheld(self) -> bool:
        """Whether the server hid the balances from a user without finance.view."""
        return self._preview is not None and self._preview["available_prepaid_credit"] is None

    def _chosen_credit(self) -> Decimal:
        """The entered credit. The box holds whole đồng, so its top means the exact balance."""
        if self.credit_input.value() == self.credit_input.maximum():
            return self._preview["available_prepaid_credit"]
        return Decimal(int(self.credit_input.value()))

    @staticmethod
    def _money_text(value) -> str:
        return money_text(Decimal(str(value or 0)))

    def _load_targets(self) -> None:
        self.target_combo.blockSignals(True)
        self.target_combo.clear()
        self.target_combo.addItem("Chọn lớp", None)

        active_ids = {
            int(item.class_id)
            for item in self._class_service.get_student_enrollments(
                int(self._source.student_id)
            )
            if getattr(item, "status", None) == "ACTIVE"
            and getattr(item, "class_id", None) is not None
        }

        for class_obj in self._class_service.list_classes():
            if class_obj.id in active_ids:
                continue
            if getattr(class_obj, "status", "ACTIVE") != "ACTIVE":
                continue
            self.target_combo.addItem(
                f"{class_obj.name} — {class_obj.course or 'chưa có khóa học'}",
                int(class_obj.id),
            )

        self.target_combo.blockSignals(False)
        self._refresh_preview()

    @in_background(locks=False)
    def _on_target_changed(self) -> Generator:
        yield self._refresh_preview

    def _refresh_preview(self) -> None:
        target_class_id = self.target_combo.currentData()
        self._preview = None
        self.error_label.clear()
        self.source_balance_label.setText("—")
        self.available_credit_label.setText("—")
        self.target_fee_label.setText("—")
        self.kept_discount_label.setText("—")
        self.net_fee_label.setText("—")
        self._form.setRowVisible(self.override_label, False)
        self.credit_input.setMaximum(0)
        self.credit_input.setValue(0)
        self.transfer_button.setEnabled(False)

        if target_class_id is None:
            return

        try:
            preview = self._transfer_service.preview(
                int(self._source.id),
                int(target_class_id),
            )
        except EnrollmentTransferError as exc:
            self.error_label.setText(str(exc))
            return
        except Exception as exc:
            if not shown_by_main_window(exc):
                self.error_label.setText(f"Chưa tính được học phí lớp mới: {exc}")
            return

        self._preview = preview
        self._show_credit(not self._credit_withheld())
        self.target_fee_label.setText(
            f"{self._money_text(preview['agreed_course_fee'])} · "
            f"buổi {preview['enrolled_from_session']}–"
            f"{preview['enrolled_until_session']}"
        )
        self.kept_discount_label.setText(self._money_text(preview["discount_amount"]))
        self.net_fee_label.setText(self._money_text(preview["net_course_fee"]))
        self._form.setRowVisible(self.override_label, preview["source_fee_overridden"])
        if not self._credit_withheld():
            available = int(preview["available_prepaid_credit"])
            self.source_balance_label.setText(
                self._money_text(preview["source_balance"])
            )
            self.available_credit_label.setText(
                self._money_text(preview["available_prepaid_credit"])
            )
            self.credit_input.setMaximum(available)
            self.credit_input.setValue(available)
        self.transfer_button.setEnabled(True)

    @in_background("Đang chuyển…")
    def _submit(self) -> None:
        self.unsaved_line.clear()
        target_class_id = self.target_combo.currentData()
        if target_class_id is None or self._preview is None:
            QMessageBox.warning(self, "Chuyển lớp", "Hãy chọn lớp chuyển sang.")
            return

        reason = self.reason_input.toPlainText().strip()
        if not reason:
            QMessageBox.warning(
                self,
                "Lý do chuyển lớp",
                "Hãy nhập lý do chuyển lớp.",
            )
            return

        if self._credit_withheld():
            credit = dict(transfer_all_credit=True)
        else:
            credit = dict(transferred_credit=self._chosen_credit())
        try:
            yield lambda: self._transfer_service.transfer(
                int(self._source.id),
                int(target_class_id),
                reason=reason,
                **credit,
            )
        except EnrollmentTransferError as exc:
            QMessageBox.warning(self, "Chưa chuyển được", str(exc))
            yield self._refresh_preview
            return
        except Exception as exc:
            self.unsaved_line.explain(exc)
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Chưa chuyển được", str(exc))
            return

        self.accept()


__all__ = ["EnrollmentTransferDialog"]
