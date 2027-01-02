# -*- coding: utf-8 -*-
"""Create/edit Income dialog with immutable transaction identity in edit mode."""
import logging
from uuid import uuid4
from datetime import date
from collections.abc import Generator, Iterator
from typing import Optional

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.client.read_ahead import Read
from centermanager.core.based_on import based_on
from centermanager.core.clock import get_clock
from centermanager.core.current_user import get_current_user
from centermanager.core.invoice import INVOICE_CHOICES, INVOICE_CHOICE_MISSING, UNCLASSIFIED_LABEL
from centermanager.core.wallet import WalletMappingError, resolve_wallet
from centermanager.models.income import Income
from centermanager.services.class_service import ClassService
from centermanager.services.income_service import IncomeService, IncomeValidationError
from centermanager.services.tuition_adjustment_service import TuitionAdjustmentValidationError
from centermanager.services.student_service import StudentService
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.components import AutoClearDoubleSpinBox
from centermanager.ui.edit_access import server_mode
from centermanager.ui.finance_workspace.tuition_enrollment_picker import TuitionEnrollmentPicker
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.save_errors import already_recorded_text
from centermanager.ui.unsaved_line import UnsavedLine

logger = logging.getLogger(__name__)


class IncomeFormDialog(AppDialog):
    @staticmethod
    def reads(
        income_service, attachment_service, income_id: Optional[int] = None,
        *, search_for: str = "",
    ) -> Iterator[list[Read]]:
        """What the constructor reads."""
        reads = [
            Read(income_service, "list_student_choices", include_archived=income_id is not None),
            Read(income_service, "list_class_choices"),
        ]
        if income_id is None:
            reads.append(Read(
                income_service, "search_tuition_enrollment_choices", search_for,
                mode="ALL" if search_for else "ACTIVE", limit=20,
            ))
            yield reads
            return
        reads.append(Read(income_service, "get_income", income_id))
        if attachment_service is not None:
            reads.append(Read(attachment_service, "list_attachments", "INCOME", income_id))
        income = (yield reads)[2]
        if income is not None and income.student_id and income.class_id and (
            income.income_type == "Tuition"
        ):
            yield [Read(
                income_service, "list_tuition_enrollments",
                int(income.student_id), int(income.class_id),
            )]

    def __init__(
        self,
        income_service: IncomeService,
        student_service: StudentService,
        class_service: ClassService,
        income_id: Optional[int] = None,
        initial_payment_date: Optional[date] = None,
        parent: Optional[QWidget] = None,
        attachment_service=None,
        *,
        search_for: str = "",
    ) -> None:
        """``search_for``: the code of the student whose contracts are offered first."""
        super().__init__(parent)
        self._search_for = search_for
        self._attachment_service = attachment_service
        self.voucher_widget = None
        self._income_service = income_service
        self._student_service = student_service
        self._class_service = class_service
        self._income_id = income_id
        self._is_edit = income_id is not None
        self._income: Optional[Income] = None
        self._initial_payment_date = initial_payment_date or get_clock().today()
        self._persisted_identity = None
        self._persisted_refs = None
        self._identity_unresolved = False
        self._initial_edit_values = None
        self._credit_only_command_key = f"tuition-credit-only:{uuid4()}"
        self._submission_key = f"income:{uuid4()}"
        self._saved_income_id = None  # primary posting may precede voucher retry
        self._choices_missing = False
        self._is_refund = False

        self.setWindowTitle("Sửa khoản thu" if self._is_edit else "Thêm khoản thu")
        self.setMinimumWidth(620)
        self.setModal(True)

        self._setup_ui()
        if self._choices_missing or self.tuition_picker.not_loaded:
            close_unloaded(self)
        elif self._is_edit:
            self._load_income()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self._form = form

        self.source_combo = QComboBox()
        self.source_combo.addItems(["Từ học sinh", "Nguồn khác"])
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        form.addRow("Nguồn thu *", self.source_combo)

        self.student_combo = QComboBox()
        self._load_students()
        self.student_combo.currentIndexChanged.connect(self._reload_enrollments)
        form.addRow("Học sinh *", self.student_combo)

        self.class_combo = QComboBox()
        self._load_classes()
        self.class_combo.currentIndexChanged.connect(self._reload_enrollments)
        form.addRow("Lớp học *", self.class_combo)

        self.enrollment_combo = QComboBox()
        self.enrollment_combo.setToolTip(
            "Hợp đồng Enrollment mà khoản học phí này thanh toán. "
            "Ngày thu chỉ quyết định kỳ kế toán, không quyết định Enrollment."
        )
        form.addRow("Enrollment học phí *", self.enrollment_combo)

        self.identity_label = QLabel()
        self.identity_label.setWordWrap(True)
        self.identity_label.setVisible(self._is_edit)
        form.addRow("Identity đã lưu", self.identity_label)
        form.labelForField(self.identity_label).setVisible(self._is_edit)

        self.tuition_picker = TuitionEnrollmentPicker(
            self._income_service, self, search_for=self._search_for
        )
        form.addRow("Học phí cho *", self.tuition_picker)

        self.other_source_edit = QLineEdit()
        self.other_source_edit.setPlaceholderText("Ví dụ: Tiền quyên góp, Lãi ngân hàng...")
        self.other_source_edit.setVisible(False)
        form.addRow("Mô tả nguồn khác", self.other_source_edit)

        self.type_combo = QComboBox()
        for value in ["Tuition", "Book", "Robot Kit", "Material", "Other"]:
            self.type_combo.addItem(value)
        self.type_combo.currentTextChanged.connect(self._on_income_type_changed)
        form.addRow("Loại thu *", self.type_combo)

        self.amount_spin = AutoClearDoubleSpinBox(prefix="VND ")
        self.amount_spin.setRange(0.0, 999999999.99)
        form.addRow("Số tiền thực nhận *", self.amount_spin)

        self.credit_enabled = QCheckBox(
            "Có giảm giá / hỗ trợ học phí không phát sinh dòng tiền",
            self,
        )
        self.credit_enabled.toggled.connect(self._update_credit_state)
        form.addRow("Điều chỉnh học phí", self.credit_enabled)

        self.credit_amount_spin = AutoClearDoubleSpinBox(prefix="VND ")
        self.credit_amount_spin.setRange(0.0, 999999999.99)
        form.addRow("Giảm giá / credit", self.credit_amount_spin)

        self.credit_reason_edit = QLineEdit()
        self.credit_reason_edit.setPlaceholderText(
            "Bắt buộc, ví dụ: ưu đãi anh em / học bổng / hỗ trợ"
        )
        form.addRow("Lý do giảm giá", self.credit_reason_edit)
        self._update_credit_state(False)

        self.method_combo = QComboBox()
        self.method_combo.addItem("Cash", "CASH")
        self.method_combo.addItem("Bank", "BANK")
        form.addRow("Wallet *", self.method_combo)

        self.invoice_combo = QComboBox()
        self.invoice_combo.addItem("— Chọn —", None)
        for value, label in INVOICE_CHOICES:
            self.invoice_combo.addItem(label, value)
        form.addRow("Hóa đơn *", self.invoice_combo)

        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd/MM/yyyy")
        initial = self._initial_payment_date
        self.date_edit.setDate(QDate(initial.year, initial.month, initial.day))
        form.addRow("Ngày thu *", self.date_edit)

        # Legacy display metadata only. Canonical Finance period is always
        # resolved by IncomeService from payment_date.
        self.period_combo = QComboBox()
        self.period_combo.addItem("", "")
        current_year = get_clock().today().year
        for year in range(current_year - 1, current_year + 1):
            for month in range(1, 13):
                period = f"Tháng {month}/{year}"
                self.period_combo.addItem(period, period)
        form.addRow("Kỳ thanh toán (ghi chú)", self.period_combo)

        self.received_by_edit = QLineEdit()
        current_user = get_current_user()
        if current_user:
            self.received_by_edit.setText(current_user.full_name)
        self.received_by_edit.setPlaceholderText("Người thu")
        form.addRow("Người thu", self.received_by_edit)

        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("Ghi chú (tùy chọn)")
        form.addRow("Ghi chú", self.note_edit)

        layout.addLayout(form)

        if self._attachment_service is not None:
            # FEAT-004: optional accounting vouchers (D-009).
            from centermanager.ui.finance_workspace.voucher_attachment_widget import VoucherAttachmentWidget
            self.voucher_widget = VoucherAttachmentWidget(
                self._attachment_service, "INCOME", self._income_id, parent=self
            )
            layout.addWidget(self.voucher_widget)
            if not self._is_edit:
                self.voucher_widget.transfer.busy_changed.connect(
                    lambda busy: self.save_btn.setDisabled(busy)
                )

        self.unsaved_line = UnsavedLine(self, reload=self._reload)
        layout.addWidget(self.unsaved_line)

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        self.save_btn = QPushButton("Lưu")
        self.save_btn.setFixedWidth(100)
        self.cancel_btn = QPushButton("Hủy")
        self.cancel_btn.setFixedWidth(100)
        btn_layout.addWidget(self.save_btn)
        btn_layout.addWidget(self.cancel_btn)
        layout.addLayout(btn_layout)

        self.save_btn.clicked.connect(self._save)
        self.cancel_btn.clicked.connect(self.reject)
        self._on_source_changed(0)
        self._reload_enrollments()
        self._update_identity_fields()

    def _set_enrollment_visible(self, visible: bool) -> None:
        self.enrollment_combo.setVisible(visible)
        label = self._form.labelForField(self.enrollment_combo)
        if label is not None:
            label.setVisible(visible)

    def _set_field_visible(self, widget, visible: bool) -> None:
        widget.setVisible(visible)
        label = self._form.labelForField(widget)
        if label is not None:
            label.setVisible(visible)

    def _update_identity_fields(self) -> None:
        is_student = self.source_combo.currentIndex() == 0
        is_tuition = self.type_combo.currentText() == "Tuition"
        use_picker = not self._is_edit and is_student and is_tuition

        self._set_field_visible(self.tuition_picker, use_picker)
        if use_picker and self.tuition_picker.results.count() == 0:
            self.tuition_picker.refresh()
        self._set_field_visible(self.student_combo, is_student and not use_picker)
        self._set_field_visible(self.class_combo, is_student and not use_picker)
        self._set_enrollment_visible(self._is_edit and is_student and is_tuition)

    def _set_credit_fields_visible(self, visible: bool) -> None:
        widgets = (
            self.credit_enabled,
            self.credit_amount_spin,
            self.credit_reason_edit,
        )
        for widget in widgets:
            widget.setVisible(visible)
            label = self._form.labelForField(widget)
            if label is not None:
                label.setVisible(visible)

    def _update_credit_state(self, enabled: bool) -> None:
        self.credit_amount_spin.setEnabled(enabled)
        self.credit_reason_edit.setEnabled(enabled)
        if not enabled:
            self.credit_amount_spin.setValue(0.0)
            self.credit_reason_edit.clear()

    def _on_source_changed(self, index: int) -> None:
        is_student = index == 0
        self.other_source_edit.setVisible(not is_student)
        self._update_identity_fields()

        if not self._is_edit:
            if is_student:
                self.type_combo.setEnabled(True)
                if self.type_combo.currentText() == "Other":
                    self.type_combo.setCurrentText("Tuition")
            else:
                self.type_combo.setCurrentText("Other")
                self.type_combo.setEnabled(False)
        self._reload_enrollments()
        is_tuition_create = (
            not self._is_edit
            and is_student
            and self.type_combo.currentText() == "Tuition"
        )
        self._set_credit_fields_visible(is_tuition_create)

    def _on_income_type_changed(self, income_type: str) -> None:
        if not self._is_edit:
            if income_type == "Other":
                if self.source_combo.currentIndex() != 1:
                    self.source_combo.setCurrentIndex(1)
            elif self.source_combo.currentIndex() != 0:
                self.source_combo.setCurrentIndex(0)
        self._reload_enrollments()
        self._update_identity_fields()
        self._set_credit_fields_visible(
            not self._is_edit
            and self.source_combo.currentIndex() == 0
            and income_type == "Tuition"
        )

    def _load_students(self) -> None:
        try:
            # Names only: the finance role may not open student or class records.
            students = self._income_service.list_student_choices(
                include_archived=self._is_edit
            )
            previous = self.student_combo.blockSignals(True)
            try:
                self.student_combo.clear()
                for student in students:
                    self.student_combo.addItem(
                        f"{student.full_name} ({student.student_code})", student.id
                    )
                if self._persisted_identity is not None and self._persisted_identity[0] is not None:
                    self._select_persisted_identity(
                        self.student_combo, self._persisted_identity[0],
                        self._persisted_refs[0], "Student",
                    )
            finally:
                self.student_combo.blockSignals(previous)
        except Exception as exc:
            logger.exception("Error loading students")
            self._choices_missing = self._choices_missing or shown_by_main_window(exc)

    def _load_classes(self) -> None:
        try:
            classes = self._income_service.list_class_choices()
            previous = self.class_combo.blockSignals(True)
            try:
                self.class_combo.clear()
                for class_obj in classes:
                    self.class_combo.addItem(class_obj.name, class_obj.id)
                if self._persisted_identity is not None and self._persisted_identity[1] is not None:
                    self._select_persisted_identity(
                        self.class_combo, self._persisted_identity[1],
                        self._persisted_refs[1], "Class",
                    )
            finally:
                self.class_combo.blockSignals(previous)
        except Exception as exc:
            logger.exception("Error loading classes")
            self._choices_missing = self._choices_missing or shown_by_main_window(exc)

    @staticmethod
    def _enrollment_label(enrollment) -> str:
        start = enrollment.start_date.strftime("%d/%m/%Y") if enrollment.start_date else "?"
        end = enrollment.end_date.strftime("%d/%m/%Y") if enrollment.end_date else "đang học"
        session_range = ""
        if enrollment.enrolled_from_session is not None:
            session_range = f" | buổi {enrollment.enrolled_from_session}"
            if enrollment.enrolled_until_session is not None:
                session_range += f"–{enrollment.enrolled_until_session}"
        return f"#{enrollment.id} | {enrollment.status} | {start} → {end}{session_range}"

    def _reload_enrollments(self, *_args) -> None:
        is_tuition = (
            self.source_combo.currentIndex() == 0
            and self.type_combo.currentText() == "Tuition"
        )
        self._set_enrollment_visible(self._is_edit and is_tuition)
        if not is_tuition:
            self.enrollment_combo.clear()
            return
        if self._is_edit and self._income is None:
            return  # Read once, when the saved payment is shown.
        if not self._is_edit:
            # Create Tuition uses the search-first Enrollment picker and must not
            # issue legacy Student/Class combo attribution queries in parallel.
            self.enrollment_combo.clear()
            return

        student_id = self.student_combo.currentData()
        class_id = self.class_combo.currentData()
        self.enrollment_combo.clear()
        if not student_id or not class_id:
            self.enrollment_combo.addItem("Chọn học sinh và lớp trước", None)
            self._restore_enrollment_identity()
            return
        try:
            enrollments = self._income_service.list_tuition_enrollments(
                int(student_id), int(class_id)
            )
            if not enrollments:
                self.enrollment_combo.addItem("Không có Enrollment phù hợp", None)
                self._restore_enrollment_identity()
                return
            if len(enrollments) > 1:
                self.enrollment_combo.addItem("— Chọn đúng Enrollment —", None)
            for enrollment in enrollments:
                self.enrollment_combo.addItem(
                    self._enrollment_label(enrollment), enrollment.id
                )
            if len(enrollments) == 1:
                self.enrollment_combo.setCurrentIndex(0)
            self._restore_enrollment_identity()
        except Exception as exc:
            logger.exception("Error loading Tuition enrollment choices")
            self._choices_missing = self._choices_missing or shown_by_main_window(exc)
            self.enrollment_combo.addItem("Không thể tải Enrollment", None)
            self._restore_enrollment_identity()

    def _restore_enrollment_identity(self) -> None:
        if self._persisted_identity is None:
            return
        enrollment_id = self._persisted_identity[2]
        if enrollment_id is None:
            self.enrollment_combo.insertItem(0, "Legacy — chưa đối soát Enrollment", None)
            self.enrollment_combo.setCurrentIndex(0)
            return
        index = self.enrollment_combo.findData(enrollment_id)
        if index < 0:
            linked = self._persisted_refs[2]
            if linked is not None and linked.id == enrollment_id:
                label = self._enrollment_label(linked)
            else:
                label = f"UNRESOLVED Enrollment #{enrollment_id} — không tìm thấy"
            self.enrollment_combo.addItem(label, enrollment_id)
            index = self.enrollment_combo.count() - 1
        self.enrollment_combo.setCurrentIndex(index)

    @staticmethod
    def _identity_text(value) -> str:
        return "—" if value is None else f"#{value}"

    def _select_persisted_identity(self, combo, identity_id, linked, label) -> bool:
        """Append only the exact historical row; never select an unrelated first item."""
        if identity_id is None:
            return False
        index = combo.findData(identity_id)
        if index < 0:
            if linked is not None and linked.id == identity_id:
                status = getattr(linked, "status", "")
                name = (f"{linked.full_name} ({linked.student_code})"
                        if label == "Student" else linked.name)
                suffix = f" [{status}]" if status else ""
                # Not every role receives this column, so it may be absent.
                if vars(linked).get("deleted_at") is not None:
                    suffix += " [archived]"
                combo.addItem(f"{name} · {label} #{identity_id}{suffix}", identity_id)
            else:
                combo.addItem(f"UNRESOLVED {label} #{identity_id} — không tìm thấy", identity_id)
            index = combo.count() - 1
        combo.setCurrentIndex(index)
        return linked is not None and linked.id == identity_id

    def _check_identity_display(self) -> bool:
        if self._persisted_identity is None:
            return False
        student_id, class_id, enrollment_id, income_type = self._persisted_identity
        if self.type_combo.currentText() != income_type:
            return False
        if student_id is None:
            return self.source_combo.currentIndex() == 1 and class_id is None and enrollment_id is None
        if self.source_combo.currentIndex() != 0:
            return False
        if self.student_combo.currentData() != student_id or self.class_combo.currentData() != class_id:
            return False
        if income_type == "Tuition":
            return self.enrollment_combo.currentData() == enrollment_id
        return enrollment_id is None

    def _lock_identity_fields(self) -> None:
        self.source_combo.setEnabled(False)
        self.student_combo.setEnabled(False)
        self.class_combo.setEnabled(False)
        self.enrollment_combo.setEnabled(False)
        self.tuition_picker.setEnabled(False)
        self.type_combo.setEnabled(False)
        self.other_source_edit.setEnabled(False)
        self._set_credit_fields_visible(False)

    def _load_income(self) -> None:
        try:
            self._reload()
        except Exception as exc:
            logger.exception("Error loading income %s for edit", self._income_id)
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi", f"Không thể tải dữ liệu thu nhập: {exc}")
            close_unloaded(self)

    def _reload(self) -> None:
        self._show_income(self._income_service.get_income(self._income_id))
        if self._choices_missing:
            close_unloaded(self)

    def _show_income(self, income: Income) -> None:
        self._income = None
        self._persisted_identity = (
            income.student_id, income.class_id,
            getattr(income, "enrollment_id", None), income.income_type,
        )
        self._persisted_refs = (
            getattr(income, "student", None), getattr(income, "class_", None),
            getattr(income, "enrollment", None),
        )
        if income.student_id is not None:
            self.source_combo.setCurrentIndex(0)
            student_resolved = self._select_persisted_identity(
                self.student_combo, income.student_id, self._persisted_refs[0], "Student"
            )
            class_resolved = self._select_persisted_identity(
                self.class_combo, income.class_id, self._persisted_refs[1], "Class"
            )
        else:
            self.source_combo.setCurrentIndex(1)
            self.other_source_edit.setText(income.note or "")
            student_resolved = class_resolved = True

        type_index = self.type_combo.findText(income.income_type)
        if type_index < 0:
            self.type_combo.addItem(income.income_type)
            type_index = self.type_combo.count() - 1
        self.type_combo.setCurrentIndex(type_index)

        self._is_refund = income.amount < 0
        if self._is_refund:
            # The money of a refund is corrected by voiding it; only its label is edited.
            self.amount_spin.setMinimum(-self.amount_spin.maximum())
            for field in (
                self.amount_spin, self.method_combo, self.date_edit, self.period_combo,
                self.received_by_edit, self.note_edit,
            ):
                field.setEnabled(False)
        self.amount_spin.setValue(float(income.amount))  # Qt spin box is a presentation boundary
        try:
            wallet = resolve_wallet(income.payment_method).value
            method_index = self.method_combo.findData(wallet)
        except WalletMappingError:
            legacy = f"Legacy value requires selection: {income.payment_method}"
            if self.method_combo.findText(legacy) < 0:
                self.method_combo.addItem(legacy, None)
            method_index = self.method_combo.findText(legacy)
        if method_index >= 0:
            self.method_combo.setCurrentIndex(method_index)

        if self.invoice_combo.itemData(0) is None:
            if income.invoice_status is None:
                self.invoice_combo.setItemText(0, UNCLASSIFIED_LABEL)
            else:
                # A label can be corrected, not taken away.
                self.invoice_combo.removeItem(0)
        self.invoice_combo.setCurrentIndex(
            max(0, self.invoice_combo.findData(income.invoice_status))
        )

        self.date_edit.setDate(
            QDate(income.payment_date.year, income.payment_date.month, income.payment_date.day)
        )
        if income.payment_period:
            period_index = self.period_combo.findData(income.payment_period)
            if period_index < 0:
                self.period_combo.addItem(income.payment_period, income.payment_period)
                period_index = self.period_combo.count() - 1
            self.period_combo.setCurrentIndex(period_index)
        else:
            self.period_combo.setCurrentIndex(0)

        self.received_by_edit.setText(income.received_by or "")
        self.note_edit.setText(income.note or "")
        self._income = income
        self._on_source_changed(self.source_combo.currentIndex())
        self._lock_identity_fields()
        enrollment_id = self._persisted_identity[2]
        enrollment_resolved = (
            enrollment_id is None or
            (self._persisted_refs[2] is not None
             and self._persisted_refs[2].id == enrollment_id)
        )
        self._identity_unresolved = not (
            student_resolved and class_resolved and enrollment_resolved
            and self._check_identity_display()
        )
        editable = (
            getattr(income, "status", "ACTIVE") == "ACTIVE"
            and getattr(income, "deleted_at", None) is None
        )
        self.save_btn.setEnabled(not self._identity_unresolved and editable)
        identity = (
            f"Student {self._identity_text(income.student_id)} · "
            f"Class {self._identity_text(income.class_id)} · "
            f"Enrollment {self._identity_text(enrollment_id)}"
        )
        if self._identity_unresolved:
            identity += " — UNRESOLVED; không thể lưu. Xem lịch sử/đối soát trước."
        elif not editable:
            identity += " — Income không ACTIVE; chỉ xem."
        elif income.income_type == "Tuition" and enrollment_id is None:
            identity += " — Legacy chưa đối soát; không tự gán Enrollment."
        else:
            identity += " — Chỉ sửa nội dung giao dịch; đối soát identity qua quy trình riêng."
        self.identity_label.setText(identity)
        self._initial_edit_values = {
            "amount": self.amount_spin.value(),
            "payment_method": self.method_combo.currentData(),
            "invoice_status": self.invoice_combo.currentData(),
            "payment_date": self.date_edit.date().toPython(),
            "payment_period": self.period_combo.currentData(),
            "received_by": self.received_by_edit.text().strip(),
            "note": self.note_edit.text().strip(),
        }

    def _create_identity_payload(self):
        source_type = self.source_combo.currentText()
        if source_type == "Từ học sinh":
            income_type = self.type_combo.currentText()
            enrollment_id = None

            if income_type == "Tuition" and not self._is_edit:
                choice = self.tuition_picker.selected_choice()
                if choice is None:
                    raise IncomeValidationError(
                        "Vui lòng tìm và chọn đúng Enrollment học phí."
                    )
                student_id = choice.student_id
                class_id = choice.class_id
                enrollment_id = choice.enrollment_id
            else:
                student_id = self.student_combo.currentData()
                class_id = self.class_combo.currentData()
                if not student_id or not class_id:
                    raise IncomeValidationError("Vui lòng chọn học sinh và lớp học.")
                if income_type == "Tuition":
                    enrollment_id = self.enrollment_combo.currentData()
                    if enrollment_id is None:
                        raise IncomeValidationError(
                            "Vui lòng chọn đúng Enrollment cho khoản học phí."
                        )

            note = self.note_edit.text().strip() or None
            return student_id, class_id, enrollment_id, income_type, note

        description = self.other_source_edit.text().strip()
        if not description:
            raise IncomeValidationError("Vui lòng nhập mô tả nguồn thu.")
        note = f"Nguồn khác: {description}"
        extra_note = self.note_edit.text().strip()
        if extra_note:
            note += f" ({extra_note})"
        return None, None, None, "Other", note

    @staticmethod
    def _is_credit_only_request(*, amount: float, is_edit: bool,
                                is_student: bool, income_type: str,
                                credit_checked: bool, credit_visible: bool) -> bool:
        """A zero-cash grant is a tuition credit, never an Income transaction."""
        return (
            not is_edit and is_student and income_type == "Tuition"
            and amount == 0 and credit_checked and credit_visible
        )

    @in_background("Đang lưu…", done="Đã lưu", button="save_btn")
    def _save(self) -> Generator:
        # FIN-04: if cash was committed, retry only failed vouchers. Never
        # re-quote an already covered month or create a second ledger entry.
        if not self._is_edit and self._saved_income_id is not None:
            if self._commit_vouchers(self._saved_income_id):
                self.accept()
            return
        if self._is_edit and (
            self._identity_unresolved or not self.save_btn.isEnabled()
            or not self._check_identity_display()
        ):
            QMessageBox.warning(
                self, "Identity chưa an toàn",
                "Identity đã lưu không được giải quyết hoặc hiển thị không khớp. "
                "Mở lại khoản thu hoặc dùng quy trình đối soát được cấp quyền."
            )
            return
        self.unsaved_line.clear()
        amount = self.amount_spin.value()
        is_credit_only = self._is_credit_only_request(
            amount=amount,
            is_edit=self._is_edit,
            is_student=self.source_combo.currentIndex() == 0,
            income_type=self.type_combo.currentText(),
            credit_checked=self.credit_enabled.isChecked(),
            credit_visible=self.credit_enabled.isVisible(),
        )
        if amount <= 0 and not is_credit_only and not self._is_refund:
            QMessageBox.warning(
                self, "Lỗi",
                "Số tiền thực nhận phải lớn hơn 0. Với miễn học phí 100%, "
                "chọn giảm giá / credit, nhập khoản miễn và lý do. "
                "Hợp đồng học phí 0 đồng không cần tạo Income."
            )
            return

        payment_method = self.method_combo.currentData()
        if payment_method is None:
            QMessageBox.warning(
                self, "Wallet required", "Select CASH or BANK before saving this transaction."
            )
            return
        invoice_status = self.invoice_combo.currentData()
        if invoice_status is None and not self._is_edit and not is_credit_only:
            QMessageBox.warning(self, "Lỗi", INVOICE_CHOICE_MISSING)
            return
        payment_date = self.date_edit.date().toPython()
        payment_period = self.period_combo.currentData()
        received_by = self.received_by_edit.text().strip()
        note = self.note_edit.text().strip()

        try:
            if self._is_edit:
                current = {
                    "amount": amount,
                    "payment_method": payment_method,
                    "invoice_status": invoice_status,
                    "payment_date": payment_date,
                    "payment_period": payment_period,
                    "received_by": received_by,
                    "note": note,
                }
                changed = {
                    key: value for key, value in current.items()
                    if value != self._initial_edit_values[key]
                }
                if changed:
                    with based_on(self._income):
                        yield lambda: self._income_service.update_income(
                            income_id=self._income_id, **changed
                        )
            else:
                student_id, class_id, enrollment_id, income_type, create_note = (
                    self._create_identity_payload()
                )
                if (
                    income_type == "Tuition"
                    and self.credit_enabled.isVisible()
                    and self.credit_enabled.isChecked()
                ):
                    credit_amount = self.credit_amount_spin.value()
                    credit_reason = self.credit_reason_edit.text().strip()
                    if credit_amount <= 0:
                        raise IncomeValidationError(
                            "Vui lòng nhập số tiền giảm giá / tuition credit."
                        )
                    if not credit_reason:
                        raise IncomeValidationError(
                            "Vui lòng nhập lý do giảm giá / tuition credit."
                        )
                    if is_credit_only:
                        # No Income, wallet movement or imaginary receipt.
                        credit = yield lambda: self._income_service.create_tuition_credit_only(
                            student_id=int(student_id),
                            class_id=int(class_id),
                            enrollment_id=int(enrollment_id),
                            credit_amount=credit_amount,
                            credit_reason=credit_reason,
                            adjustment_date=payment_date,
                            idempotency_key=self._credit_only_command_key,
                        )
                        if getattr(credit, "already_recorded", False) is True:
                            QMessageBox.information(
                                self, "Đã lưu trước đó", already_recorded_text(credit)
                            )
                        self.accept()
                        return
                    created = yield lambda: self._income_service.create_tuition_payment_with_credit(
                        student_id=int(student_id),
                        class_id=int(class_id),
                        enrollment_id=int(enrollment_id),
                        amount=amount,
                        payment_method=payment_method,
                        invoice_status=invoice_status,
                        payment_date=payment_date,
                        credit_amount=credit_amount,
                        credit_reason=credit_reason,
                        payment_period=payment_period or None,
                        received_by=received_by or None,
                        note=create_note,
                        idempotency_key=self._submission_key,
                    )
                else:
                    created = yield lambda: self._income_service.create_income(
                        student_id=student_id,
                        class_id=class_id,
                        enrollment_id=enrollment_id,
                        amount=amount,
                        income_type=income_type,
                        payment_method=payment_method,
                        invoice_status=invoice_status,
                        payment_date=payment_date,
                        payment_period=payment_period or None,
                        received_by=received_by or None,
                        note=create_note,
                        idempotency_key=self._submission_key,
                    )
                if isinstance(created, tuple):
                    created = created[0]
                self._saved_income_id = getattr(created, "id", None)
                if not self._commit_vouchers(self._saved_income_id):
                    return  # keep original Save key and failed files for retry
            self.accept()
        except (IncomeValidationError, TuitionAdjustmentValidationError) as exc:
            QMessageBox.warning(self, "Lỗi xác thực", str(exc))
        except Exception as exc:
            logger.exception("Error saving income")
            if not self.unsaved_line.explain(exc):
                QMessageBox.critical(self, "Lỗi", "Đã xảy ra lỗi không mong muốn.")

    def _commit_vouchers(self, income_id) -> bool:
        """Whether nothing is missing; in server mode the widget closes the form itself."""
        if self.voucher_widget is None or income_id is None or not self.voucher_widget.has_pending():
            return True
        if server_mode():
            self.voucher_widget.send_pending(
                income_id,
                saved="Khoản thu đã được lưu nhưng còn chứng từ chưa đính kèm được. "
                "Bấm Lưu để gửi tiếp các chứng từ còn thiếu.",
                on_complete=self.accept,
            )
            return False
        errors = self.voucher_widget.commit_pending(income_id)
        if errors:
            QMessageBox.warning(
                self,
                "Chứng từ",
                "Khoản thu đã được lưu nhưng một số chứng từ chưa đính kèm được:\n" + "\n".join(errors),
            )
            return False
        return True
