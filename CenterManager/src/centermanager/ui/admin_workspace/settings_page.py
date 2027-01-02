# -*- coding: utf-8 -*-
"""
SettingsPage - System configuration.
Now with collaboration settings and tabs.
"""
import json
import logging
from typing import Optional
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLineEdit,
    QPushButton, QScrollArea, QFrame, QMessageBox, QLabel,
    QTabWidget, QSpinBox, QCheckBox
)

from centermanager.core.based_on import RowVersion, based_on
from centermanager.core.data_areas import DataArea
from centermanager.core.paths import get_paths
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.notification import NotificationService
from centermanager.ui.admin_workspace.access import can_write, notify
from centermanager.services.configuration_service import ConfigurationValidationError
from centermanager.ui.background_action import in_background
from centermanager.ui.backup_status_line import may_see_backups, settings_text
from centermanager.ui.edit_access import server_mode
from centermanager.ui.page_loading import Read
from centermanager.ui.remote_errors import NOT_LOADED_TITLE, shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine

logger = logging.getLogger(__name__)


class SettingsPage(QWidget):
    SHOWN_AREAS = frozenset({DataArea.ADMINISTRATION})
    # For the question before the user closes the app or signs out.
    UNSAVED_INPUT_TEXT = "Cài đặt trung tâm đã nhập nhưng chưa lưu"

    def __init__(
        self,
        collaboration_manager: CollaborationManager,
        notification_service: NotificationService,
        configuration_service,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._write_enabled = can_write(self._collaboration_manager)
        self._configuration_service = configuration_service
        self._loading = True
        self._dirty = False
        # The version that the page shows; None before the settings are first saved.
        self._version: Optional[RowVersion] = None
        # On a server there is no Git, so nothing of the collaboration settings.
        self._center_only = server_mode()
        self._loaded = not self._center_only
        self._setup_ui()
        if not self._center_only:  # There the page loads when it is opened.
            self._load_settings()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        container = QWidget()
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(24, 24, 24, 24)
        container_layout.setSpacing(16)

        # Header
        header = QLabel("System Configuration")
        header.setStyleSheet("font-size: 20px; font-weight: bold;")
        container_layout.addWidget(header)
        self.status_label = QLabel("No unsaved changes")
        container_layout.addWidget(self.status_label)
        self.backup_label = QLabel()
        self.backup_label.setWordWrap(True)
        self.backup_label.hide()
        container_layout.addWidget(self.backup_label)

        # Tab widget
        self.tab_widget = QTabWidget()
        self.tab_widget.setDocumentMode(True)
        self.tab_widget.setStyleSheet("""
            QTabWidget::pane {
                border: none;
                background: white;
            }
            QTabBar::tab {
                padding: 8px 16px;
                font-size: 14px;
            }
            QTabBar::tab:selected {
                font-weight: bold;
                color: #1976d2;
            }
        """)

        # General tab
        general_tab = self._create_general_tab()
        self.tab_widget.addTab(general_tab, "General")

        # Collaboration tab
        if not self._center_only:
            collab_tab = self._create_collaboration_tab()
            self.tab_widget.addTab(collab_tab, "Collaboration")

        container_layout.addWidget(self.tab_widget)
        self.unsaved_line = UnsavedLine(self, reload=self._reload)
        container_layout.addWidget(self.unsaved_line)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        self.save_btn = QPushButton("Save Settings")
        self.save_btn.setFixedWidth(140)
        self.save_btn.setStyleSheet("""
            QPushButton {
                background: #1976d2;
                color: white;
                border: none;
                border-radius: 4px;
                padding: 8px 16px;
                font-weight: 500;
            }
            QPushButton:hover {
                background: #1565c0;
            }
        """)
        self.save_btn.clicked.connect(self._save_settings)
        self._connect_dirty_tracking()
        btn_layout.addWidget(self.save_btn)

        container_layout.addLayout(btn_layout)
        container_layout.addStretch()

        scroll.setWidget(container)
        layout.addWidget(scroll)

    def _create_general_tab(self) -> QWidget:
        """Create the General settings tab."""
        tab = QWidget()
        form_layout = QFormLayout(tab)
        form_layout.setSpacing(12)
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self.center_name_edit = QLineEdit()
        form_layout.addRow("Center Name:", self.center_name_edit)

        self.address_edit = QLineEdit()
        form_layout.addRow("Address:", self.address_edit)

        self.phone_edit = QLineEdit()
        form_layout.addRow("Phone:", self.phone_edit)

        self.email_edit = QLineEdit()
        form_layout.addRow("Email:", self.email_edit)

        self.currency_edit = QLineEdit()
        self.currency_edit.setPlaceholderText("e.g., VND, USD")
        form_layout.addRow("Currency:", self.currency_edit)

        self.timezone_edit = QLineEdit()
        self.timezone_edit.setPlaceholderText("e.g., Asia/Ho_Chi_Minh")
        if self._center_only:
            self.timezone_edit.setReadOnly(True)
            self.timezone_edit.setToolTip("Múi giờ được đặt trên máy chủ, không đổi ở đây.")
        form_layout.addRow("Timezone:", self.timezone_edit)

        self.academic_year_edit = QLineEdit()
        self.academic_year_edit.setPlaceholderText("e.g., 2026-2027")
        form_layout.addRow("Academic Year:", self.academic_year_edit)

        return tab

    def _create_collaboration_tab(self) -> QWidget:
        """Create the Collaboration settings tab."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        # Heartbeat Interval
        self.heartbeat_interval = QSpinBox()
        self.heartbeat_interval.setRange(5, 120)
        self.heartbeat_interval.setSuffix(" s")
        self.heartbeat_interval.setToolTip("How often the application updates the heartbeat (seconds).")
        form.addRow("Heartbeat Interval:", self.heartbeat_interval)

        # Lock Timeout
        self.lock_timeout = QSpinBox()
        self.lock_timeout.setRange(10, 300)
        self.lock_timeout.setSuffix(" s")
        self.lock_timeout.setToolTip("Maximum time before a lock is considered stale (seconds).")
        form.addRow("Lock Timeout:", self.lock_timeout)

        # Retry Count
        self.retry_count = QSpinBox()
        self.retry_count.setRange(1, 10)
        self.retry_count.setToolTip("Number of retry attempts for Git operations.")
        form.addRow("Retry Count:", self.retry_count)

        # Backup before publish
        self.backup_before_publish = QCheckBox("Enable backup before publish")
        self.backup_before_publish.setToolTip("Create a backup before every publish operation.")
        form.addRow("", self.backup_before_publish)

        # Auto release (future)
        self.auto_release = QCheckBox("Auto-release lock after inactivity (future)")
        self.auto_release.setEnabled(False)
        form.addRow("", self.auto_release)

        layout.addLayout(form)
        layout.addStretch()

        # Load collaboration settings
        self._load_collaboration_settings()

        return tab

    def _connect_dirty_tracking(self) -> None:
        for widget in (
            self.center_name_edit, self.address_edit, self.phone_edit, self.email_edit,
            self.currency_edit, self.timezone_edit, self.academic_year_edit,
        ):
            widget.textChanged.connect(self._mark_dirty)
        if self._center_only:
            return
        for widget in (self.heartbeat_interval, self.lock_timeout, self.retry_count):
            widget.valueChanged.connect(self._mark_dirty)
        self.backup_before_publish.toggled.connect(self._mark_dirty)

    def _mark_dirty(self, *_args) -> None:
        if not self._loading:
            self._dirty = True
            self.status_label.setText("Unsaved changes")

    # The backups, which it shows too, are no change of the data that is told.
    ALWAYS_READ = True

    def page_reads(self):
        reads = []
        if not self.has_unsaved_input():
            reads.append(Read(self._configuration_service, "load"))
        if may_see_backups():
            reads.append(Read(self._configuration_service, "backup_status"))
        yield reads

    def refresh(self) -> None:
        """Read the settings again, unless that would drop unsaved changes."""
        if not (self._loaded and self._dirty):
            self._load_settings()
        self._show_backup_status()

    def _show_backup_status(self) -> None:
        """Nothing in the local app, which has its own page for its backups."""
        if not may_see_backups():
            return
        try:
            self.backup_label.setText(settings_text(self._configuration_service.backup_status()))
        except Exception as exc:
            logger.exception("Error loading the backup status")
            self.backup_label.setText(
                NOT_LOADED_TITLE if shown_by_main_window(exc) else str(exc)
            )
        self.backup_label.show()

    def has_unsaved_input(self) -> bool:
        return self._loaded and self._dirty

    def load_new_version(self) -> None:
        self._reload()
        self.unsaved_line.clear()

    def _load_settings(self) -> None:
        """Load the complete validated configuration lifecycle state."""
        try:
            self._reload()
        except Exception as exc:
            logger.exception("Error loading settings")
            if self._center_only:
                # Saving now would replace settings that nobody has seen.
                self._loaded = False
                self.status_label.setText(
                    NOT_LOADED_TITLE if shown_by_main_window(exc) else str(exc)
                )
        finally:
            if self._center_only:
                self.set_write_enabled(self._write_enabled)

    def _reload(self) -> None:
        data = self._configuration_service.load()
        self._loading = True
        try:
            settings = data["system"]
            self.center_name_edit.setText(settings.get("center_name", ""))
            self.address_edit.setText(settings.get("address", ""))
            self.phone_edit.setText(settings.get("phone", ""))
            self.email_edit.setText(settings.get("email", ""))
            self.currency_edit.setText(settings.get("currency", "VND"))
            self.timezone_edit.setText(settings.get("timezone", "Asia/Ho_Chi_Minh"))
            self.academic_year_edit.setText(settings.get("academic_year", ""))
            if not self._center_only:
                collab = data["collaboration"]
                self.heartbeat_interval.setValue(collab.get("heartbeat_interval", 10))
                self.lock_timeout.setValue(collab.get("lock_timeout", 60))
                self.retry_count.setValue(collab.get("retry_count", 3))
                self.backup_before_publish.setChecked(collab.get("backup_before_publish", True))
            self._version = data.get("version")
            self.status_label.setText("No unsaved changes")
            self._loaded, self._dirty = True, False
        finally:
            self._loading = False

    def _load_collaboration_settings(self) -> None:
        # Compatibility hook; lifecycle loading is centralized in _load_settings.
        return

    def _collect_settings(self) -> dict:
        settings = {
            "system": {
                "center_name": self.center_name_edit.text().strip(),
                "address": self.address_edit.text().strip(),
                "phone": self.phone_edit.text().strip(),
                "email": self.email_edit.text().strip(),
                "currency": self.currency_edit.text().strip().upper() or "VND",
                "timezone": self.timezone_edit.text().strip() or "Asia/Ho_Chi_Minh",
                "academic_year": self.academic_year_edit.text().strip(),
            },
        }
        if not self._center_only:
            settings["collaboration"] = {
                "heartbeat_interval": self.heartbeat_interval.value(),
                "lock_timeout": self.lock_timeout.value(),
                "retry_count": self.retry_count.value(),
                "backup_before_publish": self.backup_before_publish.isChecked(),
                "auto_release": False,
            }
        return settings

    @in_background("Đang lưu…")
    def _save_settings(self) -> None:
        if not can_write(self._collaboration_manager):
            notify(self._notification_service, "You must be in WRITE mode to save settings.", "warning")
            return
        self.unsaved_line.clear()
        try:
            with based_on(self._version):
                result = yield lambda: self._configuration_service.save(self._collect_settings())
            self._version = result.get("version")
            self._dirty = False
            self.status_label.setText("All changes saved")
            message = "Settings saved successfully."
            if result.get("restart_required"):
                message += "\n\nRestart recommended to apply collaboration settings."
            QMessageBox.information(self, "Success", message)
            notify(self._notification_service, "Settings updated.", "success")
        except ConfigurationValidationError as e:
            errors = e.args[0] if e.args else {}
            message = "\n".join(f"• {key}: {value}" for key, value in errors.items()) if isinstance(errors, dict) else str(e)
            QMessageBox.warning(self, "Invalid settings", message)
        except Exception as e:
            logger.exception("Error saving settings")
            if not self.unsaved_line.explain(e):
                QMessageBox.critical(self, "Error", f"Could not save settings: {str(e)}")

    def set_write_enabled(self, enabled: bool) -> None:
        """Enable/disable save button based on write mode."""
        self._write_enabled = enabled
        self.save_btn.setEnabled(enabled)
        if not self._loaded:
            self.save_btn.setEnabled(False)
