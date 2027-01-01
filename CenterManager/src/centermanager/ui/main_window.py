# -*- coding: utf-8 -*-
"""MainWindow - Application main window with platform integration."""

import logging
import time
from datetime import datetime
from typing import Optional

from PySide6.QtCore import Qt, QTimer, QThread, QEvent
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QStackedWidget,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
)

from centermanager.ui.application_shell import ApplicationTopBar
from centermanager.ui.background import abandon_unfinished_work, unfinished_work
from centermanager.ui.global_navigation import GlobalSidebar
from centermanager.ui.shared import AmbientBackground
from centermanager.ui.design_system.tokens import COLORS, FONT_FAMILY, SPACING, TYPOGRAPHY
from centermanager.ui.home import HomePage
from centermanager.ui.student_workspace import StudentWorkspaceShell
from centermanager.ui.teacher_workspace.teacher_workspace_shell import TeacherWorkspaceShell
from centermanager.ui.class_workspace.class_workspace_shell import ClassWorkspaceShell
from centermanager.ui.finance_workspace import FinanceWorkspaceShell
from centermanager.ui.admin_workspace import AdminWorkspaceShell
from centermanager.ui.employee_workspace import EmployeeWorkspaceShell

from centermanager.services.permission_service import PermissionService
from centermanager.core.current_user import get_current_user
from centermanager.ui.permission_helpers import UIPermissionHelper
from centermanager.ui.record_navigation import RecordNavigator

from centermanager.platform.context import PlatformContext
from centermanager.platform.collaboration import (
    CollaborationManager,
    ModeChanged,
    WriteGranted,
    WriteReleased,
    WriteRequested,
    CollaborationPoller,
    CollaborationSnapshot,
    PollerMode,
)
from centermanager.platform.sync import RuntimeSyncService
from centermanager.platform.business import BusinessModuleRegistry
from centermanager.platform.sync.events import (
    SynchronizationCompleted,
    SynchronizationFailed,
    SyncStatusChanged,
    ReloadRequired,
)

