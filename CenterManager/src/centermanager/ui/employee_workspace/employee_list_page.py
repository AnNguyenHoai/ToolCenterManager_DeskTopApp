from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialogButtonBox, QFileDialog, QInputDialog,
    QFormLayout, QGroupBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QTabWidget,
    QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from centermanager.core.capabilities import Capability
from centermanager.core.data_areas import DataArea
from centermanager.models.employee import Employee
from centermanager.services.employee_service import (
    EmployeeAccessDeniedError, EmployeeNotFoundError, EmployeeServiceError,
)
from centermanager.services.employee_admin_management_service import (
    EmployeeAdminManagementAccessDeniedError,
    EmployeeAdminManagementValidationError,
)
from centermanager.models.role import RoleDefinitions
from centermanager.core.based_on import based_on
from centermanager.core.current_user import get_current_user
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.foundation import AppDialog, Button, ButtonVariant, ComponentSize, Tabs, Toolbar
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.file_transfer import SAVE_AS_LABEL, FileTransfer, opens_directly
from centermanager.ui.new_data_line import NewDataLine
from centermanager.ui.optional_date import OptionalDateEdit
from centermanager.ui.page_loading import Read, reads_in_background, refresh_page, show_change
from centermanager.ui.remote_errors import (
    NOT_LOADED_TITLE, show_not_loaded, shown_by_main_window,
)
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared import DataTable, EntityHeader, SearchToolbar, TableDensity
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.shared.sorting import sorted_records
from centermanager.ui.unsaved_line import UnsavedLine

logger = logging.getLogger(__name__)

EMPLOYEE_GONE_TEXT = "Hồ sơ nhân viên này không còn trong dữ liệu. Có thể người khác vừa xóa."


