from __future__ import annotations

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QInputDialog, QMessageBox, QPushButton,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from centermanager.models.employee_work_registration_period import EmployeeWorkRegistrationPeriod
from centermanager.models.role import RoleDefinitions
from centermanager.services.employee_admin_management_service import (
    EmployeeAdminManagementAccessDeniedError,
    EmployeeAdminManagementValidationError,
)
from centermanager.core.current_user import get_current_user
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.words import EMPLOYEE_STATES, choice_text, work_state_text
from centermanager.ui.background_action import in_background
from centermanager.ui.page_loading import show_change


class AdminEmployeeWorkDataPage(QWidget):
    """Admin-only UI for employee deletion and registration-period overrides."""

    def __init__(
        self,
        *,
        employee_service,
        employee_work_registration_service,
        employee_admin_management_service,
        notification_service,
        parent=None,
    ):
        super().__init__(parent)
        self._notification_service = notification_service
        self._employee_service = employee_service
        self._registration_service = employee_work_registration_service
        self._admin_service = employee_admin_management_service
        self._write_enabled = True
        self._employees = []
        self._registrations = []
        self._period_initialized = False
        self._setup()

    def _setup(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)
        title = QLabel("Nhân viên và đăng ký ca làm")
        set_role(title, "pageTitle")
        root.addWidget(title)
        hint = QLabel("Quản trị viên mở lại được kỳ đã đóng và xóa được dữ liệu nhân viên, đăng ký. Mỗi việc đều cần lý do và được ghi nhật ký.")
        hint.setWordWrap(True)
        set_role(hint, "quiet")
        root.addWidget(hint)
        self._build_employee_section(root)
        self._build_period_section(root)
        root.addStretch()

    def _build_employee_section(self, root):
        header = QHBoxLayout()
        label = QLabel("Nhân viên")
        set_role(label, "sectionTitle")
        header.addWidget(label); header.addStretch()
        self.employee_refresh_btn = QPushButton("Tải lại")
        self.employee_delete_btn = QPushButton("Xóa nhân viên")
        self.employee_delete_btn.setToolTip("Chỉ xóa được nhân viên chưa có lịch làm hay chấm công.")
        header.addWidget(self.employee_refresh_btn); header.addWidget(self.employee_delete_btn)
        root.addLayout(header)
        self.employee_table = QTableWidget(0, 5)
        self.employee_table.setHorizontalHeaderLabels(["Mã", "Họ tên", "Chức vụ", "Tình trạng", "Tài khoản"])
        self.employee_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.employee_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.employee_table.verticalHeader().setVisible(False)
        root.addWidget(self.employee_table, 1)
        self.employee_refresh_btn.clicked.connect(self.refresh_employees)
        self.employee_delete_btn.clicked.connect(self.delete_selected_employee)
        self.employee_table.itemSelectionChanged.connect(self._update_employee_actions)

    def _build_period_section(self, root):
        header = QHBoxLayout()
        label = QLabel("Mở lại kỳ đăng ký")
        set_role(label, "sectionTitle")
        header.addWidget(label); header.addStretch(); header.addWidget(QLabel("Năm"))
        self.year = QSpinBox(); self.year.setRange(2000, 2100); header.addWidget(self.year)
        header.addWidget(QLabel("Tháng"))
        self.month = QComboBox()
        for value in range(1, 13): self.month.addItem(f"{value:02d}", value)
        header.addWidget(self.month)
        self.period_refresh_btn = QPushButton("Xem kỳ")
        self.reopen_period_btn = QPushButton("Mở lại kỳ đã đóng")
        header.addWidget(self.period_refresh_btn); header.addWidget(self.reopen_period_btn)
        root.addLayout(header)
        self.period_status = QLabel("Kỳ: —")
        set_role(self.period_status, "strong")
        self._shown_period_status = None
        root.addWidget(self.period_status)
        self.registration_table = QTableWidget(0, 5)
        self.registration_table.setHorizontalHeaderLabels(["Nhân viên", "Mã", "Tình trạng", "Số ca", "Số đăng ký"])
        self.registration_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.registration_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.registration_table.verticalHeader().setVisible(False)
        root.addWidget(self.registration_table, 1)
        actions = QHBoxLayout(); actions.addStretch()
        self.registration_delete_btn = QPushButton("Xóa đăng ký")
        self.registration_delete_btn.setToolTip("Xóa đăng ký đã chọn. Nhật ký vẫn còn.")
        actions.addWidget(self.registration_delete_btn); root.addLayout(actions)
        self.period_refresh_btn.clicked.connect(self.refresh_period)
        self.month.currentIndexChanged.connect(self.refresh_period)
        self.year.valueChanged.connect(self.refresh_period)
        self.reopen_period_btn.clicked.connect(self.reopen_period)
        self.registration_delete_btn.clicked.connect(self.delete_selected_registration)
        self.registration_table.itemSelectionChanged.connect(self._update_registration_actions)

    @staticmethod
    def _is_admin():
        user = get_current_user()
        return bool(user and getattr(getattr(user, "role", None), "name", None) == RoleDefinitions.ADMIN)

    def set_write_enabled(self, enabled):
        self._write_enabled = bool(enabled)
        self._update_employee_actions(); self._update_registration_actions()
        self.reopen_period_btn.setEnabled(self._write_enabled and self._is_admin() and self._period_is_closed())

    def _period_is_closed(self):
        return self._shown_period_status == EmployeeWorkRegistrationPeriod.STATUS_CLOSED

    def _selected_employee(self):
        rows = self.employee_table.selectionModel().selectedRows()
        if not rows: return None
        row = rows[0].row()
        return self._employees[row] if 0 <= row < len(self._employees) else None

    def _selected_registration(self):
        rows = self.registration_table.selectionModel().selectedRows()
        if not rows: return None
        row = rows[0].row()
        return self._registrations[row] if 0 <= row < len(self._registrations) else None

    def _update_employee_actions(self):
        self.employee_delete_btn.setEnabled(self._write_enabled and self._is_admin() and self._selected_employee() is not None)

    def _update_registration_actions(self):
        self.registration_delete_btn.setEnabled(self._write_enabled and self._is_admin() and self._selected_registration() is not None)

    def refresh(self):
        if not self._period_initialized:
            self._set_default_period()
        self.refresh_employees()
        self.refresh_period()

    def refresh_employees(self):
        try:
            self._employees = self._employee_service.list_visible_employees()
            self.employee_table.setRowCount(0)
            for employee in self._employees:
                row = self.employee_table.rowCount(); self.employee_table.insertRow(row)
                values = [employee.employee_code or "-", employee.full_name or "-", employee.position or "-", choice_text(EMPLOYEE_STATES, employee.employment_status), employee.user.username if employee.user else "Chưa có"]
                for column, value in enumerate(values): self.employee_table.setItem(row, column, QTableWidgetItem(str(value)))
            self._update_employee_actions()
        except Exception as exc:
            self._employees = []; self.employee_table.setRowCount(0)
            QMessageBox.warning(self, "Nhân viên", f"Chưa tải được nhân viên.\n\n{exc}")

    def _set_default_period(self):
        year, month = self._registration_service.next_month()
        with QSignalBlocker(self.year), QSignalBlocker(self.month):
            self.year.setValue(year)
            self.month.setCurrentIndex(month - 1)
        self._period_initialized = True

    def refresh_period(self):
        year, month = self.year.value(), self.month.currentData()
        if month is None: return
        try:
            period = self._registration_service.get_period(year, month)
            status = getattr(period, "status", EmployeeWorkRegistrationPeriod.STATUS_OPEN)
            self._shown_period_status = status
            self.period_status.setText(f"Kỳ: {month:02d}/{year} · {work_state_text(status)}")
            self.reopen_period_btn.setEnabled(self._write_enabled and self._is_admin() and status == EmployeeWorkRegistrationPeriod.STATUS_CLOSED)
            self._registrations = self._registration_service.list_all(year, month)
            self.registration_table.setRowCount(0)
            for registration in self._registrations:
                row = self.registration_table.rowCount(); self.registration_table.insertRow(row)
                employee = getattr(registration, "employee", None)
                values = [getattr(employee, "full_name", "-") or "-", getattr(employee, "employee_code", "-") or "-", work_state_text(registration.status), str(len(registration.blocks)), str(registration.id)]
                for column, value in enumerate(values): self.registration_table.setItem(row, column, QTableWidgetItem(str(value)))
            self._update_registration_actions()
        except Exception as exc:
            self._registrations = []; self.registration_table.setRowCount(0); self.reopen_period_btn.setEnabled(False)
            QMessageBox.warning(self, "Kỳ đăng ký", f"Chưa tải được kỳ đăng ký.\n\n{exc}")

    @staticmethod
    def _ask_reason(parent, title, prompt):
        reason, accepted = QInputDialog.getText(parent, title, prompt)
        reason = reason.strip() if accepted else ""
        return reason if accepted and reason else None

    @in_background("Đang xóa…")
    def delete_selected_employee(self):
        if not self._write_enabled or not self._is_admin(): return
        employee = self._selected_employee()
        if employee is None: return
        reason = self._ask_reason(self, "Xóa nhân viên", "Lý do xóa nhân viên này:")
        if not reason: return
        confirm = QMessageBox.question(self, "Xóa nhân viên", f"Xóa nhân viên {employee.employee_code} — {employee.full_name}?\n\nNhân viên đã có lịch làm hay chấm công thì không xóa được.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if confirm != QMessageBox.StandardButton.Yes: return
        try:
            yield lambda: self._admin_service.delete_employee(employee.id, reason=reason)
            show_change(self, self.refresh_employees); self._notify("Đã xóa nhân viên.", "success")
        except (EmployeeAdminManagementAccessDeniedError, EmployeeAdminManagementValidationError) as exc:
            QMessageBox.warning(self, "Xóa nhân viên", str(exc))
        except Exception as exc:
            QMessageBox.critical(self, "Xóa nhân viên", f"Chưa xóa được nhân viên.\n\n{exc}")

    @in_background("Đang mở lại…")
    def reopen_period(self):
        if not self._write_enabled or not self._is_admin(): return
        year, month = self.year.value(), self.month.currentData()
        reason = self._ask_reason(self, "Mở lại kỳ đăng ký", "Lý do mở lại kỳ đã đóng:")
        if not reason: return
        confirm = QMessageBox.question(self, "Mở lại kỳ đăng ký", f"Mở lại kỳ {month:02d}/{year}?\n\nTình trạng của từng đăng ký giữ nguyên; bản nháp sửa lại được khi kỳ đang mở.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if confirm != QMessageBox.StandardButton.Yes: return
        try:
            yield lambda: self._admin_service.reopen_period(year, month, reason=reason)
            show_change(self, self.refresh_period); self._notify("Đã mở lại kỳ đăng ký.", "success")
        except (EmployeeAdminManagementAccessDeniedError, EmployeeAdminManagementValidationError) as exc:
            QMessageBox.warning(self, "Mở lại kỳ đăng ký", str(exc))
        except Exception as exc:
            QMessageBox.critical(self, "Mở lại kỳ đăng ký", f"Chưa mở lại được kỳ đăng ký.\n\n{exc}")

    @in_background("Đang xóa…")
    def delete_selected_registration(self):
        if not self._write_enabled or not self._is_admin(): return
        registration = self._selected_registration()
        if registration is None: return
        reason = self._ask_reason(self, "Xóa đăng ký", "Lý do xóa đăng ký này:")
        if not reason: return
        confirm = QMessageBox.question(self, "Xóa đăng ký", f"Xóa đăng ký số {registration.id}?\n\nCác ca trong đăng ký cũng bị xóa. Nhật ký vẫn còn.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if confirm != QMessageBox.StandardButton.Yes: return
        try:
            yield lambda: self._admin_service.delete_registration(registration.id, reason=reason)
            show_change(self, self.refresh_period); self._notify("Đã xóa đăng ký.", "success")
        except (EmployeeAdminManagementAccessDeniedError, EmployeeAdminManagementValidationError) as exc:
            QMessageBox.warning(self, "Xóa đăng ký", str(exc))
        except Exception as exc:
            QMessageBox.critical(self, "Xóa đăng ký", f"Chưa xóa được đăng ký.\n\n{exc}")

    def _notify(self, message, level="info"):
        if self._notification_service is not None: self._notification_service.notify(message, level)
