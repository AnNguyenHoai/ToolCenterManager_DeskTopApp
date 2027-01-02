# -*- coding: utf-8 -*-
"""Authoritative forced-password-change orchestration.

Password changes mutate the shared database, so production startup must publish
them through the same WRITE transaction used by the rest of CenterManager.
This module deliberately owns no Git/DB synchronization logic; it only drives
the existing WriteTransactionManager and fails closed until publication
succeeds.
"""
from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox

from centermanager.core.current_user import set_current_user
from centermanager.platform.collaboration import WriteGranted
from centermanager.services.write_transaction import WriteTransactionState
from centermanager.ui.change_password_dialog import ChangePasswordDialog

logger = logging.getLogger(__name__)


class AuthoritativePasswordChangeCoordinator:
    """Keep the application restricted until a forced password is published."""

    def __init__(
        self,
        *,
        window,
        current_user: Any,
        permission_service,
        transaction_manager,
        collaboration_manager,
    ) -> None:
        self._window = window
        self._user_id = current_user.id
        self._role_id = getattr(current_user, "role_id", None)
        self._permission_service = permission_service
        self._transaction = transaction_manager
        self._collaboration_manager = collaboration_manager
        self._active = bool(getattr(current_user, "force_password_change", False))
        self._dialog_open = False
        self._failure_shown = False

        self._collaboration_manager._event_bus.register(
            WriteGranted,
            self._on_write_granted,
        )

    def start(self) -> None:
        if not self._active:
            return
        self._apply_restriction(
            "Cần đổi mật khẩu. Đang xin quyền sửa…"
        )
        self._request_write()

    def _apply_restriction(self, message: str) -> None:
        if hasattr(self._window, "central_stack"):
            self._window.central_stack.setEnabled(False)
        if hasattr(self._window, "app_top_bar"):
            self._window.app_top_bar.setEnabled(False)
            self._window.app_top_bar.set_transaction_text(message)
            self._window.app_top_bar.set_editor_state(
                "Cần đổi mật khẩu",
                "warning",
            )
        self._window.statusBar().showMessage(message)

    def _request_write(self) -> None:
        if not self._active:
            return

        if self._transaction.is_editing:
            QTimer.singleShot(0, self._open_change_dialog)
            return

        if self._transaction.state == WriteTransactionState.WAITING:
            self._apply_restriction(
                "Đang chờ người khác sửa xong rồi mới đổi được mật khẩu…"
            )
            return

        if self._transaction.state != WriteTransactionState.IDLE:
            self._fail_closed(
                "Chưa đổi được mật khẩu vì phiên sửa đang ở trạng thái "
                f"{self._transaction.state.name}."
            )
            return

        granted = self._transaction.start_editing()
        if granted:
            self._apply_restriction("Đã có quyền sửa. Đang đổi mật khẩu…")
            QTimer.singleShot(0, self._open_change_dialog)
            return

        if self._transaction.state == WriteTransactionState.WAITING:
            self._apply_restriction(
                "Đang chờ người khác sửa xong rồi mới đổi được mật khẩu…"
            )
            return

        self._fail_closed(
            self._transaction.last_start_error
            or "Chưa nhận được quyền sửa để đổi mật khẩu."
        )

    def _on_write_granted(self, event) -> None:
        if not self._active:
            return
        if event.session_id != self._collaboration_manager.get_session_id():
            return
        QTimer.singleShot(0, self._continue_after_grant)

    def _continue_after_grant(self) -> None:
        if not self._active:
            return
        if (
            self._transaction.state == WriteTransactionState.GRANTING
            or self._transaction.state == WriteTransactionState.WAITING
        ):
            self._transaction.on_write_granted()

        if self._transaction.is_editing:
            self._apply_restriction("Đã có quyền sửa. Đang đổi mật khẩu…")
            self._open_change_dialog()

    def _open_change_dialog(self) -> None:
        if not self._active or self._dialog_open or not self._transaction.is_editing:
            return

        # Re-read after WRITE acquisition because handoff may replace runtime DB.
        fresh_user = self._permission_service.get_user(self._user_id)
        if fresh_user is None:
            self._fail_closed("Tài khoản này không còn nữa.")
            return

        if (
            not getattr(fresh_user, "is_active", False)
            or getattr(fresh_user, "role_id", None) != self._role_id
        ):
            self._transaction.cancel_editing(force=True)
            self._abort_and_close(
                "Quyền của tài khoản đã thay đổi ở máy khác trong lúc "
                "máy này đang chờ. Hãy mở lại ứng dụng và "
                "đăng nhập lại để nhận đúng quyền."
            )
            return

        if not fresh_user.force_password_change:
            # The credential used at login is now stale relative to the
            # authoritative account state. Never grant workspace access on the
            # strength of the old password; release WRITE and require re-login.
            self._transaction.cancel_editing(force=True)
            self._abort_and_close(
                "Mật khẩu của tài khoản đã thay đổi ở máy khác trong lúc "
                "máy này đang chờ. Hãy mở lại ứng dụng và "
                "đăng nhập bằng mật khẩu hiện tại."
            )
            return

        self._dialog_open = True
        dialog = ChangePasswordDialog(fresh_user, self._permission_service)
        result = dialog.exec()
        self._dialog_open = False

        if result != ChangePasswordDialog.DialogCode.Accepted:
            self._abort_and_close(
                "Bạn chưa đổi mật khẩu. Ứng dụng sẽ đóng "
                "và chưa cho vào làm việc."
            )
            return

        # change_password() re-verifies current password against the fresh DB.
        # Finish Editing is the authoritative publication boundary.
        self._transaction.mark_dirty()
        published = self._transaction.finish_editing(
            save_callback=lambda: True,
            on_publish_success=self._on_publish_success,
            on_publish_failure=self._on_publish_failure,
        )
        if not published and not self._failure_shown:
            self._fail_closed(
                "Mật khẩu đã đổi trên máy này nhưng chưa đồng bộ được. "
                "Vì vậy chưa vào làm việc được."
            )

    def _on_publish_success(self) -> None:
        # WriteTransactionManager invokes this callback before it releases the
        # WRITE lease and resets itself to IDLE. Defer UI unlock to the next Qt
        # turn so normal edit controls cannot observe a half-finished state.
        QTimer.singleShot(0, self._verify_and_complete_after_publish)

    def _verify_and_complete_after_publish(self) -> None:
        if not self._active:
            return
        if self._transaction.state != WriteTransactionState.IDLE:
            QTimer.singleShot(0, self._verify_and_complete_after_publish)
            return

        fresh_user = self._permission_service.get_user(self._user_id)
        if fresh_user is None or fresh_user.force_password_change:
            self._fail_closed(
                "Đã đồng bộ mật khẩu nhưng chưa xác nhận được "
                "trạng thái tài khoản."
            )
            return
        self._complete(fresh_user)

    def _complete(self, user) -> None:
        set_current_user(user)
        self._window._current_user = user
        self._active = False
        if hasattr(self._window, "central_stack"):
            self._window.central_stack.setEnabled(True)
        if hasattr(self._window, "app_top_bar"):
            self._window.app_top_bar.setEnabled(True)
        self._window._update_write_buttons()
        self._window.statusBar().showMessage(
            "Đã đổi mật khẩu và đồng bộ.",
            5000,
        )
        logger.info(
            "Authoritative forced password change completed for user_id=%s",
            self._user_id,
        )

    def _on_publish_failure(self, error: str) -> None:
        self._fail_closed(
            "Chưa đồng bộ được mật khẩu mới. "
            f"Ứng dụng vẫn khóa. Chi tiết: {error}"
        )

    def _fail_closed(self, message: str) -> None:
        logger.error("Forced password change failed closed: %s", message)
        self._failure_shown = True
        self._apply_restriction("Chưa đổi được mật khẩu nên chưa vào làm việc được.")
        QMessageBox.critical(
            self._window,
            "Chưa đổi được mật khẩu",
            message + "\n\nHãy đóng ứng dụng, kiểm tra mạng rồi thử lại.",
        )

    def _abort_and_close(self, message: str) -> None:
        logger.warning(message)
        try:
            if self._transaction.is_waiting or self._transaction.is_editing:
                self._transaction.cancel_editing(force=True)
        except Exception:
            logger.exception("Failed to release password-change WRITE transaction")
        QMessageBox.information(
            self._window,
            "Cần đổi mật khẩu",
            message,
        )
        QTimer.singleShot(0, self._window.close)
