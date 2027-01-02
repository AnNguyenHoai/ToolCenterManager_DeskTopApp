# -*- coding: utf-8 -*-
"""Destination-bound workstation provisioning without exposing secrets."""

import json
import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog
from centermanager.services.git_config_service import GitConfig, GitConfigService
from centermanager.services.git_provisioning import (
    ProvisioningError,
    decrypt_bundle,
    parse_provisioning_payload,
    provision_workspace_database_key,
    write_destination_request,
)

logger = logging.getLogger(__name__)


class GitConfigDialog(AppDialog):
    """Provision destination Git access and, when required, the shared DB key."""

    config_saved = Signal()

    def __init__(
        self,
        git_config_service: GitConfigService,
        parent: Optional[QWidget] = None,
        *,
        require_database_key: bool = False,
    ) -> None:
        super().__init__(parent)
        self._git_config_service = git_config_service
        self._require_database_key = bool(require_database_key)
        self.setWindowTitle("Cấp quyền cho máy này")
        self.setMinimumSize(660, 380)
        self.setModal(True)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        header = QLabel("Cấp quyền cho máy này")
        set_role(header, "sectionTitle")
        layout.addWidget(header)

        secret_description = (
            "tài khoản Git và khóa dữ liệu chung"
            if self._require_database_key
            else "tài khoản Git"
        )
        desc = QLabel(
            f"Máy này, với người dùng Windows đang dùng, chưa có {secret_description}.\n\n"
            "1. Xuất tệp yêu cầu rồi gửi riêng tệp đó cho quản trị viên.\n"
            "2. Nhờ quản trị viên tạo gói cấp quyền cho máy này từ một máy "
            "đã được cấp quyền.\n"
            "3. Nhập gói đã mã hóa mà quản trị viên gửi lại.\n\n"
            "Mật khẩu và khóa không hiện ra và cũng không phải gõ trên máy này. Nhập xong, chúng được "
            "Windows mã hóa và giữ trên máy."
        )
        desc.setWordWrap(True)
        set_role(desc, "quiet")
        layout.addWidget(desc)

        portable = self._git_config_service.get_portable_config()
        if portable is not None:
            metadata = QLabel(
                f"Kho dữ liệu: {portable.repository_url}\n"
                f"Tên đăng nhập: {portable.username}\n"
                f"Nhánh: {portable.branch or 'main'}"
            )
            metadata.setWordWrap(True)
            set_role(metadata, "note")
            layout.addWidget(metadata)

        self.status_label = QLabel(
            "Máy này chưa được cấp quyền."
        )
        self.status_label.setWordWrap(True)
        set_role(self.status_label, "attention")
        layout.addWidget(self.status_label)

        buttons = QHBoxLayout()
        self.export_btn = QPushButton("Xuất yêu cầu…")
        self.import_btn = set_role(QPushButton("Nhập gói cấp quyền…"), "primary")
        self.cancel_btn = QPushButton("Hủy")
        buttons.addStretch()
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.export_btn)
        buttons.addWidget(self.import_btn)
        layout.addStretch()
        layout.addLayout(buttons)

        self.export_btn.clicked.connect(self._export_request)
        self.import_btn.clicked.connect(self._import_bundle)
        self.cancel_btn.clicked.connect(self.reject)

    @property
    def _config_path(self) -> Path:
        return self._git_config_service._config_path

    def _export_request(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất yêu cầu cấp quyền",
            "CenterManager_Workstation_Provisioning_Request.json",
            "Tệp JSON (*.json)",
        )
        if not path:
            return
        try:
            write_destination_request(self._config_path, Path(path))
            self.status_label.setText(
                "Đã xuất yêu cầu. Hãy gửi tệp này cho quản trị viên."
            )
            set_role(self.status_label, "done")
        except Exception:
            logger.exception("Failed to export workstation provisioning request")
            QMessageBox.critical(self, "Chưa xuất được", "Chưa tạo được tệp yêu cầu.")

    def _import_bundle(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Nhập gói cấp quyền",
            "",
            "Tệp JSON (*.json)",
        )
        if not path:
            return

        config = None
        payload = None
        workspace_key = None
        git_payload = None
        try:
            bundle = json.loads(Path(path).read_text(encoding="utf-8"))
            payload = decrypt_bundle(self._config_path, bundle)
            git_payload, workspace_key = parse_provisioning_payload(payload)

            if self._require_database_key and workspace_key is None:
                raise ProvisioningError(
                    "Gói này là loại cũ, không có khóa dữ liệu chung. "
                    "Hãy nhờ quản trị viên tạo gói mới."
                )

            # Re-wrap the authenticated shared key for this destination first.
            # The helper refuses to replace a different valid local workspace key,
            # but can repair a copied foreign-DPAPI bundle.
            if workspace_key is not None:
                provision_workspace_database_key(workspace_key)

            config = GitConfig.from_dict(git_payload)
            # save_config validates the remote before persisting and stores the
            # token only as destination-local DPAPI secret material.
            if not self._git_config_service.save_config(config):
                raise ProvisioningError(
                    "Đã mở được gói nhưng chưa kết nối được với Git."
                )

            self.status_label.setText("Đã cấp quyền cho máy này.")
            set_role(self.status_label, "done")
            self.config_saved.emit()
            self.accept()
        except (ProvisioningError, ValueError, KeyError, json.JSONDecodeError) as exc:
            logger.warning("Workstation provisioning bundle rejected: %s", exc)
            QMessageBox.warning(self, "Chưa cấp quyền được", str(exc))
        except Exception:
            logger.exception("Failed to import workstation provisioning bundle")
            QMessageBox.critical(self, "Chưa cấp quyền được", "Chưa cấp quyền được cho máy này.")
        finally:
            config = None
            payload = None
            workspace_key = None
            git_payload = None