class EmployeeProfileDialog(AppDialog):
    """Employee profile page.

    The class name is retained for backwards compatibility, but management
    profiles are embedded as a normal QWidget inside Employee Workspace.
    """

    SHOWN_AREAS = frozenset({DataArea.EMPLOYEES})
    # For the question before the user closes the app or signs out.
    UNSAVED_INPUT_TEXT = "Hồ sơ nhân viên đã nhập nhưng chưa lưu"

    profile_saved = Signal()
    back_requested = Signal()

    def __init__(
        self, service, document_service, schedule_service, working_time_service,
        employee, parent=None, self_mode=False, editable=True, embedded=False
    ):
        super().__init__(parent)
        self.s = service
        self.ds = document_service
        self.ss = schedule_service
        self.wts = working_time_service
        self.employee = employee
        self.self_mode = bool(self_mode)
        self.editable = bool(editable)
        self.embedded = bool(embedded)

        if self.embedded:
            self.setWindowFlags(Qt.WindowType.Widget)

        self.setWindowTitle("My Employee Profile" if self.self_mode else "Employee Profile")
        self.setMinimumSize(900, 620)
        self._setup_ui()
        self._load()

    def _setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        self.entity_header = EntityHeader(
            icon="employee",
            parent=self,
        )
        self.header = self.entity_header.title_label
        self.subheader = self.entity_header.subtitle_label
        self.status_badge = self.entity_header.status_label

        if self.embedded:
            self.back_btn = Button(
                "Employees",
                variant=ButtonVariant.GHOST,
                size=ComponentSize.SMALL,
                parent=self.entity_header,
            )
            self.back_btn.clicked.connect(self.back_requested.emit)
            self.entity_header.add_action(self.back_btn)
        root.addWidget(self.entity_header)

        self.tabs = Tabs(self)
        root.addWidget(self.tabs, 1)
        self.unsaved_line = UnsavedLine(self, reload=self._reload)
        root.addWidget(self.unsaved_line)
        # For the profile in a window of its own; a page uses the line of the main window.
        self.new_data_line = NewDataLine(
            self, has_unsaved_input=self.has_unsaved_input, reload=self.load_new_version,
        )
        root.addWidget(self.new_data_line)

        self._build_overview_tab()
        self._build_schedule_tab()
        self._build_working_time_tab()
        self._build_documents_tab()

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel
        )
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        if not self.embedded:
            root.addWidget(self.buttons)
        else:
            # Embedded page uses the global WRITE state; keep a compact save bar.
            self.save_bar = QHBoxLayout()
            self.save_bar.addStretch()
            self.save_btn = Button(
                "Save Changes",
                variant=ButtonVariant.PRIMARY,
                size=ComponentSize.SMALL,
                parent=self,
            )
            self.cancel_btn = Button(
                "Reset",
                variant=ButtonVariant.SECONDARY,
                size=ComponentSize.SMALL,
                parent=self,
            )
            self.save_btn.clicked.connect(self.save)
            self.cancel_btn.clicked.connect(self._show_employee)
            self.save_bar.addWidget(self.cancel_btn)
            self.save_bar.addWidget(self.save_btn)
            root.addLayout(self.save_bar)

    def _build_overview_tab(self):
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(8, 12, 8, 8)
        root.setSpacing(14)

        personal = QGroupBox("Personal Information")
        grid = QGridLayout(personal)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)

        self.code = QLabel("-")
        self.name = QLineEdit()
        self.dob = OptionalDateEdit(suggest=lambda: date(2000, 1, 1))
        self.gender = QLineEdit()
        self.phone = QLineEdit()
        self.email = QLineEdit()
        self.address = QTextEdit()
        self.address.setMinimumHeight(72)

        self._add_field(grid, 0, 0, "Employee Code", self.code, 1)
        self._add_field(grid, 0, 2, "Full Name", self.name, 3)
        self._add_field(grid, 1, 0, "Date of Birth", self.dob, 1)
        self._add_field(grid, 1, 2, "Gender", self.gender, 3)
        self._add_field(grid, 2, 0, "Phone", self.phone, 1)
        self._add_field(grid, 2, 2, "Email", self.email, 3)
        self._add_field(grid, 3, 0, "Address", self.address, 1)
        grid.addWidget(self.address, 3, 1, 1, 5)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        grid.setColumnStretch(5, 1)
        root.addWidget(personal)

        employment = QGroupBox("Employment Information")
        eg = QGridLayout(employment)
        eg.setHorizontalSpacing(18)
        eg.setVerticalSpacing(10)
        self.department = QLineEdit()
        self.position = QLineEdit()
        self.status = QComboBox()
        self.status.addItems(sorted(Employee.VALID_STATUSES))
        self.hire = OptionalDateEdit()

        self._add_field(eg, 0, 0, "Department", self.department, 1)
        self._add_field(eg, 0, 2, "Position", self.position, 3)
        self._add_field(eg, 1, 0, "Status", self.status, 1)
        self._add_field(eg, 1, 2, "Hire Date", self.hire, 3)
        for col in (1, 3, 5):
            eg.setColumnStretch(col, 1)
        root.addWidget(employment)

        root.addStretch()
        self.tabs.addTab(page, "Overview")

    @staticmethod
    def _add_field(grid, row, label_col, label, widget, span=1):
        label_widget = QLabel(label)
        label_widget.setStyleSheet("font-weight: 600;")
        grid.addWidget(label_widget, row, label_col, 1, 1)
        if span == 1:
            grid.addWidget(widget, row, label_col + 1, 1, 1)
        else:
            grid.addWidget(widget, row, label_col + 1, 1, span)

    def _build_schedule_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 12, 8, 8)
        title = QLabel("Expected working schedule")
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        hint = QLabel("Weekly rules and date-specific exceptions.")
        hint.setStyleSheet("color: #68737d;")
        layout.addWidget(title)
        layout.addWidget(hint)
        from centermanager.ui.employee_workspace.employee_schedule_widget import EmployeeScheduleWidget
        self.schedule_widget = EmployeeScheduleWidget(
            self.ss, self.employee, editable=self.editable and not self.self_mode, parent=page
        )
        layout.addWidget(self.schedule_widget, 1)
        self.tabs.addTab(page, "Schedule")

    def _build_working_time_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 12, 8, 8)
        title = QLabel("Actual working time")
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        hint = QLabel("Recorded attendance and approved working-time entries.")
        hint.setStyleSheet("color: #68737d;")
        layout.addWidget(title)
        layout.addWidget(hint)
        from centermanager.ui.employee_workspace.employee_working_time_widget import EmployeeWorkingTimeWidget
        self.working_time_widget = EmployeeWorkingTimeWidget(
            self.wts,
            self.employee,
            editable=self.editable and not self.self_mode,
            management=not self.self_mode,
            parent=page,
        )
        layout.addWidget(self.working_time_widget, 1)
        self.tabs.addTab(page, "Attendance")

    def _build_documents_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 12, 8, 8)

        documents = QGroupBox("Documents")
        documents_layout = QVBoxLayout(documents)
        documents_layout.setContentsMargins(12, 14, 12, 12)
        title = QLabel("Employee Documents")
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        hint = QLabel("CV and supporting documents are stored with this employee profile.")
        hint.setStyleSheet("color: #68737d;")
        documents_layout.addWidget(title)
        documents_layout.addWidget(hint)

        self.docs = QListWidget()
        self.docs.setMinimumHeight(160)
        documents_layout.addWidget(self.docs, 1)

        actions = QHBoxLayout()
        self.upload_btn = Button(
            "Upload / Replace CV",
            variant=ButtonVariant.SECONDARY,
            size=ComponentSize.SMALL,
            parent=documents,
        )
        self.open_btn = Button(
            "Open Selected",
            variant=ButtonVariant.GHOST,
            size=ComponentSize.SMALL,
            parent=documents,
        )
        self.save_as_btn = Button(
            SAVE_AS_LABEL,
            variant=ButtonVariant.GHOST,
            size=ComponentSize.SMALL,
            parent=documents,
        )
        self.save_as_btn.setVisible(server_mode())
        actions.addWidget(self.upload_btn)
        actions.addWidget(self.open_btn)
        actions.addWidget(self.save_as_btn)
        actions.addStretch()
        documents_layout.addLayout(actions)
        self.transfer = FileTransfer(self, title="Document")
        self.transfer.busy_changed.connect(lambda _busy: self._set_file_buttons())
        documents_layout.addWidget(self.transfer)
        layout.addWidget(documents, 1)
        self.upload_btn.clicked.connect(self.upload_cv)
        self.open_btn.clicked.connect(self.open_selected)
        self.save_as_btn.clicked.connect(self.save_selected_as)
        self.docs.currentItemChanged.connect(lambda *_items: self._set_file_buttons())
        self.tabs.addTab(page, "Documents")

    def _load(self):
        self._show_employee()
        self._load_documents()
        if hasattr(self, "schedule_widget"):
            self.schedule_widget.refresh()
        if hasattr(self, "working_time_widget"):
            self.working_time_widget.refresh()

    def _show_employee(self):
        """Fill the form with ``employee`` as it is known here."""
        e = self.employee
        self.entity_header.set_identity(
            title=e.full_name or "Employee",
            identifier=e.employee_code or "-",
            subtitle=(
                f"{e.position or 'Position not set'}  •  "
                f"{e.department or 'Department not set'}"
            ),
            status=e.employment_status or "UNKNOWN",
        )
        self.code.setText(e.employee_code or "-")
        self.name.setText(e.full_name or "")
        self.dob.set_value(e.date_of_birth)
        self.gender.setText(e.gender or "")
        self.phone.setText(e.phone or "")
        self.email.setText(e.email or "")
        self.address.setPlainText(e.address or "")
        self.department.setText(e.department or "")
        self.position.setText(e.position or "")
        self.status.setCurrentText(e.employment_status or Employee.STATUS_ACTIVE)
        self.hire.set_value(e.hire_date)
        self._loaded_payload = self._payload()
        self._apply_edit_state()
        if hasattr(self, "schedule_widget"):
            self.schedule_widget.employee = e
        if hasattr(self, "working_time_widget"):
            self.working_time_widget.employee = e

    def _reload(self):
        self.employee = self.s.get_employee(self.employee.id)
        self._load()

    def has_unsaved_input(self):
        return self.editable and self._payload() != self._loaded_payload

    def load_new_version(self):
        self._reload()
        self.unsaved_line.clear()

    def _apply_edit_state(self):
        personal_widgets = (
            self.name, self.dob, self.gender, self.phone, self.email, self.address
        )
        employment_widgets = (
            self.department, self.position, self.status, self.hire
        )
        for widget in personal_widgets + employment_widgets:
            widget.setEnabled(self.editable)
        self.code.setEnabled(False)

        if self.self_mode:
            for widget in employment_widgets:
                widget.setEnabled(False)

        if hasattr(self, "schedule_widget"):
            self.schedule_widget.set_editable(self.editable and not self.self_mode)
        if hasattr(self, "working_time_widget"):
            self.working_time_widget.set_editable(self.editable and not self.self_mode)

        self._set_file_buttons()
        if hasattr(self, "save_btn"):
            self.save_btn.setEnabled(self.editable)
            self.cancel_btn.setEnabled(True)

    def _load_documents(self):
        selected = self._selected_document()
        self.docs.clear()
        unreadable = False
        try:
            for doc in self.ds.list_documents(self.employee.id):
                item = QListWidgetItem()
                item.setText(f"{doc.original_filename}\n{doc.document_type}")
                item.setData(Qt.ItemDataRole.UserRole, doc)
                self.docs.addItem(item)
                if selected is not None and selected.id == doc.id:
                    self.docs.setCurrentItem(item)
        except Exception as exc:
            logger.exception("Failed to load employee documents: employee_id=%s", self.employee.id)
            unreadable = shown_by_main_window(exc)
        self._set_file_buttons()
        if unreadable:
            self.docs.addItem(NOT_LOADED_TITLE)
            self.open_btn.setEnabled(False)

    def _set_file_buttons(self):
        """What may be done with the files now; who may add one is known from D-019."""
        free = not self.transfer.busy
        self.upload_btn.setEnabled(self.editable and free)
        restrict(
            self.upload_btn,
            capability=(
                Capability.EMPLOYEE_UPDATE_SELF if self.self_mode else Capability.EMPLOYEE_UPDATE
            ),
        )
        document = self._selected_document()
        if not server_mode():
            self.open_btn.setEnabled(self.docs.count() > 0)
            return
        self.save_as_btn.setEnabled(free and document is not None)
        self.open_btn.setEnabled(
            free and document is not None and opens_directly(document.original_filename)
        )

    def _selected_document(self):
        item = self.docs.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _payload(self):
        data = {
            "full_name": self.name.text().strip(),
            "date_of_birth": self.dob.value(),
            "gender": self.gender.text().strip(),
            "phone": self.phone.text().strip(),
            "email": self.email.text().strip(),
            "address": self.address.toPlainText().strip(),
        }
        if not self.self_mode:
            data.update({
                "department": self.department.text().strip(),
                "position": self.position.text().strip(),
                "employment_status": self.status.currentText(),
                "hire_date": self.hire.value(),
            })
        return data

    def _agreed_to_lock_the_account(self) -> bool:
        """Ask before the end of the employment also ends the access to the app."""
        account = self.employee.user
        if (
            self.self_mode
            or self.status.currentText() != Employee.STATUS_TERMINATED
            or account is None
            or not account.is_active
        ):
            return True
        now = (
            "Người này không đăng nhập được nữa, và mọi phiên đang mở của họ bị kết thúc ngay."
            if server_mode() else "Người này không đăng nhập được nữa."
        )
        return QMessageBox.question(
            self, "Nghỉ việc và khóa tài khoản",
            f"Lưu trạng thái nghỉ việc (TERMINATED) cho {self.employee.full_name}?\n\n"
            f"Tài khoản “{account.username}” sẽ bị khóa cùng lúc. {now}\n\n"
            "Sau này nếu chuyển lại đang làm (ACTIVE), tài khoản vẫn khóa cho tới khi quản "
            "trị viên kích hoạt lại trong trang quản trị người dùng.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    @in_background("Đang lưu…", done="Đã lưu")
    def save(self):
        if not self.editable or not self._agreed_to_lock_the_account():
            return
        self.unsaved_line.clear()
        try:
            if hasattr(self, "buttons"):
                self.buttons.setEnabled(False)
            if hasattr(self, "save_btn"):
                self.save_btn.setEnabled(False)
            with based_on(self.employee):
                saved = yield lambda: self.s.update_employee(self.employee.id, **self._payload())
            # The form shows the saved values, not the ones it was opened with.
            self.employee = saved or self.employee
            if self.embedded:
                self.profile_saved.emit()
                self._show_employee()
            else:
                self.accept()
        except Exception as exc:
            logger.exception("Failed to save employee profile: employee_id=%s", self.employee.id)
            if not self.unsaved_line.explain(exc):
                QMessageBox.critical(
                    self, "Could not save employee",
                    f"The profile could not be saved.\n\nReason: {exc}\n\nSee application log for technical details."
                )
            if hasattr(self, "buttons"):
                self.buttons.setEnabled(True)
            if hasattr(self, "save_btn"):
                self.save_btn.setEnabled(self.editable)

    def upload_cv(self):
        if not self.editable or self.transfer.busy:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Select CV", "", "Documents (*.pdf *.doc *.docx);;All files (*)"
        )
        if not path:
            return
        employee = self.employee

        def uploaded(_document):
            if self.employee.id == employee.id:
                show_change(self, self._load_documents)

        self.transfer.upload(
            f"“{Path(path).name}” của {employee.employee_code}",
            lambda: self.ds.upload(employee, path, "CV"),
            uploaded,
        )

    def open_selected(self):
        document = self._selected_document()
        if document is not None:
            self.transfer.open(document.original_filename, self._fetch(document))

    def save_selected_as(self):
        document = self._selected_document()
        if document is not None:
            self.transfer.save_as(document.original_filename, self._fetch(document))

    def _fetch(self, document):
        return lambda: self.ds.open_document(document.employee_id, document.id)


