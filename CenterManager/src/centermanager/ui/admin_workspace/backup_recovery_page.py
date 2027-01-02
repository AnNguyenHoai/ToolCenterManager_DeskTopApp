from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QInputDialog,
    QLineEdit,
    QMessageBox,
)

from centermanager.platform.backup.recovery_publisher import AuthoritativeRecoveryPublisher
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import Button
from centermanager.ui.design_system.page import HeadBar
from centermanager.ui.admin_workspace.access import can_write, notify


RECOVERY_RESTART_EXIT_CODE = 86


_STATES = {
    "valid": "Dùng được", "available": "Có sẵn", "invalid": "Bị hỏng", "corrupt": "Bị hỏng",
    "missing": "Không thấy file",
}


class BackupRecoveryPage(QWidget):
    def __init__(
        self,
        service,
        permission_service,
        collaboration_manager,
        notification_service,
        parent=None,
    ):
        super().__init__(parent)
        self._service = service
        self._ps = permission_service
        self._cm = collaboration_manager
        self._ns = notification_service
        self._rows = []
        self._setup()
        self.refresh()

    def _setup(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.head_bar = HeadBar()
        self.create_btn = self.head_bar.add(Button("Tạo bản sao lưu"))
        self.create_btn.clicked.connect(self.create_backup)
        self.refresh_action = self.head_bar.more.add("Tải lại", self.refresh)

        self.info = QLabel(
            "Chỉ sao lưu và khôi phục được khi không ở chế độ sửa: hãy bấm “Kết thúc sửa” "
            "trước. Khôi phục cần một bản sao lưu còn nguyên vẹn, một lý do và câu xác nhận. "
            "App gửi dữ liệu đã khôi phục lên kho chung rồi mới báo là xong."
        )
        set_role(self.info, "quiet")
        self.info.setWordWrap(True)
        layout.addWidget(self.info)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Tạo lúc", "Tên", "Nơi lưu", "Tình trạng"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.itemSelectionChanged.connect(self._update_actions)
        layout.addWidget(self.table, 1)

        foot = QHBoxLayout()
        self.restore_btn = QPushButton("Khôi phục từ bản đã chọn")
        self.restore_btn.clicked.connect(self.restore_selected)
        foot.addWidget(self.restore_btn)
        foot.addStretch()
        layout.addLayout(foot)

    def _notification_target(self):
        """Use the application notification service once this page is parented.

        Older AdminWorkspace construction paths created an isolated
        NotificationService with no listeners. Recovery feedback is safety
        critical, so prefer MainWindow's live service and only use the injected
        fallback when no application-level service is available.
        """
        try:
            root = self.window()
            application_service = getattr(root, "_notification_service", None)
            if application_service is not None:
                return application_service
        except Exception:
            pass
        return self._ns

    def _notify(self, message: str, severity: str = "info") -> None:
        target = self._notification_target()
        listeners = getattr(target, "_listeners", None) if target is not None else None
        if target is not None and (listeners is None or bool(listeners)):
            notify(target, message, severity)
            return

        # Fail visibly if the notification service is absent or isolated. Silent
        # recovery rejection is unsafe because the operator cannot tell whether
        # destructive mutation happened.
        if severity == "error":
            QMessageBox.critical(self, "Sao lưu và khôi phục", message)
        elif severity == "warning":
            QMessageBox.warning(self, "Sao lưu và khôi phục", message)
        else:
            QMessageBox.information(self, "Sao lưu và khôi phục", message)

    def set_write_enabled(self, enabled):
        self._update_actions()

    @staticmethod
    def _is_restore_eligible(backup):
        """Return True only for backups that passed integrity validation."""
        return str(backup.get("status") or "").strip().lower() == "valid"

    def _selected_backup(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        row = rows[0].row()
        if row < 0 or row >= len(self._rows):
            return None
        return self._rows[row]

    def _update_actions(self):
        write = can_write(self._cm)
        create_permitted = self._ps.has_permission("backup.create")
        self.create_btn.setEnabled(bool(not write and create_permitted))
        if write:
            self.create_btn.setToolTip(
                "Hãy bấm “Kết thúc sửa” trước khi sao lưu."
            )
        elif not create_permitted:
            self.create_btn.setToolTip("Bạn không có quyền tạo bản sao lưu.")
        else:
            self.create_btn.setToolTip("Sao lưu dữ liệu đang có.")

        backup = self._selected_backup()
        restore_eligible = bool(backup and self._is_restore_eligible(backup))
        permitted = self._ps.has_permission("backup.restore")

        self.restore_btn.setEnabled(bool(not write and restore_eligible and permitted))
        if not backup:
            self.restore_btn.setToolTip("Hãy chọn một bản sao lưu còn dùng được.")
        elif not restore_eligible:
            self.restore_btn.setToolTip(
                "Bản sao lưu này bị hỏng nên không khôi phục được."
            )
        elif write:
            self.restore_btn.setToolTip(
                "Hãy kết thúc hoặc hủy lần sửa đang mở trước khi khôi phục."
            )
        elif not permitted:
            self.restore_btn.setToolTip("Bạn không có quyền khôi phục.")
        else:
            self.restore_btn.setToolTip(
                "Thay dữ liệu đang có bằng bản sao lưu này."
            )

    def refresh(self):
        selected = self._selected_backup()
        selected_path = str(selected.get("path")) if selected and selected.get("path") else None

        self._rows = self._service.list_backups()
        self.table.setRowCount(len(self._rows))
        selected_row = None
        for row, backup in enumerate(self._rows):
            self.table.setItem(
                row,
                0,
                QTableWidgetItem(
                    str(backup.get("created_at") or backup.get("timestamp", ""))
                ),
            )
            self.table.setItem(row, 1, QTableWidgetItem(str(backup.get("label", ""))))
            self.table.setItem(row, 2, QTableWidgetItem(str(backup.get("path", ""))))
            status = backup.get("status") or "available"
            self.table.setItem(row, 3, QTableWidgetItem(_STATES.get(str(status).strip().lower(), str(status))))
            if selected_path and str(backup.get("path")) == selected_path:
                selected_row = row
        if selected_row is not None:
            self.table.selectRow(selected_row)
        self._update_actions()

    def create_backup(self):
        if can_write(self._cm):
            return self._notify(
                "Hãy bấm “Kết thúc sửa” trước khi sao lưu.",
                "warning",
            )
        if not self._ps.has_permission("backup.create"):
            return self._notify("Bạn không có quyền tạo bản sao lưu.", "error")

        result = self._service.create_backup("manual")
        if result.success:
            self._notify(f"Đã tạo bản sao lưu: {result.backup_path}", "success")
            self.refresh()
        else:
            self._notify(f"Chưa sao lưu được: {result.error}", "error")

    def _collect_restore_intent(self, backup_path):
        reason, ok = QInputDialog.getMultiLineText(
            self,
            "Khôi phục dữ liệu",
            "Lý do thay dữ liệu đang có bằng bản sao lưu:",
        )
        reason = str(reason or "").strip()
        if not ok:
            return None
        if not reason:
            self._notify("Hãy ghi lý do khôi phục.", "warning")
            return None

        expected = self._service.confirmation_phrase(backup_path)
        confirmation, ok = QInputDialog.getText(
            self,
            "Xác nhận khôi phục",
            f'Gõ "{expected}" để xác nhận:',
            QLineEdit.EchoMode.Normal,
        )
        if not ok:
            return None
        return reason, str(confirmation or "")

    def _ensure_recovery_publisher(self):
        """Bind the already-running sync service without creating a second pipeline."""
        if getattr(self._service, "_recovery_publisher", None) is not None:
            return
        root = self.window()
        runtime_sync = getattr(root, "_sync_service", None)
        if runtime_sync is not None:
            self._service._recovery_publisher = AuthoritativeRecoveryPublisher(runtime_sync)

    def _terminate_for_recovery_restart(self, *, success: bool, error: str = ""):
        """Fence the stale process immediately after any successful local DB replacement.

        Recovery deliberately does not hot-reload the restored database. RuntimeSync and
        write handoff stay quiesced until a fresh process performs normal authoritative
        startup synchronization. Disable the live window before requesting application
        exit so no Start Editing/write action can race the queued Qt shutdown.
        """
        if success:
            text = (
                "Đã khôi phục dữ liệu và gửi lên kho chung. App phải đóng ngay để lần mở sau "
                "đọc dữ liệu vừa khôi phục. Hãy mở lại app."
            )
            QMessageBox.information(self, "Đã khôi phục, cần mở lại app", text)
        else:
            text = (
                "Dữ liệu trên máy này đã được khôi phục nhưng chưa gửi được lên kho chung. App "
                "phải đóng ngay. Lần mở sau, app dùng lại dữ liệu của kho chung.\n\n"
                f"Chi tiết: {error}"
            )
            QMessageBox.critical(self, "Khôi phục chưa xong, cần mở lại app", text)

        root = self.window()
        try:
            root.setEnabled(False)
        except Exception:
            pass

        app = QApplication.instance()
        if app is not None:
            # exit() is processed by Qt's event loop. The window fence above closes the
            # short interval in which the operator could otherwise click Start Editing
            # while the post-restore write-handoff guard intentionally remains closed.
            app.exit(RECOVERY_RESTART_EXIT_CODE)

    def restore_selected(self):
        backup = self._selected_backup()
        if backup is None:
            return self._notify("Hãy chọn một bản sao lưu còn dùng được.", "warning")
        if not self._is_restore_eligible(backup):
            return self._notify(
                "Không khôi phục được: bản sao lưu này bị hỏng.",
                "error",
            )
        if can_write(self._cm):
            return self._notify(
                "Hãy kết thúc hoặc hủy lần sửa đang mở trước khi khôi phục.",
                "warning",
            )
        if not self._ps.has_permission("backup.restore"):
            return self._notify("Bạn không có quyền khôi phục.", "error")

        backup_path = backup.get("path")
        if not backup_path:
            return self._notify("Không khôi phục được: không thấy file sao lưu.", "error")

        intent = self._collect_restore_intent(backup_path)
        if intent is None:
            return
        reason, confirmation = intent
        self._ensure_recovery_publisher()

        try:
            result = self._service.restore_backup(
                backup_path,
                reason=reason,
                confirmation=confirmation,
            )
        except Exception as exc:
            return self._notify(f"Không khôi phục được: {exc}", "error")

        restart_required = bool(getattr(result, "requires_restart", False))
        if result.success:
            self._notify(
                "Đã khôi phục và gửi dữ liệu lên kho chung.",
                "success",
            )
            if restart_required:
                self._terminate_for_recovery_restart(success=True)
            return

        error = result.error or "lỗi chưa rõ"
        if restart_required:
            self._notify(f"Khôi phục chưa xong: {error}", "error")
            self._terminate_for_recovery_restart(success=False, error=str(error))
        elif "authoritative recovery publish" in str(error).lower():
            self._notify(f"Khôi phục chưa xong: {error}", "error")
        else:
            self._notify(f"Chưa khôi phục được: {error}", "error")