from centermanager.services.write_transaction import WriteTransactionManager, WriteTransactionState
from centermanager.events.event_bus import EventBus
from centermanager.events.student_events import (
    StudentArchived,
    StudentActivated,
    StudentDeleted,
    StudentUpdated,
    StudentEnrollmentChanged,
    StudentAssessmentChanged,
)

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """Main application window with platform integration."""

    EDITING_IDLE_TIMEOUT_MS = 30 * 60 * 1000

    def __init__(
        self,
        student_service,
        parent_service,
        timeline_service,
        assessment_service,
        summary_service,
        session_service,
        note_service,
        highlight_service,
        dashboard_service,
        home_service,
        student_note_service,
        document_service,
        analytics_service,
        filter_service,
        export_service,
        import_service,
        teacher_service,
        teacher_assignment_service,
        teacher_document_service,
        teacher_timeline_service,
        employee_service,
        employee_document_service,
        employee_schedule_service,
        employee_working_time_service,
        employee_work_registration_service,
        class_service,
        enrollment_service,
        class_timeline_service,
        teacher_assignment_service_for_class,
        permission_service: PermissionService,
        income_service,
        expense_service,
        finance_dashboard_service,
        outstanding_service,
        attendance_service,
        report_service,
        finance_period_service,
        settlement_service,
        diagnostics_service,
        attachment_service,
        tuition_period_movement_service,
        tuition_adjustment_service,
        enrollment_transfer_service,
        student_overview_service,
        platform_context: Optional[PlatformContext],
        collaboration_manager: CollaborationManager,
        sync_service: Optional[RuntimeSyncService],
        module_registry: BusinessModuleRegistry,
        transaction_manager: Optional[WriteTransactionManager],
        notification_service,
        git_config_service,
        event_bus: EventBus,
        poller: Optional[CollaborationPoller] = None,
        parent: Optional[QWidget] = None,
        *,
        tuition_detail_service,
        wallet_transfer_service,
        employee_admin_management_service,
        monthly_attendance_exception_service,
        session_report_service,
        audit_service,
        system_operations_service,
        admin_data_reset_service,
        backup_operations_service,
        configuration_service,
    ) -> None:
        super().__init__(parent)

        self._student_service = student_service
        self._parent_service = parent_service
        self._timeline_service = timeline_service
        self._assessment_service = assessment_service
        self._summary_service = summary_service
        self._session_service = session_service
        self._note_service = note_service
        self._highlight_service = highlight_service
        self._dashboard_service = dashboard_service
        self._home_service = home_service
        self._student_note_service = student_note_service
        self._document_service = document_service
        self._analytics_service = analytics_service
        self._filter_service = filter_service
        self._export_service = export_service
        self._import_service = import_service
        self._teacher_service = teacher_service
        self._teacher_assignment_service = teacher_assignment_service
        self._teacher_document_service = teacher_document_service
        self._teacher_timeline_service = teacher_timeline_service
        self._class_service = class_service
        self._enrollment_service = enrollment_service
        self._employee_service = employee_service
        self._employee_document_service = employee_document_service
        self._employee_schedule_service = employee_schedule_service
        self._employee_working_time_service = employee_working_time_service
        self._employee_work_registration_service = employee_work_registration_service
        self._class_timeline_service = class_timeline_service
        self._teacher_assignment_service_for_class = teacher_assignment_service_for_class
        self._permission_service = permission_service
        self._income_service = income_service
        self._expense_service = expense_service
        self._wallet_transfer_service = wallet_transfer_service
        self._finance_dashboard_service = finance_dashboard_service
        self._outstanding_service = outstanding_service
        self._attendance_service = attendance_service
        self._report_service = report_service
        self._finance_period_service = finance_period_service
        self._settlement_service = settlement_service
        self._diagnostics_service = diagnostics_service
        self._attachment_service = attachment_service
        self._tuition_period_movement_service = tuition_period_movement_service
        self._tuition_detail_service = tuition_detail_service
        self._employee_admin_management_service = employee_admin_management_service
        self._monthly_attendance_exception_service = monthly_attendance_exception_service
        self._session_report_service = session_report_service
        self._audit_service = audit_service
        self._system_operations_service = system_operations_service
        self._admin_data_reset_service = admin_data_reset_service
        self._backup_operations_service = backup_operations_service
        self._configuration_service = configuration_service
        self._tuition_adjustment_service = tuition_adjustment_service
        self._enrollment_transfer_service = enrollment_transfer_service
        self._student_overview_service = student_overview_service

        self._platform_context = platform_context
        self._collaboration_manager = collaboration_manager
        self._sync_service = sync_service
        self._module_registry = module_registry
        self._notification_service = notification_service
        self._git_config_service = git_config_service
        self._event_bus = event_bus
        self._poller = poller

        # None in server mode: there is no edit session to start or finish.
        self._transaction = transaction_manager
        self._editing_idle_timer = QTimer(self)
        self._editing_idle_timer.setSingleShot(True)
        self._editing_idle_timer.setInterval(self.EDITING_IDLE_TIMEOUT_MS)
        self._editing_idle_timer.timeout.connect(self._on_editing_idle_timeout)
        self._last_user_activity_monotonic = time.monotonic()
        self._last_user_activity_at = datetime.now()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._closing_requested = False
        self._skip_auto_request_until_next_poll = False
        self._permission_helper = UIPermissionHelper(permission_service)

        self._current_user = get_current_user()
        self._role_name = (
            self._current_user.role.name
            if self._current_user and self._current_user.role
            else None
        )

        self.setWindowTitle("CenterManager")
        self.setMinimumSize(1000, 700)
        self._setup_application_shell()
        # The pages find it through their parents.
        self.records = RecordNavigator(self)

        self._setup_home()
        self._setup_student_workspace()
        self._setup_teacher_workspace()
        self._setup_class_workspace()
        self._setup_finance_workspace()
        self._setup_employee_workspace()
        self._setup_admin_workspace()

        self._setup_collaboration_status_bar()
        self._connect_collaboration_events()
        self._connect_domain_events()
        self._connect_poller()

        self.central_stack.setCurrentWidget(self.home_page)
        self.statusBar().showMessage(
            f"Welcome, {self._current_user.full_name if self._current_user else 'User'}"
        )

        self._apply_menu_permissions()
        self._refresh_student_list()
        self._update_write_buttons()
        if self._transaction is not None:
            self._setup_recovery_menu()

    def _setup_recovery_menu(self) -> None:
        # Startup sync has already completed and the user is logged in.
        # This reminder is informational; never changes a WRITE lease.
        recovery_menu = self.menuBar().addMenu("Khôi phục")
        recovery_history = recovery_menu.addAction("Danh sách Recovery Case")
        recovery_history.triggered.connect(self._show_recovery_case_history)
        recovery_log_action = recovery_menu.addAction("Kiểm tra log Recovery")
        recovery_log_action.triggered.connect(self._show_pending_review_notices)
        self._recovery_pending_action = recovery_menu.addAction("Recovery: đang kiểm tra...")
        self._recovery_pending_action.triggered.connect(self._open_pending_recovery_review)
        self._recovery_pending_action.setVisible(False)
        QTimer.singleShot(0, self._show_pending_recovery_cases)

    def _manual_review_archives(self):
        """Metadata-only discovery; a legacy archive never blocks login/UI.

        Full checksum verification belongs in a user-selected audit action,
        not the automatic post-login Recovery reminder.
        """
        from pathlib import Path
        from centermanager.platform.write_recovery import WriteRecoveryJournal

        root = Path(WriteRecoveryJournal().root) / "manual-review"
        if not root.is_dir() or root.is_symlink():
            return []
        try:
            return [
                child for child in sorted(root.iterdir())
                if child.is_dir() and not child.is_symlink()
            ]
        except OSError:
            logger.warning("Legacy Recovery archive list unavailable; login continues")
            return []

    def _show_unpersisted_recovery_warning(self) -> None:
        """Fallback notice when the journal exists but notice persistence failed.

        Never auto-acknowledge unknown evidence or block MAIN startup.
        """
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from centermanager.platform.write_recovery import WriteRecoveryJournal
        log_root = WriteRecoveryJournal().root
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Recovery — Cần kiểm tra log thủ công")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setText(
            "Ứng dụng đang sử dụng Git MAIN. Recovery cũ vẫn cần kiểm tra, "
            "nhưng chưa tạo được thông báo để đánh dấu Đã kiểm tra."
        )
        open_btn = dialog.addButton(
            "Mở thư mục log", QMessageBox.ButtonRole.ActionRole
        )
        dialog.addButton("Để lần sau", QMessageBox.ButtonRole.RejectRole)
        dialog.exec()
        if dialog.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_root)))

    def _open_pending_recovery_review(self) -> None:
        """Give the operator an explicit path back to the pending review."""
        from centermanager.platform.write_recovery import WriteRecoveryJournal
        from centermanager.platform.recovery_review_notices import RecoveryReviewNotices
        try:
            if RecoveryReviewNotices(WriteRecoveryJournal()).pending():
                self._show_pending_review_notices()
            else:
                self._show_recovery_case_history()
        except Exception:
            logger.exception("Could not open pending Recovery notices")
            self._show_recovery_case_history()

    def _show_pending_review_notices(self) -> None:
        """User-only acknowledgement; never changes database or WRITE lease."""
        from pathlib import Path
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from centermanager.platform.write_recovery import WriteRecoveryJournal
        from centermanager.platform.recovery_review_notices import RecoveryReviewNotices

        queue = RecoveryReviewNotices(WriteRecoveryJournal())
        try:
            pending = queue.pending()
        except Exception:
            logger.exception("Recovery review queue unavailable")
            self.statusBar().showMessage(
                "Không thể mở danh sách log Recovery; kiểm tra thư mục recovery", 20000
            )
            return

        for item in pending:
            while True:
                dialog = QMessageBox(self)
                dialog.setWindowTitle("Recovery — Cần kiểm tra dữ liệu")
                dialog.setIcon(QMessageBox.Icon.Warning)
                dialog.setText(
                    "Trung tâm đang sử dụng dữ liệu chính thức từ Git MAIN.\n"
                    "Có ghi nhận thay đổi local cần kiểm tra thủ công."
                )
                dialog.setInformativeText(
                    "Log chỉ là danh mục thao tác, có thể không đủ giá trị "
                    "để nhập lại. Hãy đối chiếu với số dư, thu chi và công nợ "
                    "trên Git MAIN trước khi cập nhật.\n"
                    "Đã kiểm tra: không nhắc lại case này. "
                    "Để lần sau: sẽ tiếp tục nhắc khi khởi động."
                )
                report_button = dialog.addButton("Xuất báo cáo thao tác (.txt)", QMessageBox.ButtonRole.ActionRole)
                can_compare_finance = self._permission_helper.has_permission("finance.view")
                compare_button = (
                    dialog.addButton("Đối chiếu thu/chi với MAIN", QMessageBox.ButtonRole.ActionRole)
                    if can_compare_finance else None
                )
                open_button = dialog.addButton("Mở thư mục log", QMessageBox.ButtonRole.ActionRole)
                reviewed_button = dialog.addButton("Đã kiểm tra", QMessageBox.ButtonRole.AcceptRole)
                skip_button = dialog.addButton("Để lần sau", QMessageBox.ButtonRole.RejectRole)
                dialog.setDefaultButton(skip_button)
                dialog.exec()
                choice = dialog.clickedButton()
                if compare_button is not None and choice is compare_button:
                    from PySide6.QtWidgets import QFileDialog
                    from centermanager.platform.recovery_finance_compare import (
                        compare_verified_notice, render_report_json, write_secure_report,
                    )
                    confirm = QMessageBox.question(
                        self, "Dữ liệu tài chính nhạy cảm",
                        "Báo cáo chứa số tiền, trạng thái và mã giao dịch. "
                        "Chỉ lưu ở vị trí riêng tư. NOT_FOUND không chứng minh "
                        "giao dịch đã mất. Tiếp tục?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    if confirm == QMessageBox.StandardButton.Yes:
                        filename, _ = QFileDialog.getSaveFileName(
                            self, "Xuất đối chiếu Recovery",
                            "recovery-finance-compare.json", "JSON (*.json)"
                        )
                        if filename:
                            try:
                                report = compare_verified_notice(
                                    queue, item,
                                    provider=getattr(self._collaboration_manager, "_sync_provider", None),
                                    can_view_finance=self._permission_helper.has_permission("finance.view"),
                                )
                                write_secure_report(Path(filename), render_report_json(report))
                                QMessageBox.information(
                                    self, "Recovery", "Đã xuất báo cáo đối chiếu. "
                                    "Luôn kiểm tra trùng giao dịch trước khi nhập lại."
                                )
                            except Exception:
                                logger.exception("Modern Recovery finance comparison unavailable")
                                QMessageBox.warning(
                                    self, "Không thể đối chiếu",
                                    "Chưa xác minh được DB/WAL cũ, SQLCipher hoặc Git MAIN. "
                                    "Không xuất báo cáo suy đoán; backup vẫn giữ nguyên."
                                )
                    continue
                if choice is report_button:
                    from PySide6.QtWidgets import QFileDialog
                    from centermanager.database.encryption import DatabaseKeyStore
                    from centermanager.platform.recovery_readable_report import build_notice_report
                    name, _ = QFileDialog.getSaveFileName(
                        self, "Xuất Recovery để đối chiếu",
                        "recovery-review-" + item["id"][:12] + ".txt",
                        "Văn bản UTF-8 (*.txt)"
                    )
                    if name:
                        try:
                            # Plaintext is created only on explicit user export.
                            report = build_notice_report(
                                queue, item, encryption_key=DatabaseKeyStore().load()
                            )
                            Path(name).write_text(report, encoding="utf-8")
                            QMessageBox.information(
                                self, "Recovery",
                                "Đã xuất danh mục thao tác. Báo cáo có thể thiếu và "
                                "không chứng minh thao tác nào chưa có trên MAIN."
                            )
                        except Exception:
                            logger.exception("Recovery human-readable report export failed")
                            QMessageBox.warning(
                                self, "Recovery",
                                "Không thể giải mã/xác minh sự kiện Recovery. "
                                "Backup gốc vẫn được giữ nguyên; chưa xuất báo cáo."
                            )
                    continue
                if choice is open_button:
                    QDesktopServices.openUrl(
                        QUrl.fromLocalFile(str(Path(queue.journal.root)))
                    )
                    continue
                if choice is reviewed_button:
                    try:
                        queue.acknowledge(item["id"])
                    except Exception:
                        logger.exception("Recovery review acknowledgment could not be saved")
                        QMessageBox.warning(
                            self, "Recovery", "Không ghi được trạng thái Đã kiểm tra. "
                            "Lần khởi động sau sẽ nhắc lại."
                        )
                    break
                return  # Skip or close never acknowledges any event.

    def _show_pending_recovery_cases(self) -> None:
        """Non-modal reminder: never withhold the main window for case review.

        This only reads signed case metadata; the operator can open the case
        list from the Khôi phục menu at any time. Closing/ignoring the notice
        never acknowledges or erases Recovery evidence.
        """
        from centermanager.platform.recovery_case_registry import RecoveryCaseRegistry
        from centermanager.platform.recovery_review_notices import RecoveryReviewNotices
        from centermanager.platform.write_recovery import WriteRecoveryJournal
        try:
            advisory_queue = RecoveryReviewNotices(WriteRecoveryJournal())
            review_pending = advisory_queue.pending()
            if review_pending:
                self._recovery_pending_action.setText(
                    f"Cần kiểm tra {len(review_pending)} log Recovery"
                )
                self._recovery_pending_action.setVisible(True)
                # Show after the main window is constructed and login complete.
                QTimer.singleShot(0, self._show_pending_review_notices)
            from pathlib import Path
            journal = WriteRecoveryJournal()
            pending = RecoveryCaseRegistry(journal).pending_cases()
            count = len(pending)
            # Even if writing the new advisory notice failed (disk full,
            # invalid old JSON), no pending case may silently disappear from
            # the UI. The fallback has no Reviewed button because there is
            # no durable record to acknowledge.
            raw_unreviewed = False
            if not review_pending and not pending:
                try:
                    old = journal.inspect()
                    raw_unreviewed = (
                        old is not None and old.get("status") != "CLEAN"
                    )
                except Exception:
                    source = getattr(journal, "journal", None)
                    raw_unreviewed = bool(
                        source is not None and Path(source).exists()
                    )
            if raw_unreviewed and isinstance(self, QWidget):
                QTimer.singleShot(0, self._show_unpersisted_recovery_warning)
            # Case-specific matching only. A Reviewed notice for session A
            # must never hide an unrelated pending RV-03 session B.
            uncovered_legacy = [
                case for case in pending
                if not getattr(advisory_queue, "covers_legacy_case",
                               lambda _case: False)(case)
            ]
            if (uncovered_legacy and not review_pending
                    and isinstance(self, QWidget)):
                # Legacy signed cases use the existing Reviewed/Skip dialog.
                # Only after login; close/skip leaves them pending next boot.
                from centermanager.ui.recovery_cases_dialog import RecoveryCasesDialog
                registry = RecoveryCaseRegistry(WriteRecoveryJournal())
                QTimer.singleShot(
                    0, lambda: RecoveryCasesDialog(
                        self, pending_only=True, registry=registry
                    ).exec()
                )
            archives = len(self._manual_review_archives())
            if not count and not archives and not review_pending and not raw_unreviewed:
                self._recovery_pending_action.setVisible(False)
                return
            self._recovery_pending_action.setText(
                f"Cần kiểm tra {len(review_pending)} log, {count} case, "
                f"{archives} backup Recovery"
            )
            self._recovery_pending_action.setVisible(True)
            self.statusBar().showMessage(
                f"Có {count} Recovery Case cần đối chiếu với Git MAIN. "
                "Mở menu Khôi phục để xem; thao tác hiện tại không bị chặn.",
                20000,
            )
        except Exception:
            logger.exception("Recovery Case reminder could not be verified")
            self._recovery_pending_action.setText(
                "Recovery Case chưa xác minh được - liên hệ hỗ trợ"
            )
            self._recovery_pending_action.setVisible(True)
            self.statusBar().showMessage(
                "Không xác minh được Recovery metadata; giữ nguyên backup và "
                "liên hệ hỗ trợ. Chưa đánh dấu case nào đã kiểm tra.",
                20000,
            )

    def _show_recovery_case_history(self) -> None:
        from centermanager.ui.recovery_cases_dialog import RecoveryCasesDialog
        from centermanager.platform.recovery_case_registry import RecoveryCaseRegistry
        from centermanager.platform.write_recovery import WriteRecoveryJournal
        try:
            registry = RecoveryCaseRegistry(WriteRecoveryJournal())
            if registry.list_cases():
                RecoveryCasesDialog(
                    self, registry=registry,
                    provider=getattr(self._collaboration_manager, "_sync_provider", None),
                    permission_checker=lambda: self._permission_helper.has_permission("finance.view"),
                ).exec()
            archives = self._manual_review_archives()
            if archives:
                # No automatic acknowledgement/deletion; show location only
                # on explicit operator action, for manual data comparison.
                from PySide6.QtCore import QUrl
                from PySide6.QtGui import QDesktopServices
                QDesktopServices.openUrl(
                    QUrl.fromLocalFile(str(archives[0].parent))
                )
        except Exception:
            logger.exception("Recovery Case history unavailable")
            QMessageBox.warning(
                self, "Không thể xem Recovery Case",
                "Không đọc được thông tin recovery. Vui lòng giữ nguyên backup."
            )

    def _runtime_version(self) -> str:
        return str(self._platform_context.runtime.manifest.runtime_version)

    def _setup_application_shell(self) -> None:
        """Build the global top bar + workspace content shell."""
        runtime_version = self._runtime_version()
        sync_status = "disabled"
        if self._sync_service is not None:
            sync_status = str(self._sync_service.current_state().get("status", "idle"))

        root = AmbientBackground(self)
        root.setObjectName("ApplicationShellRoot")
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        user_name = self._current_user.full_name if self._current_user else "Unknown"
        self.app_top_bar = ApplicationTopBar(
            user_name=user_name,
            role_name=self._role_name or "User",
            runtime_version=f"v{runtime_version}",
            sync_status=sync_status,
            parent=root,
        )
        self.app_top_bar.start_edit_requested.connect(self._on_start_editing)
        self.app_top_bar.finish_edit_requested.connect(self._on_finish_editing)
        self.app_top_bar.cancel_edit_requested.connect(self._on_cancel_waiting)
        layout.addWidget(self.app_top_bar)

        shell_body = QWidget(root)
        shell_body.setObjectName("ApplicationShellBody")
        shell_body.setStyleSheet("QWidget#ApplicationShellBody { background: transparent; }")
        shell_body_layout = QHBoxLayout(shell_body)
        shell_body_layout.setContentsMargins(0, 0, 0, 0)
        shell_body_layout.setSpacing(0)

        self.global_sidebar = GlobalSidebar(shell_body)
        self.global_sidebar.navigation_requested.connect(self._on_global_navigation)
        shell_body_layout.addWidget(self.global_sidebar)

        # Keep the long-standing central stack contract; only its shell
        # composition changes so workspace behaviour remains untouched.
        self.central_stack = QStackedWidget(shell_body)
        shell_body_layout.addWidget(self.central_stack, 1)
        layout.addWidget(shell_body, 1)
        self.setCentralWidget(root)
        self._shell_root = root

    # ===== Setup Methods =====

    def _setup_home(self) -> None:
        self.home_page = HomePage(home_service=self._home_service, parent=self)
        self.home_page.workspace_selected.connect(self._on_workspace_selected)
        self.central_stack.addWidget(self.home_page)

    def _setup_student_workspace(self) -> None:
        self.student_workspace = StudentWorkspaceShell(
            student_service=self._student_service,
            parent_service=self._parent_service,
            timeline_service=self._timeline_service,
            assessment_service=self._assessment_service,
            summary_service=self._summary_service,
            session_service=self._session_service,
            note_service=self._note_service,
            highlight_service=self._highlight_service,
            dashboard_service=self._dashboard_service,
            student_note_service=self._student_note_service,
            document_service=self._document_service,
            analytics_service=self._analytics_service,
            filter_service=self._filter_service,
            export_service=self._export_service,
            import_service=self._import_service,
            income_service=self._income_service,
            class_service=self._class_service,
            enrollment_service=self._enrollment_service,
            permission_service=self._permission_service,
            outstanding_service=self._outstanding_service,
            attendance_service=self._attendance_service,
            report_service=self._report_service,
            finance_period_service=self._finance_period_service,
            tuition_adjustment_service=self._tuition_adjustment_service,
            enrollment_transfer_service=self._enrollment_transfer_service,
            student_overview_service=self._student_overview_service,
            platform_context=self._platform_context,
            collaboration_manager=self._collaboration_manager,
            notification_service=self._notification_service,
        )
        self.student_workspace.go_home.connect(self._go_home)
        self.student_workspace.go_to_finance.connect(self._on_go_to_finance)
        self.central_stack.addWidget(self.student_workspace)
        self.student_workspace.initialize()
        self.student_workspace.start()

    def _setup_teacher_workspace(self) -> None:
        self.teacher_workspace = TeacherWorkspaceShell(
            teacher_service=self._teacher_service,
            assignment_service=self._teacher_assignment_service,
            document_service=self._teacher_document_service,
            timeline_service=self._teacher_timeline_service,
            platform_context=self._platform_context,
            collaboration_manager=self._collaboration_manager,
        )
        self.teacher_workspace.go_home.connect(self._go_home)
        self.teacher_workspace.navigate_to_class.connect(self._on_navigate_to_class)
        self.central_stack.addWidget(self.teacher_workspace)

    def _setup_class_workspace(self) -> None:
        self.class_workspace = ClassWorkspaceShell(
            class_service=self._class_service,
            assignment_service=self._teacher_assignment_service_for_class,
            timeline_service=self._class_timeline_service,
            session_service=self._session_service,
            note_service=self._note_service,
            highlight_service=self._highlight_service,
            student_service=self._student_service,
            attendance_service=self._attendance_service,
            enrollment_transfer_service=self._enrollment_transfer_service,
            monthly_attendance_exception_service=self._monthly_attendance_exception_service,
            session_report_service=self._session_report_service,
            platform_context=self._platform_context,
            collaboration_manager=self._collaboration_manager,
            notification_service=self._notification_service,
            event_bus=self._event_bus,
        )
        self.class_workspace.go_home.connect(self._go_home)
        self.class_workspace.attendance_updated.connect(self._on_attendance_updated)
        self.central_stack.addWidget(self.class_workspace)

    def _setup_finance_workspace(self) -> None:
        self.finance_workspace = FinanceWorkspaceShell(
            income_service=self._income_service,
            student_service=self._student_service,
            class_service=self._class_service,
            expense_service=self._expense_service,
            dashboard_service=self._finance_dashboard_service,
            outstanding_service=self._outstanding_service,
            tuition_detail_service=self._tuition_detail_service,
            wallet_transfer_service=self._wallet_transfer_service,
            finance_period_service=self._finance_period_service,
            settlement_service=self._settlement_service,
            diagnostics_service=self._diagnostics_service,
            attachment_service=self._attachment_service,
            tuition_period_movement_service=self._tuition_period_movement_service,
            platform_context=self._platform_context,
            collaboration_manager=self._collaboration_manager,
            event_bus=self._event_bus,
        )
        self.finance_workspace.go_home.connect(self._go_home)
        self.finance_workspace.student_selected.connect(self._show_student_from_finance)
        self.central_stack.addWidget(self.finance_workspace)

    def _setup_employee_workspace(self) -> None:
        self.employee_workspace = EmployeeWorkspaceShell(
            self._employee_service,
            self._employee_document_service,
            self._employee_schedule_service,
            self._employee_working_time_service,
            self._employee_work_registration_service,
            self._permission_service,
            admin_management_service=self._employee_admin_management_service,
        )
        self.employee_workspace.go_home.connect(self._go_home)
        self.central_stack.addWidget(self.employee_workspace)

    def _setup_admin_workspace(self) -> None:
        self.admin_workspace = AdminWorkspaceShell(
            permission_service=self._permission_service,
            git_config_service=self._git_config_service,
            platform_context=self._platform_context,
            collaboration_manager=self._collaboration_manager,
            notification_service=self._notification_service,
            runtime_sync_service=self._sync_service,
            audit_service=self._audit_service,
            system_operations_service=self._system_operations_service,
            admin_data_reset_service=self._admin_data_reset_service,
            backup_operations_service=self._backup_operations_service,
            configuration_service=self._configuration_service,
        )
        self.admin_workspace.go_home.connect(self._go_home)
        self.central_stack.addWidget(self.admin_workspace)

    # ===== Poller Connection =====

    def _connect_poller(self) -> None:
        if self._poller is None:
            logger.debug("Poller not available, skipping connection")
            return
        self._poller.snapshot_changed.connect(self._on_poller_snapshot_changed)
        self._poller.lease_renewal_failed.connect(self._on_lease_renewal_failed)
        logger.info("Connected CollaborationPoller to MainWindow")

    def _on_poller_snapshot_changed(self, snapshot: CollaborationSnapshot) -> None:
        if QThread.currentThread() != self.thread():
            QTimer.singleShot(
                0,
                lambda snapshot=snapshot: self._apply_poller_snapshot(snapshot),
            )
        else:
            self._apply_poller_snapshot(snapshot)

    def _apply_poller_snapshot(self, snapshot: CollaborationSnapshot) -> None:
        self._reconcile_waiting_transaction(snapshot)
        self._update_waiting_status()
        self._project_holder_waiting_requests(snapshot)

    def _reconcile_waiting_transaction(
        self,
        snapshot: CollaborationSnapshot,
    ) -> None:
        if self._transaction.state != WriteTransactionState.WAITING:
            return
        # A stale/error snapshot is last-known-good observation, not proof that
        # this request disappeared from the authoritative queue.
        if snapshot.is_stale or snapshot.poll_status != "success":
            return

        waiting_started_at = self._transaction.get_waiting_started_at()
        observation_started_at = getattr(
            snapshot,
            "observation_started_at",
            None,
        )
        if (
            waiting_started_at is not None
            and observation_started_at is not None
            and observation_started_at < waiting_started_at
        ):
            logger.debug(
                "Ignoring pre-request collaboration snapshot while WAITING: "
                "poll_started=%s waiting_started=%s",
                observation_started_at,
                waiting_started_at,
            )
            return

        current_session = self._collaboration_manager.get_session_id()
        expected_request_id = getattr(
            self._transaction,
            "_waiting_request_id",
            "",
        )
        requests = snapshot.queue.get("requests") or []
        own_request = next(
            (
                request
                for request in requests
                if request.get("session_id") == current_session
                and (
                    not expected_request_id
                    or request.get("request_id") == expected_request_id
                )
            ),
            None,
        )

        if own_request is None:
            confirmed = getattr(type(self._collaboration_manager), "has_verified_waiting_grant", None)
            if callable(confirmed) and self._collaboration_manager.has_verified_waiting_grant(expected_request_id):
                self._transaction.begin_grant()
                self._transaction.on_write_granted()
                self._update_write_buttons()
                return
            reconcile = getattr(type(self._collaboration_manager), "reconcile_waiting_request", None)
            if callable(reconcile) and not self._collaboration_manager.reconcile_waiting_request(expected_request_id):
                return
            self._transaction.cancel_waiting(
                "Authoritative WRITE queue no longer contains this request"
            )
            self.statusBar().showMessage(
                "Your editing request is no longer in the queue. "
                "Start editing again if you still need write access.",
                8000,
            )
            self._update_write_buttons()
            return

        # Keep the displayed position aligned with the shared canonical order.
        for index, request in enumerate(requests, start=1):
            if request is own_request:
                self._transaction._waiting_position = index
                break

    def _project_holder_waiting_requests(
        self,
        snapshot: CollaborationSnapshot,
    ) -> None:
        if not self._transaction.is_editing:
            self.app_top_bar.set_waiting_requests(0)
            self._last_holder_waiting_request_count = 0
            return

        current_session = self._collaboration_manager.get_session_id()
        queue = snapshot.queue or {}
        requests = [
            request
            for request in (queue.get("requests") or [])
            if request.get("status", "pending") == "pending"
            and request.get("session_id") != current_session
        ]
        count = len(requests)
        next_username = ""
        if requests:
            next_username = str(requests[0].get("username") or "").strip()

        previous_count = getattr(self, "_last_holder_waiting_request_count", 0)
        self._last_holder_waiting_request_count = count
        self.app_top_bar.set_waiting_requests(count, next_username)

        if count > 0 and count != previous_count:
            if count == 1 and next_username:
                message = f"{next_username} is waiting for editing access."
            elif next_username:
                message = f"{count} users are waiting for editing access. Next: {next_username}."
            else:
                message = f"{count} users are waiting for editing access."
            self.statusBar().showMessage(message, 8000)

    def _on_lease_renewal_failed(self, payload) -> None:
        if self._transaction.state == WriteTransactionState.RECOVERY_REQUIRED:
            self._update_write_buttons()
            return
        if not self._transaction.is_editing:
            return
        detail = ""
        if isinstance(payload, dict):
            detail = str(payload.get("error") or "").strip()
        reason = "Active editing lease renewal failed"
        if detail:
            reason = f"{reason}: {detail}"
        logger.warning(
            "Editing authority pause requested; source=LEASE_RENEWAL_FAILED "
            "last_activity_at=%s detail=%s",
            self._last_user_activity_at.isoformat(timespec="seconds"),
            detail or "renewal_failed",
        )
        if self._transaction.pause_editing_for_lost_authority(reason):
            self.statusBar().showMessage(
                "WRITE lease renewal failed. Editing was paused for data safety; this was not an inactivity timeout.",
                10000,
            )
            self._update_write_buttons()

    def _on_editing_idle_timeout(self) -> None:
        if not self._transaction.is_editing:
            return

        elapsed_ms = int(
            (time.monotonic() - self._last_user_activity_monotonic) * 1000
        )
        # Defend against a stale/queued timeout callback racing with a recent
        # user interaction. The monotonic activity clock is authoritative.
        if elapsed_ms < self.EDITING_IDLE_TIMEOUT_MS:
            remaining_ms = max(
                1,
                self.EDITING_IDLE_TIMEOUT_MS - elapsed_ms,
            )
            logger.info(
                "Ignoring stale editing idle timeout callback; "
                "last_activity_at=%s elapsed_ms=%s remaining_ms=%s",
                self._last_user_activity_at.isoformat(timespec="seconds"),
                elapsed_ms,
                remaining_ms,
            )
            self._editing_idle_timer.start(remaining_ms)
            return

        logger.warning(
            "Editing idle timeout confirmed; source=IDLE_TIMER "
            "last_activity_at=%s elapsed_ms=%s threshold_ms=%s",
            self._last_user_activity_at.isoformat(timespec="seconds"),
            elapsed_ms,
            self.EDITING_IDLE_TIMEOUT_MS,
        )
        if self._transaction.pause_editing_for_idle_timeout():
            self.statusBar().showMessage(
                "Editing paused after 30 minutes of inactivity. Recover editing to continue.",
                10000,
            )
            self._update_write_buttons()

    def _record_user_activity(self, source: str) -> None:
        self._last_user_activity_monotonic = time.monotonic()
        self._last_user_activity_at = datetime.now()
        if self._transaction is not None and self._transaction.is_editing:
            self._editing_idle_timer.start(self.EDITING_IDLE_TIMEOUT_MS)
            logger.debug(
                "Editing activity observed; source=%s at=%s",
                source,
                self._last_user_activity_at.isoformat(timespec="seconds"),
            )

    def _arm_editing_idle_timer(self) -> None:
        if self._transaction.is_editing:
            # Starting the editing-state timer is not itself user activity.
            # Only initialize the activity clock when entering Editing with no
            # timer currently armed; later system/UI refreshes must not extend it.
            if not self._editing_idle_timer.isActive():
                self._last_user_activity_monotonic = time.monotonic()
                self._last_user_activity_at = datetime.now()
                self._editing_idle_timer.start(self.EDITING_IDLE_TIMEOUT_MS)
        else:
            self._editing_idle_timer.stop()

    def eventFilter(self, watched, event):
        activity_types = {
            QEvent.Type.KeyPress,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.Wheel,
            QEvent.Type.TouchBegin,
            QEvent.Type.InputMethod,
            QEvent.Type.Shortcut,
        }
        if event.type() in activity_types:
            self._record_user_activity(event.type().name)
        return super().eventFilter(watched, event)

    def _update_poller_status(self) -> None:
        if self._poller is None:
            return
        try:
            self._poller.get_status()
        except Exception:
            logger.debug("Unable to read collaboration poller status", exc_info=True)

    # ===== Application write state =====

    def _setup_collaboration_status_bar(self) -> None:
        """Bind legacy transaction attributes to ApplicationTopBar V2.

        The QStatusBar remains available only for short-lived notifications.
        """
        status_bar = self.statusBar()
        status_bar.clearMessage()
        status_bar.setSizeGripEnabled(False)
        status_bar.setStyleSheet(
            f"QStatusBar {{ background: {COLORS['surface_page']}; color: {COLORS['text_muted']}; "
            f"border-top: 1px solid {COLORS['border_subtle']}; font-family: {FONT_FAMILY}; "
            f"font-size: {TYPOGRAPHY['caption']}px; padding: 0 {SPACING['sm']}px; }}"
        )

        self.mode_label = self.app_top_bar.mode_label
        self.user_label = self.app_top_bar.user_label
        self.version_label = self.app_top_bar.version_label
        self.sync_label = self.app_top_bar.sync_label

        # Legacy tests and integrations still observe this attribute directly.
        # It is intentionally hidden; the visible writer projection lives in
        # ApplicationTopBar V2 and is updated in the same method below.
        self.waiting_indicator = QLabel("● No active editor")
        self.waiting_indicator.setVisible(False)

        self.start_edit_btn = self.app_top_bar.start_edit_btn
        self.finish_edit_btn = self.app_top_bar.finish_edit_btn
        self.cancel_btn = self.app_top_bar.cancel_btn
        self.tx_state_label = self.app_top_bar.tx_state_label
        self._collab_status_widget = self.app_top_bar
        self._update_write_buttons()

    def _update_write_buttons(self) -> None:
        if self._transaction is None:
            self._update_write_actions(self._collaboration_manager.is_writing())
            return
        state = self._transaction.state
        is_editing = self._transaction.is_editing

        from centermanager.platform.sync.offline_read_state import offline_read_active
        if offline_read_active() and state == WriteTransactionState.IDLE:
            self.start_edit_btn.setVisible(True)
            self.start_edit_btn.setEnabled(False)
            self.start_edit_btn.setText("Offline - READ only")
            self.finish_edit_btn.setVisible(False)
            self.cancel_btn.setVisible(False)
            self.app_top_bar.set_transaction_text("Offline READ - cached data")
            self.app_top_bar.set_mode("READ", "warning")
            self._update_write_actions(False)
            self._editing_idle_timer.stop()
            return

        if state == WriteTransactionState.RECOVERY_REQUIRED:
            self.start_edit_btn.setVisible(False)
            self.finish_edit_btn.setVisible(False)
            self.cancel_btn.setVisible(False)
            self.app_top_bar.set_transaction_text("Local data protected - recovery required")
            self.app_top_bar.set_mode("RECOVERY", "warning")
            self.app_top_bar.set_editor_state("Inspect preserved local work before synchronization", "warning")
            self.statusBar().showMessage(self._transaction.last_start_error)
            self._update_write_actions(False)
            self._editing_idle_timer.stop()
            return

        if state in (
            WriteTransactionState.FINISHING,
            WriteTransactionState.FINISHING_WAITING_FOR_COLLABORATION,
            WriteTransactionState.FINISHING_STALE,
            WriteTransactionState.EDITING_STALE,
        ):
            self.start_edit_btn.setVisible(False)
            self.finish_edit_btn.setVisible(False)
            self.cancel_btn.setVisible(False)
            if state == WriteTransactionState.FINISHING:
                self.app_top_bar.set_transaction_text("Finishing...")
            elif state == WriteTransactionState.FINISHING_WAITING_FOR_COLLABORATION:
                self.app_top_bar.set_transaction_text("Waiting for collaboration...")
            else:
                reason = self._transaction.stale_editing_reason
                self.app_top_bar.set_transaction_text(
                    "Editing paused - recovery required"
                    + (f" ({reason})" if reason else "")
                )
                self.start_edit_btn.setVisible(True)
                self.start_edit_btn.setEnabled(True)
                self.start_edit_btn.setText("Recover editing")
            self.app_top_bar.set_mode("FINISHING", "warning")
            self._update_write_actions(False)
            self._editing_idle_timer.stop()
            return

        if state == WriteTransactionState.IDLE:
            self.app_top_bar.set_waiting_requests(0)
            self._last_holder_waiting_request_count = 0
            self.start_edit_btn.setText("Start editing")
            self.start_edit_btn.setEnabled(True)
            self.start_edit_btn.setVisible(True)
            self.finish_edit_btn.setText("Finish editing")
            self.finish_edit_btn.setVisible(False)
            self.cancel_btn.setVisible(False)
            self.app_top_bar.set_transaction_text("Ready")
        elif state == WriteTransactionState.WAITING:
            self.start_edit_btn.setText("Waiting...")
            self.start_edit_btn.setEnabled(False)
            self.start_edit_btn.setVisible(True)
            self.finish_edit_btn.setVisible(False)
            self.cancel_btn.setVisible(True)
            lock_status = self._collaboration_manager.get_lock_status()
            owner = lock_status.get("owner", "Unknown")
            pos = self._transaction.get_waiting_position()
            getter = getattr(type(self._collaboration_manager), "get_waiting_diagnostic", None)
            detail = self._collaboration_manager.get_waiting_diagnostic() if callable(getter) else ""
            handoff_getter = getattr(
                type(self._collaboration_manager), "get_waiting_handoff_code", None
            )
            handoff_code = (
                self._collaboration_manager.get_waiting_handoff_code()
                if callable(handoff_getter) else ""
            )
            # A queue-head request with no current editor is not necessarily
            # grantable: display the exact non-sensitive handoff stage, not
            # the misleading "Waiting (pos 1) - None".
            if detail:
                waiting_text = detail
            elif handoff_code:
                waiting_text = f"Waiting (pos {pos}) - {handoff_code}"
            elif lock_status.get("state") == "RECLAIMABLE":
                waiting_text = f"Waiting (pos {pos}) - previous lease expired; verifying lock"
            elif lock_status.get("state") == "ABSENT":
                waiting_text = f"Waiting (pos {pos}) - verifying Git lock acquisition"
            else:
                waiting_text = f"Waiting (pos {pos}) - {owner or 'verifying remote WRITE authority'}"
            self.app_top_bar.set_transaction_text(waiting_text)
            # WAITING is already fully projected in the top bar. Avoid a
            # duplicate bottom-row notification that consumes vertical space.
            self.statusBar().clearMessage()
        elif is_editing:
            self.start_edit_btn.setVisible(False)
            self.finish_edit_btn.setText("Finish editing")
            self.finish_edit_btn.setEnabled(True)
            self.finish_edit_btn.setVisible(True)
            self.cancel_btn.setVisible(False)
            self.app_top_bar.set_transaction_text("Editing")
            self.statusBar().showMessage("Editing mode - click Finish when done")
        elif state == WriteTransactionState.PUBLISHED_LOCK_RELEASE_PENDING:
            self.start_edit_btn.setVisible(False)
            self.finish_edit_btn.setText("Retry release")
            self.finish_edit_btn.setEnabled(True)
            self.finish_edit_btn.setVisible(True)
            self.cancel_btn.setVisible(False)
            self.app_top_bar.set_transaction_text("Published - releasing edit lock")
            self.app_top_bar.set_mode("FINISHING", "warning")
            self.app_top_bar.set_editor_state(
                "Changes are published; edit lock release is pending",
                "warning",
            )
            self.statusBar().showMessage(
                "Changes are already published. Retry releasing the edit lock; "
                "the data will not be published again."
            )
            self._update_write_actions(False)
            self._editing_idle_timer.stop()
            return
        elif state == WriteTransactionState.PUBLISH_CONFLICT:
            self.start_edit_btn.setVisible(False)
            self.finish_edit_btn.setVisible(False)
            self.cancel_btn.setVisible(True)
            self.app_top_bar.set_transaction_text("Data changed on another computer")
            self.app_top_bar.set_mode("CONFLICT", "danger")
            self.app_top_bar.set_editor_state("Resolve before editing", "danger")
            self.statusBar().showMessage("MAIN conflict: please refresh and try again")
            if not getattr(self, "_conflict_dialog_shown", False):
                self._conflict_dialog_shown = True
                QMessageBox.warning(
                    self,
                    "Data Changed",
                    "The data was changed on another computer.\n\n"
                    "Please refresh before finishing your changes.",
                )
            self._update_write_actions(False)
            return
        else:
            self.start_edit_btn.setVisible(False)
            self.finish_edit_btn.setVisible(False)
            self.cancel_btn.setVisible(False)
            state_display = {
                WriteTransactionState.LOCAL_SAVED: "Saved, pending publish",
                WriteTransactionState.PUBLISHING: "Publishing...",
                WriteTransactionState.PUBLISHED: "Published",
                WriteTransactionState.FAILED: "Failed",
                WriteTransactionState.OFFLINE_PENDING_PUBLISH: "Offline, pending publish",
            }.get(state, state.name)
            self.app_top_bar.set_transaction_text(state_display)

        self._update_waiting_status()
        self._update_write_actions(is_editing)
        self._arm_editing_idle_timer()
        self._update_poller_status()

    def _update_lock_owner_display(self) -> None:
        if not self._collaboration_manager.is_initialized():
            return
        lock_status = self._collaboration_manager.get_lock_status()
        is_locked = lock_status.get("locked", False)
        owner = lock_status.get("owner") or lock_status.get("username")
        session_id = lock_status.get("session_id")
        current_session = self._collaboration_manager.get_session_id()
        if lock_status.get("state") == "UNKNOWN":
            owner_display = "WRITE authority cannot be verified. Check Git connectivity."
        elif lock_status.get("state") == "GRACE":
            owner_display = "WRITE lease is in the clock-skew safety window."
        elif is_locked and owner:
            if session_id == current_session:
                owner_display = f"You are editing as {owner}"
            else:
                owner_display = f"{owner} is editing"
        else:
            owner_display = "No active editor"
        self.statusBar().showMessage(owner_display, 5000)
        self._update_waiting_status()

    def _update_waiting_status(self) -> None:
        """Project writer ownership to both the V2 shell and legacy observer."""
        if self._transaction is None:
            return
        if self._transaction.state == WriteTransactionState.RECOVERY_REQUIRED:
            return
        try:
            lock_status = self._collaboration_manager.get_lock_status()
        except Exception:
            logger.exception("Failed to read collaboration lock status")
            lock_status = {}

        is_locked = lock_status.get("locked", False)
        owner = lock_status.get("owner") or lock_status.get("username")
        lock_session = lock_status.get("session_id")
        current_session = self._collaboration_manager.get_session_id()

        if lock_status.get("state") == "UNKNOWN":
            self.waiting_indicator.setText("⚠ WRITE authority unknown")
            self.app_top_bar.set_mode("READ", "warning")
            self.app_top_bar.set_editor_state("Unable to verify WRITE authority", "warning")
        elif lock_status.get("state") == "GRACE":
            self.waiting_indicator.setText("⏳ Waiting for clock-skew safety window")
            self.app_top_bar.set_mode("READ", "warning")
            self.app_top_bar.set_editor_state("WRITE lease safety window", "warning")
        elif self._transaction.is_editing:
            self.waiting_indicator.setText("✏️ You are editing")
            self.app_top_bar.set_mode("WRITE", "success")
            self.app_top_bar.set_editor_state("You are editing", "success")
        elif is_locked:
            owner_text = owner or "Another user"
            self.waiting_indicator.setText(f"🔒 {owner_text} is editing")
            if lock_session == current_session:
                # The collaboration lock can briefly outlive the transaction
                # projection while finishing. Treat that transient state as
                # local ownership rather than another-user contention.
                self.app_top_bar.set_mode("READ", "neutral")
                self.app_top_bar.set_editor_state("Finishing your edit session", "neutral")
            else:
                self.app_top_bar.set_mode("READ", "warning")
                self.app_top_bar.set_editor_state(f"{owner_text} is editing", "warning")
        else:
            self.waiting_indicator.setText("● No active editor")
            self.app_top_bar.set_mode("READ", "neutral")
            self.app_top_bar.set_editor_state("No active editor", "neutral")

    def _update_write_actions(self, enabled: bool) -> None:
        for i in range(self.central_stack.count()):
            widget = self.central_stack.widget(i)
            if hasattr(widget, "set_write_enabled"):
                widget.set_write_enabled(enabled)

    def set_write_enabled(self, enabled: bool) -> None:
        self._update_write_actions(enabled)

    # ===== Transaction Actions =====

    def _on_start_editing(self) -> None:
        from centermanager.platform.sync.offline_read_state import offline_read_active
        if offline_read_active():
            self.statusBar().showMessage(
                "Offline READ: Start Editing requires an authenticated Git MAIN sync.", 8000,
            )
            self._update_write_buttons()
            return

        if self._transaction.state in (
            WriteTransactionState.EDITING_STALE,
            WriteTransactionState.FINISHING_STALE,
        ):
            logger.info("Recovering stale editing session")
            if self._transaction.recover_stale_editing():
                self.statusBar().showMessage(
                    "Editing authority recovered. You can continue your work.",
                    5000,
                )
            else:
                reason = self._transaction.last_start_error or "Editing recovery failed."
                self.statusBar().showMessage(reason, 8000)
            self._update_write_buttons()
            return

        if not (
            self._transaction.can_edit
            or self._transaction.state == WriteTransactionState.WAITING
        ):
            return

        def save_local() -> bool:
            logger.info("Start editing - saving local data...")
            if hasattr(self.student_workspace, "dashboard_page"):
                try:
                    self.student_workspace.dashboard_page.refresh()
                    return True
                except Exception:
                    logger.exception("Save failed")
                    return False
            return True

        poller = self._poller
        if poller is not None:
            poller.pause_observation()
        try:
            success = self._transaction.start_editing(save_local)
        finally:
            if poller is not None:
                poller.resume_observation()
        if success:
            self._transaction._has_changes = False
            self.statusBar().showMessage(
                "Editing started. Make your changes, then click Finish Editing.",
                3000,
            )
            self._update_write_buttons()
        elif self._transaction.state == WriteTransactionState.WAITING:
            # Queueing is a successful collaboration outcome, not an
            # acquisition error. The top bar owns the persistent WAITING UI.
            self.statusBar().clearMessage()
            self._update_write_buttons()
        else:
            self.statusBar().showMessage(
                self._transaction.last_start_error
                or "Could not acquire write lock.",
                5000,
            )
            self._update_write_buttons()

    def _on_finish_editing(self) -> None:
        if not self._transaction.is_editing:
            return

        def save_local() -> bool:
            logger.info("Finishing editing - saving local data...")
            self._transaction.mark_dirty()
            if hasattr(self.student_workspace, "dashboard_page"):
                try:
                    self.student_workspace.dashboard_page.refresh()
                    return True
                except Exception:
                    logger.exception("Save failed")
                    return False
            return True

        def on_publish_success():
            report_warning = self._transaction.report_warning
            self.statusBar().showMessage(
                report_warning or "Changes published; local reports generated.",
                0 if report_warning else 3000,
            )
            logger.info("Publish success - updating UI")
            self._update_write_buttons()
            if hasattr(self.student_workspace, "dashboard_page"):
                self.student_workspace.dashboard_page.refresh()
            if hasattr(self.student_workspace, "list_page"):
                self.student_workspace.list_page.refresh()
            if self._closing_requested:
                self._closing_requested = False
                if not report_warning:
                    QTimer.singleShot(500, self.close)

        def on_publish_failure(error: str):
            logger.error(f"Publish failure: {error}")
            QMessageBox.warning(
                self,
                "Publish Failed",
                f"Could not publish changes: {error}\n\n"
                "Your changes are saved locally but not shared.\n"
                "You can Retry or Continue Offline.",
            )
            self._update_write_buttons()
            if self._closing_requested:
                self._closing_requested = False

        poller = self._poller
        if poller is not None:
            poller.pause_observation()
        try:
            success = self._transaction.finish_editing(
                save_callback=save_local,
                on_publish_success=on_publish_success,
                on_publish_failure=on_publish_failure,
            )
        finally:
            if poller is not None:
                poller.resume_observation()

        if success and not self._transaction.is_editing:
            self._update_waiting_status()

        self._update_write_buttons()
        if success and self._transaction.report_warning:
            QMessageBox.warning(self, "Reports Incomplete", self._transaction.report_warning)

        if not success and self._transaction.state == WriteTransactionState.FAILED:
            self._show_publish_failure_dialog()
        if (
            not success
            and self._transaction.state == WriteTransactionState.PUBLISH_CONFLICT
        ):
            self._conflict_dialog_shown = False
            return

    def _show_publish_failure_dialog(self) -> None:
        msg = QMessageBox(self)
        msg.setWindowTitle("Publish Failed")
        msg.setText("Publishing changes failed.")
        msg.setInformativeText("What would you like to do?")
        retry_btn = msg.addButton("Retry", QMessageBox.ActionRole)
        offline_btn = msg.addButton("Continue Offline", QMessageBox.ActionRole)
        msg.exec()

        clicked = msg.clickedButton()
        if clicked == retry_btn:
            if self._transaction.retry_publish():
                self.statusBar().showMessage("Publish successful.", 3000)
                self._update_write_buttons()
            else:
                self._show_publish_failure_dialog()
        elif clicked == offline_btn:
            self._transaction.continue_offline()
            self.statusBar().showMessage(
                "Working offline. Changes will be published later.",
                3000,
            )
            self._update_write_buttons()

    # ===== Domain Event Handlers =====

    def _connect_domain_events(self) -> None:
        # These handlers only mark the open transaction dirty.
        if self._event_bus and self._transaction is not None:
            self._event_bus.register(StudentArchived, self._on_student_archived_event)
            self._event_bus.register(StudentActivated, self._on_student_activated_event)
            self._event_bus.register(StudentUpdated, self._on_student_updated_event)
            self._event_bus.register(
                StudentAssessmentChanged,
                self._on_student_assessment_changed_event,
            )
            self._event_bus.register(
                StudentEnrollmentChanged,
                self._on_student_enrollment_changed_event,
            )
            self._event_bus.register(StudentDeleted, self._on_student_deleted_event)

            from centermanager.services.parent_service import (
                ParentAdded,
                ParentUpdated,
                ParentDeleted,
            )

            self._event_bus.register(ParentAdded, self._on_parent_event)
            self._event_bus.register(ParentUpdated, self._on_parent_event)
            self._event_bus.register(ParentDeleted, self._on_parent_event)
            logger.info("MainWindow registered Student and Parent events")

    def _on_parent_event(self, event) -> None:
        if self._transaction.is_editing:
            student_id = getattr(event, "student_id", None)
            if student_id is not None:
                self._transaction.mark_student_dirty(student_id)
                logger.info(
                    "Transaction marked dirty: student aggregate parent event %s (student_id=%s)",
                    event.__class__.__name__,
                    student_id,
                )
            else:
                self._transaction.mark_dirty()
                logger.warning(
                    "Parent event %s has no student_id; only transaction marked dirty",
                    event.__class__.__name__,
                )

    def _on_student_archived_event(self, event: StudentArchived) -> None:
        if self._transaction.is_editing:
            self._transaction.mark_student_dirty(event.student_id)
            logger.info(
                f"Transaction marked dirty: student archive "
                f"(id={event.student_id}, code={event.student_code})"
            )

    def _on_student_activated_event(self, event: StudentActivated) -> None:
        if self._transaction.is_editing:
            self._transaction.mark_student_dirty(event.student_id)
            logger.info(
                f"Transaction marked dirty: student activate "
                f"(id={event.student_id}, code={event.student_code})"
            )

    def _on_student_updated_event(self, event: StudentUpdated) -> None:
        if self._transaction.is_editing:
            self._transaction.mark_student_dirty(event.student_id)
            logger.info(
                "Transaction marked dirty: student update (id=%s, code=%s)",
                event.student_id,
                event.student_code,
            )

    def _on_student_assessment_changed_event(
        self,
        event: StudentAssessmentChanged,
    ) -> None:
        if self._transaction.is_editing:
            self._transaction.mark_student_dirty(event.student_id)
            logger.info(
                "Transaction marked dirty: student assessment %s "
                "(student_id=%s, assessment_id=%s)",
                event.action,
                event.student_id,
                event.assessment_id,
            )

    def _on_student_enrollment_changed_event(
        self,
        event: StudentEnrollmentChanged,
    ) -> None:
        if self._transaction.is_editing:
            self._transaction.mark_student_dirty(event.student_id)
            logger.info(
                "Transaction marked dirty: enrollment %s "
                "(student_id=%s, enrollment_id=%s, class_id=%s)",
                event.action,
                event.student_id,
                event.enrollment_id,
                event.class_id,
            )

    def _on_student_deleted_event(self, event: StudentDeleted) -> None:
        if self._transaction.is_editing:
            self._transaction.mark_dirty()
            logger.info(
                f"Transaction marked dirty: student delete "
                f"(id={event.student_id}, code={event.student_code})"
            )

    # ===== Collaboration Event Handling =====

    def _connect_collaboration_events(self) -> None:
        self._collaboration_manager._event_bus.register(
            ModeChanged,
            self._on_mode_changed,
        )
        self._collaboration_manager._event_bus.register(
            WriteGranted,
            self._on_write_granted,
        )
        self._collaboration_manager._event_bus.register(
            WriteReleased,
            self._on_write_released,
        )

        if self._sync_service is not None:
            self._sync_service._event_bus.register(
                SyncStatusChanged,
                self._on_sync_status_changed,
            )
            self._sync_service._event_bus.register(
                SynchronizationCompleted,
                self._on_sync_completed,
            )
            self._sync_service._event_bus.register(
                SynchronizationFailed,
                self._on_sync_failed,
            )
            self._sync_service._event_bus.register(
                ReloadRequired,
                self._on_reload_required,
            )

    def _on_mode_changed(self, event: ModeChanged) -> None:
        self._update_write_buttons()

    def _on_write_granted(self, event) -> None:
        if (
            event.session_id == self._collaboration_manager.get_session_id()
            and self._transaction.state
            in (WriteTransactionState.WAITING, WriteTransactionState.GRANTING)
            and getattr(self._transaction, "_waiting_request_id", "")
            == event.request_id
        ):
            self._transaction.on_write_granted()
        self.statusBar().showMessage(
            f"Write access granted to {event.username}",
            3000,
        )
        self._update_write_buttons()
        self._update_waiting_status()

    def _on_write_released(self, event) -> None:
        self.statusBar().showMessage(
            f"Write access released by {event.username}",
            3000,
        )
        self._update_write_buttons()
        if self._transaction.state == WriteTransactionState.WAITING:
            logger.info("WriteReleased while waiting, checking auto-grant")
            QTimer.singleShot(500, self._update_waiting_status)
        if self._sync_service is not None:
            logger.info("WriteReleased: triggering check_for_updates")
            QTimer.singleShot(500, self._sync_service.check_for_updates)

    def _on_cancel_waiting(self) -> None:
        if self._transaction.state == WriteTransactionState.WAITING:
            if self._transaction.cancel_editing():
                self.statusBar().showMessage("Write request cancelled.")
                self._update_write_buttons()
            else:
                self.statusBar().showMessage(
                    "Failed to cancel request.",
                    3000,
                )

    def _on_sync_status_changed(self, event: SyncStatusChanged) -> None:
        if QThread.currentThread() != self.thread():
            QTimer.singleShot(
                0,
                lambda: self._on_sync_status_changed_ui(event),
            )
        else:
            self._on_sync_status_changed_ui(event)

    def _on_sync_status_changed_ui(self, event: SyncStatusChanged) -> None:
        if self._sync_service is not None:
            self.app_top_bar.set_sync_status(event.new_status)
            if event.new_status == "failed":
                self.statusBar().showMessage(
                    "Synchronization failed. Check logs.",
                    3000,
                )

    def _on_sync_completed(self, event: SynchronizationCompleted) -> None:
        if QThread.currentThread() != self.thread():
            QTimer.singleShot(
                0,
                lambda: self._on_sync_completed_ui(event),
            )
        else:
            self._on_sync_completed_ui(event)

    def _on_sync_completed_ui(self, event: SynchronizationCompleted) -> None:
        if self._sync_service is not None:
            self.statusBar().showMessage(
                f"Runtime updated to v{event.new_version}",
                3000,
            )
            self.app_top_bar.set_runtime_version(str(event.new_version))
            if self.central_stack.currentWidget() == self.student_workspace:
                self.student_workspace.refresh_current_student()

    def _on_sync_failed(self, event: SynchronizationFailed) -> None:
        if QThread.currentThread() != self.thread():
            QTimer.singleShot(
                0,
                lambda: self._on_sync_failed_ui(event),
            )
        else:
            self._on_sync_failed_ui(event)

    def _on_sync_failed_ui(self, event: SynchronizationFailed) -> None:
        if self._sync_service is not None:
            self.app_top_bar.set_sync_status("failed")
            self.statusBar().showMessage(
                f"Sync failed: {event.error}",
                3000,
            )

    def _on_reload_required(self, event: ReloadRequired) -> None:
        if QThread.currentThread() != self.thread():
            QTimer.singleShot(
                0,
                lambda: self._on_reload_required_ui(event),
            )
        else:
            self._on_reload_required_ui(event)

    def _on_reload_required_ui(self, event: ReloadRequired) -> None:
        logger.info(
            f"[MainWindow] Reload required: version {event.new_version}, "
            f"reason: {event.reason}"
        )
        current_widget = self.central_stack.currentWidget()
        if current_widget == self.student_workspace:
            self.student_workspace.refresh()
            self.student_workspace.refresh_current_student()
            logger.info(
                "[MainWindow] Student workspace refreshed after reload required"
            )
        elif current_widget == self.home_page:
            self.home_page.refresh()
            logger.info("[MainWindow] Home page refreshed after reload required")
        self.app_top_bar.set_runtime_version(str(event.new_version))
        self.statusBar().showMessage(
            f"Runtime updated to version {event.new_version}",
            3000,
        )

    # ===== Workspace Navigation =====

    def _on_global_navigation(self, target: str) -> None:
        if target == "home":
            self._go_home()
            return
        if target == "settings":
            if self._permission_helper.has_permission("user.manage"):
                self._on_workspace_selected("admin")
                self.admin_workspace.navigate_to("settings")
                self.global_sidebar.set_active("settings")
            else:
                self.statusBar().showMessage("Permission denied for settings")
            return
        if target == "reports":
            self._on_workspace_selected("student")
            self.student_workspace.navigate_to("analytics")
            self.global_sidebar.set_active("reports")
            return
        self._on_workspace_selected(target)

    def _can_access_employee_workspace(self) -> bool:
        return self._employee_service.can_access_workspace(get_current_user())

    def _employee_start_page(self) -> str:
        if self._employee_service.can_view_all(get_current_user()):
            return "employees"
        return "profile"

    def _on_workspace_selected(self, workspace_id: str) -> None:
        permission_map = {
            "student": None,
            "teacher": "teacher.view",
            "class": "class.view",
            "finance": "finance.view",
            "employee": None,
            "admin": "user.manage",
        }

        required_perm = permission_map.get(workspace_id)
        if required_perm:
            if not self._permission_helper.has_permission(required_perm):
                self.statusBar().showMessage(
                    f"Permission denied for {workspace_id}"
                )
                return

        if workspace_id == "employee":
            if not self._can_access_employee_workspace():
                self.statusBar().showMessage(
                    "Permission denied for employee workspace"
                )
                return

        self.records.forget_trail()
        if workspace_id == "student":
            self.global_sidebar.set_active("student")
            self.central_stack.setCurrentWidget(self.student_workspace)
            if self.student_workspace._current_student_id is not None:
                self.student_workspace.show_student(
                    self.student_workspace._current_student_id
                )
            else:
                self.student_workspace.navigate_to("dashboard")
            self.statusBar().showMessage("Student Workspace")
            self._update_waiting_status()
        elif workspace_id == "teacher":
            self.global_sidebar.set_active("teacher")
            self.central_stack.setCurrentWidget(self.teacher_workspace)
            self.teacher_workspace.navigate_to("dashboard")
            self.statusBar().showMessage("Teacher Workspace")
            self._update_waiting_status()
        elif workspace_id == "class":
            self.global_sidebar.set_active("class")
            self.central_stack.setCurrentWidget(self.class_workspace)
            self.class_workspace.navigate_to("dashboard")
            self.statusBar().showMessage("Class Workspace")
            self._update_waiting_status()
        elif workspace_id == "finance":
            self.global_sidebar.set_active("finance")
            self.central_stack.setCurrentWidget(self.finance_workspace)
            self.finance_workspace.navigate_to("dashboard")
            self.statusBar().showMessage("Finance Workspace")
            self._update_waiting_status()
        elif workspace_id == "employee":
            self.global_sidebar.set_active("employee")
            self.central_stack.setCurrentWidget(self.employee_workspace)
            self.employee_workspace.navigate_to(self._employee_start_page())
            self.statusBar().showMessage("Employee Workspace")
            self._update_waiting_status()
        elif workspace_id == "admin":
            self.central_stack.setCurrentWidget(self.admin_workspace)
            self.admin_workspace.navigate_to("users")
            self.statusBar().showMessage("Admin Workspace")
            self._update_waiting_status()
        else:
            self.statusBar().showMessage(
                f"Workspace {workspace_id} not available"
            )

    def _go_home(self) -> None:
        self.records.forget_trail()
        self.global_sidebar.set_active("home")
        self.central_stack.setCurrentWidget(self.home_page)
        self.home_page.refresh()
        self.statusBar().showMessage("Home")
        self._update_waiting_status()

    def _on_go_to_finance(self) -> None:
        self._on_workspace_selected("finance")

    def _show_student_from_finance(self, student_id: int) -> None:
        """Open Student Detail from Finance Outstanding workflow."""
        self.records.open_student(student_id)

    def _on_navigate_to_class(self, class_id: int) -> None:
        self.records.open_class(class_id)

    # ===== Helper Methods =====

    def _refresh_student_list(self) -> None:
        try:
            students = self._student_service.list_students()
            self.student_workspace.list_page._students = students
            self.student_workspace.list_page.refresh()
        except Exception:
            logger.exception("Failed to refresh student list")

    def _apply_menu_permissions(self) -> None:
        self.global_sidebar.set_item_visible(
            "teacher",
            self._permission_helper.has_permission("teacher.view"),
        )
        self.global_sidebar.set_item_visible(
            "class",
            self._permission_helper.has_permission("class.view"),
        )
        self.global_sidebar.set_item_visible(
            "finance",
            self._permission_helper.has_permission("finance.view"),
        )
        self.global_sidebar.set_item_visible(
            "employee",
            self._can_access_employee_workspace(),
        )
        can_manage = self._permission_helper.has_permission("user.manage")
        self.global_sidebar.set_item_visible("settings", can_manage)
        self._refresh_home_cards()

    def _refresh_home_cards(self) -> None:
        """Show on Home what the permissions of the user allow."""
        self.home_page.refresh()

    def _on_attendance_updated(self) -> None:
        self.student_workspace.refresh_current_student()

    # ===== Close Event =====

    _LOSS_TEXT = "file có thể chưa được gửi hoặc chưa được lưu."

    def _work_that_would_be_lost(self) -> list[str]:
        return unfinished_work()

    def _may_cut_off_unfinished_work(self, leaving: str = "đóng") -> bool:
        """Ask before closing ends a transfer or an export; True if there is none."""
        work = self._work_that_would_be_lost()
        if not work:
            return True
        question = QMessageBox(self)
        question.setIcon(QMessageBox.Icon.Warning)
        question.setWindowTitle("Còn việc đang chạy")
        question.setTextFormat(Qt.TextFormat.PlainText)  # File names are shown as they are.
        question.setText(
            "Vẫn còn việc chưa xong:\n"
            + "\n".join(f"- {text}" for text in work)
            + f"\n\nNếu {leaving} bây giờ, việc này bị dừng giữa chừng: "
            + self._LOSS_TEXT
        )
        stay = question.addButton("Ở lại", QMessageBox.ButtonRole.RejectRole)
        close = question.addButton(f"Vẫn {leaving}", QMessageBox.ButtonRole.DestructiveRole)
        question.setDefaultButton(stay)
        question.setEscapeButton(stay)
        question.exec()
        if question.clickedButton() is not close:
            return False
        abandon_unfinished_work()
        return True

    def closeEvent(self, event) -> None:
        if self._transaction is not None and self._transaction.is_editing:
            msg = QMessageBox(self)
            msg.setWindowTitle("Unsaved Changes")
            msg.setText(
                "You are still editing.\nPlease finish editing before closing."
            )
            msg.setInformativeText("What would you like to do?")
            finish_btn = msg.addButton(
                "Finish Editing",
                QMessageBox.ActionRole,
            )
            stay_btn = msg.addButton("Stay", QMessageBox.ActionRole)
            msg.setDefaultButton(finish_btn)
            msg.exec()

            clicked = msg.clickedButton()
            if clicked == finish_btn:
                self._closing_requested = True
                self._on_finish_editing()
                event.ignore()
                return
            if clicked == stay_btn:
                event.ignore()
                return
            event.ignore()
            return

        if not self._may_cut_off_unfinished_work():
            event.ignore()
            return

        if hasattr(self, "student_workspace"):
            self.student_workspace.stop()
            self.student_workspace.dispose()

        if self._sync_service is not None:
            self._sync_service.stop()
        if self._poller is not None:
            self._poller.stop()

        self._collaboration_manager.shutdown()
        event.accept()