_SORT_VALUES = {
    "code": lambda employee: employee.employee_code,
    "name": lambda employee: employee.full_name,
    "position": lambda employee: employee.position,
    "department": lambda employee: employee.department,
    "phone": lambda employee: employee.phone,
    "status": lambda employee: employee.employment_status,
    "hire_date": lambda employee: employee.hire_date,
    "account": lambda employee: employee.user.username if employee.user else None,
}


class EmployeeListPage(QWidget):
    SHOWN_AREAS = frozenset({DataArea.EMPLOYEES})

    def __init__(self, service, document_service, schedule_service, working_time_service, permission_service, parent=None, *, admin_management_service):
        super().__init__(parent)
        self.s = service
        self.ds = document_service
        self.ss = schedule_service
        self.wts = working_time_service
        self.ps = permission_service
        self._admin_service = admin_management_service
        self._selected_employee_id = None
        # Global WRITE mode is OFF until MainWindow grants it.
        self.write_enabled = False
        self._profile_opener = None
        self._opens_by_id = None
        self.rows = []
        self.filtered = []
        self._sort_key = None
        self._sort_ascending = True
        self._setup()
        self.refresh()

    def _setup(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        toolbar = Toolbar(self)
        self.search_bar = SearchToolbar(
            placeholder="Search code, name, phone, email...",
            filters=[
                {
                    "key": "status",
                    "label": "Status",
                    "options": [
                        status.replace("_", " ").title()
                        for status in sorted(Employee.VALID_STATUSES)
                    ],
                },
            ],
            parent=toolbar,
        )
        self.search_bar.search_changed.connect(self.apply)
        self.search_bar.filters_changed.connect(lambda _filters: self.apply())
        toolbar.add_widget(self.search_bar, align="start")

        # Compatibility aliases used by existing filtering logic.
        self.search = self.search_bar.search_input
        self.filter = self.search_bar.filter_controls["status"]

        self.count_label = QLabel("0 employees", toolbar)
        toolbar.add_widget(self.count_label, align="end")
        self.refresh_btn = toolbar.add_action(
            "Refresh", lambda: refresh_page(self), variant=ButtonVariant.SECONDARY
        )
        self.delete_btn = toolbar.add_action(
            "Delete Employee", self.delete_selected, variant=ButtonVariant.DANGER
        )
        self.delete_btn.setToolTip(
            "Delete an employee only when no operational history exists."
        )
        layout.addWidget(toolbar)

        self.table = DataTable(
            [
                {"key": "code", "label": "Code", "sortable": True},
                {"key": "name", "label": "Name", "sortable": True},
                {"key": "position", "label": "Position", "sortable": True},
                {"key": "department", "label": "Department", "sortable": True},
                {"key": "phone", "label": "Phone", "sortable": True},
                {"key": "status", "label": "Status", "sortable": True},
                {"key": "hire_date", "label": "Hire Date", "sortable": True},
                {"key": "account", "label": "Account", "sortable": True},
            ],
            page_size=20,
            density=TableDensity.COMPACT,
            empty_title="No employees found",
            empty_message="Employee records matching the current view will appear here.",
        )
        self.table.sort_requested.connect(self._on_sort)
        offer_row_actions(self.table, self._row_actions)
        self.table.selection_changed.connect(self._on_selection_changed)
        layout.addWidget(self.table, 1)

    @staticmethod
    def _is_admin():
        user = get_current_user()
        return bool(user and getattr(getattr(user, "role", None), "name", None) == RoleDefinitions.ADMIN)

    def set_profile_opener(self, callback, by_id=None):
        """``by_id`` reads the employee itself, in the background."""
        self._profile_opener = callback
        self._opens_by_id = by_id

    def set_write_enabled(self, enabled):
        self.write_enabled = bool(enabled)
        self._update_actions()

    def _on_selection_changed(self, rows):
        self._selected_employee_id = None
        for row in rows:
            data_index = self.table.data_index_for_visible_row(row)
            if 0 <= data_index < len(self.filtered):
                self._selected_employee_id = self.filtered[data_index].get("_id")
                break
        self._update_actions()

    def _update_actions(self):
        self.delete_btn.setEnabled(
            self.write_enabled and self._is_admin() and self._selected_employee_id is not None
        )

    @in_background("Đang xóa…")
    def delete_selected(self):
        if not self.write_enabled or not self._is_admin():
            return
        employee_id = self._selected_employee_id
        if employee_id is None:
            return
        employee = next((e for e in self.rows if e.id == employee_id), None)
        if employee is None:
            return
        reason, accepted = QInputDialog.getText(
            self, "Delete Employee", "Reason for deleting this employee:"
        )
        if not accepted or not reason.strip():
            return
        if QMessageBox.question(
            self,
            "Confirm Employee Deletion",
            f"Delete employee {employee.employee_code} — {employee.full_name}?\n\n"
            "Employees with operational history cannot be hard-deleted and will be rejected.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            yield lambda: self._admin_service.delete_employee(employee_id, reason=reason.strip())
            show_change(self, self.refresh)
            QMessageBox.information(self, "Employee", "Employee deleted successfully.")
        except (EmployeeAdminManagementAccessDeniedError, EmployeeAdminManagementValidationError) as exc:
            QMessageBox.warning(self, "Delete Employee", str(exc))
        except Exception as exc:
            logger.exception("Failed to delete employee: employee_id=%s", employee_id)
            if shown_by_main_window(exc):
                return
            QMessageBox.critical(self, "Delete Employee", f"Could not delete employee.\n\nReason: {exc}")

    def page_reads(self):
        yield [Read(self.s, "list_visible_employees")]

    def refresh(self):
        try:
            self.rows = self.s.list_visible_employees()
        except Exception as exc:
            logger.exception("Failed to load employee list")
            if shown_by_main_window(exc):
                self.rows = []
                self.apply()
                show_not_loaded(self.table)
                self.count_label.setText("— employees")
                return
            QMessageBox.critical(self, "Employee Workspace", "Could not load employee data. See application log.")
            self.rows = []
        self.apply()

    def apply(self):
        q = self.search.text().lower().strip()
        status_label = self.search_bar.filters().get("status", "")
        status = None
        if status_label:
            normalized = status_label.upper().replace(" ", "_")
            status = normalized if normalized in Employee.VALID_STATUSES else None
        rows = self.rows
        if self._sort_key is not None:
            rows = sorted_records(rows, _SORT_VALUES[self._sort_key], self._sort_ascending)
        data = []
        for e in rows:
            if status is not None and e.employment_status != status:
                continue
            blob = " ".join([e.employee_code,e.full_name,e.phone or "",e.email or "",e.position or "",e.department or ""]).lower()
            if q and q not in blob: continue
            data.append({"code":e.employee_code,"name":e.full_name,"position":e.position or "-",
                         "department":e.department or "-","phone":e.phone or "-","status":e.employment_status,
                         "hire_date":str(e.hire_date or ""), "account":e.user.username if e.user else "NOT LINKED",
                         "_id":e.id})
        self._selected_employee_id = None
        self.filtered=data; self.table.set_data(data,len(data)); self.count_label.setText("{} employee{}".format(len(data), "s" if len(data) != 1 else "")); self._update_actions()

    def _on_sort(self, key, ascending):
        self._sort_key, self._sort_ascending = key, ascending
        self.apply()

    def edit_selected(self, row):
        data_index = self.table.data_index_for_visible_row(row)
        if 0 <= data_index < len(self.filtered):
            self._open_profile(self.filtered[data_index]["_id"])

    def _row_actions(self, row):
        employee_id = self.table.row_data(row)["_id"]
        actions = [RowAction("Xem hồ sơ", lambda: self._open_profile(employee_id), main=True)]
        records = RecordNavigator.of(self)
        if records is not None:
            employee = next(e for e in self.rows if e.id == employee_id)
            actions += records.account_action(employee.user_id, self)
        return actions

    def _open_profile(self, employee_id):
        if self._opens_by_id is not None and reads_in_background(self):
            self._opens_by_id(employee_id)
            return
        try:
            employee = self.s.get_employee(employee_id)
            if self._profile_opener is not None:
                self._profile_opener(employee)
                return
            dialog = EmployeeProfileDialog(
                self.s, self.ds, self.ss, self.wts, employee, self, self_mode=False,
                editable=self.write_enabled
            )
            if dialog.exec(): self.refresh()
        except EmployeeNotFoundError:
            QMessageBox.warning(self, "Không mở được hồ sơ", EMPLOYEE_GONE_TEXT)
            self.refresh()
        except Exception as exc:
            logger.exception("Failed to open employee profile")
            if shown_by_main_window(exc):
                return
            QMessageBox.critical(self, "Employee Profile", f"Could not open profile.\n\nReason: {exc}")

    def set_write_enabled(self, enabled):
        self.write_enabled = bool(enabled)
        self._update_actions()
