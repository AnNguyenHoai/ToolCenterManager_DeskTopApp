# -*- coding: utf-8 -*-
"""Admin System Operations panel for previewing and resetting workspace data."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from centermanager.services.admin_data_reset import AdminDataResetError
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.background_action import in_background


class DataManagementPanel(QFrame):
    data_reset_completed = Signal(str)

    _SCOPES = (
        ("Dữ liệu học sinh", "student"),
        ("Dữ liệu lớp học", "class"),
        ("Dữ liệu giáo viên", "teacher"),
        ("Dữ liệu nhân viên", "employee"),
        ("Dữ liệu tài chính", "finance"),
        ("Dữ liệu vận hành", "operational"),
        ("Toàn bộ dữ liệu nghiệp vụ", "all_business"),
    )

    def __init__(self, reset_service, notification_service=None, parent=None):
        super().__init__(parent)
        self._service = reset_service
        self._notification_service = notification_service
        self._last_preview = None
        self._write_enabled = False
        self._setup_ui()

    def _setup_ui(self) -> None:
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        title = QLabel("Xóa dữ liệu theo phần")
        set_role(title, "sectionTitle")
        layout.addWidget(title)
        description = QLabel(
            "Xem trước rồi xóa dữ liệu thử hoặc dữ liệu nghiệp vụ theo từng phần. App tự sao lưu "
            "trước khi xóa. Tài khoản, cài đặt và cấu trúc dữ liệu được giữ nguyên."
        )
        description.setWordWrap(True)
        layout.addWidget(description)

        form = QFormLayout()
        self.scope_combo = QComboBox()
        for label, value in self._SCOPES:
            self.scope_combo.addItem(label, value)
        self.scope_combo.currentIndexChanged.connect(self._invalidate_preview)
        form.addRow("Phần cần xóa", self.scope_combo)

        self.include_finance = QCheckBox("Xóa cả dữ liệu tài chính liên quan")
        self.include_finance.stateChanged.connect(self._invalidate_preview)
        form.addRow("Tài chính", self.include_finance)

        self.reason = QLineEdit()
        self.reason.setPlaceholderText("Bắt buộc, ví dụ: xóa dữ liệu thử")
        form.addRow("Lý do", self.reason)

        self.confirmation = QLineEdit()
        self.confirmation.setPlaceholderText("Bấm “Xem trước” để biết câu cần gõ")
        form.addRow("Gõ để xác nhận", self.confirmation)
        layout.addLayout(form)

        actions = QHBoxLayout()
        self.preview_button = QPushButton("Xem trước")
        self.preview_button.clicked.connect(self.preview)
        actions.addWidget(self.preview_button)
        self.reset_button = set_role(QPushButton("Xóa dữ liệu"), "danger")
        self.reset_button.clicked.connect(self.reset)
        self.reset_button.setEnabled(False)
        actions.addWidget(self.reset_button)
        actions.addStretch()
        layout.addLayout(actions)

        self.preview_text = QTextEdit()
        self.preview_text.setReadOnly(True)
        self.preview_text.setMaximumHeight(220)
        self.preview_text.setPlaceholderText("Xem trước sẽ cho biết số dòng bị xóa và điều gì đang chặn.")
        layout.addWidget(self.preview_text)

    def _scope(self) -> str:
        return str(self.scope_combo.currentData())

    def _invalidate_preview(self, *_args) -> None:
        self._last_preview = None
        self.preview_text.clear()
        self._refresh_reset_enabled()

    def _notify(self, message: str, severity: str = "info") -> None:
        if self._notification_service is not None:
            self._notification_service.notify(message, severity)

    def _refresh_reset_enabled(self) -> None:
        self.reset_button.setEnabled(
            bool(self._write_enabled and self._last_preview and self._last_preview.can_reset)
        )

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self._refresh_reset_enabled()

    @in_background("Đang kiểm tra…")
    def preview(self) -> None:
        try:
            preview = yield lambda: self._service.preview(
                self._scope(), include_finance=self.include_finance.isChecked()
            )
        except AdminDataResetError as exc:
            self._last_preview = None
            self.preview_text.setPlainText(str(exc))
            self._notify(str(exc), "warning")
            self._refresh_reset_enabled()
            return

        self._last_preview = preview
        lines = [
            f"Phần: {preview.scope}",
            f"Số dòng sẽ xóa: {preview.total_rows}",
            "",
            "Các bảng bị xóa:",
        ]
        populated = [(name, count) for name, count in preview.counts.items() if count]
        if populated:
            lines.extend(f"  - {name}: {count}" for name, count in populated)
        else:
            lines.append("  - Phần này chưa có dữ liệu.")

        if preview.finance_counts:
            lines.extend(("", "Dữ liệu tài chính đang có:"))
            lines.extend(
                f"  - {name}: {count}" for name, count in preview.finance_counts.items()
            )

        if preview.blockers:
            lines.extend(("", "KHÔNG XÓA ĐƯỢC: các bảng giữ lại còn dùng phần này:"))
            lines.extend(
                f"  - {name}: {count}" for name, count in preview.blockers.items()
            )
            lines.append(
                "Hãy chọn xóa cả tài chính liên quan, hoặc xóa phần đang dùng nó trước."
            )
        else:
            lines.extend(("", "Không có gì chặn."))
            lines.append(f'Gõ đúng câu này: {preview.confirmation_phrase}')

        self.preview_text.setPlainText("\n".join(lines))
        self.confirmation.setPlaceholderText(preview.confirmation_phrase)
        self._refresh_reset_enabled()

    @in_background("Đang xóa…")
    def reset(self) -> None:
        if self._last_preview is None:
            self.preview()
            return
        if not self._write_enabled:
            self._notify("Bấm “Bắt đầu sửa” trước khi xóa dữ liệu.", "warning")
            return

        answer = QMessageBox.warning(
            self,
            "Xóa dữ liệu",
            "App sẽ sao lưu trước, rồi xóa hẳn phần dữ liệu đã chọn khỏi cơ sở dữ liệu đang "
            "dùng.\n\nTiếp tục?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        try:
            result = yield lambda: self._service.reset(
                self._scope(),
                include_finance=self.include_finance.isChecked(),
                reason=self.reason.text(),
                confirmation=self.confirmation.text(),
            )
        except AdminDataResetError as exc:
            self._notify(str(exc), "error")
            QMessageBox.critical(self, "Chưa xóa được dữ liệu", str(exc))
            return

        QMessageBox.information(
            self,
            "Đã xóa dữ liệu",
            f"Đã xóa {result.deleted_rows} dòng.\nBản sao lưu trước khi xóa: {result.backup_path}",
        )
        self._notify(f"{result.scope}: đã xóa dữ liệu.", "success")
        self.data_reset_completed.emit(result.scope)
        self.confirmation.clear()
        self.preview()
