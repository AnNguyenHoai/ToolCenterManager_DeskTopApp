# -*- coding: utf-8 -*-
from typing import Optional, List
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFrame, QFileDialog, QMessageBox, QDialog,
    QFormLayout, QLineEdit, QDialogButtonBox
)

from centermanager.ui.design_system.desktop import ElidedLabel, set_role
from centermanager.ui.find_widgets import widgets_in
from centermanager.ui.design_system.foundation import AppDialog
from centermanager.core.capabilities import Capability
from centermanager.models.document import Document
from centermanager.services.student_document_service import StudentDocumentService
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.file_transfer import SAVE_AS_LABEL, FileTransfer
from centermanager.ui.page_loading import show_change
from centermanager.ui.remote_errors import shown_by_main_window


class DocumentCard(QFrame):
    def __init__(self, doc: Document, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._doc = doc
        set_role(self, "card")
        self.setToolTip("Bấm đúp để mở file")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["md"], SPACING["sm"], SPACING["md"], SPACING["sm"])
        layout.setSpacing(SPACING["xs"])

        header = QHBoxLayout()
        name_label = set_role(ElidedLabel(doc.file_name, parent=self), "strong")
        header.addWidget(name_label, 1)
        about = " · ".join(filter(None, (doc.document_type, f"{doc.created_at:%d/%m/%Y}")))
        header.addWidget(set_role(QLabel(about), "quiet"))

        self.open_btn = set_role(QPushButton("Mở"), "link")
        self.open_btn.clicked.connect(lambda: self._ask_widget("_open_document"))
        header.addWidget(self.open_btn)

        self.save_as_btn = set_role(QPushButton(SAVE_AS_LABEL), "link")
        self.save_as_btn.setVisible(server_mode())
        self.save_as_btn.clicked.connect(lambda: self._ask_widget("_save_document_as"))
        header.addWidget(self.save_as_btn)

        self.delete_btn = set_role(QPushButton("Xóa"), "link")
        self.delete_btn.clicked.connect(self._delete)
        header.addWidget(self.delete_btn)

        layout.addLayout(header)

        if doc.description:
            desc = QLabel(doc.description)
            desc.setWordWrap(True)
            set_role(desc, "quiet")
            layout.addWidget(desc)

    def _delete(self) -> None:
        self._ask_widget("_delete_document", self._doc.id)

    def _ask_widget(self, action: str, *args) -> None:
        parent = self.parent()
        while parent and not isinstance(parent, DocumentsWidget):
            parent = parent.parent()
        if parent:
            getattr(parent, action)(*(args or (self._doc,)))

    def mouseDoubleClickEvent(self, event) -> None:
        self._ask_widget("_open_document")


class DocumentsWidget(QWidget):
    document_changed = Signal()

    def __init__(self, doc_service: StudentDocumentService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._service = doc_service
        self._student_id: Optional[int] = None
        self._student_code: Optional[str] = None
        self._documents: List[Document] = []
        self._write_enabled = False
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING['sm'])

        header = QHBoxLayout()
        header.addWidget(set_role(QLabel("Tài liệu của học sinh"), "sectionTitle"))
        header.addStretch()
        self.upload_btn = QPushButton("Thêm tài liệu")
        self.upload_btn.clicked.connect(self._on_upload)
        header.addWidget(self.upload_btn)
        layout.addLayout(header)
        self.transfer = FileTransfer(self, title="Tài liệu")
        self.transfer.busy_changed.connect(lambda _busy: self.set_write_enabled(self._write_enabled))
        layout.addWidget(self.transfer)

        self.container = QWidget()
        self.container_layout = QVBoxLayout(self.container)
        self.container_layout.setContentsMargins(0, 0, 0, 0)
        self.container_layout.setSpacing(SPACING['sm'])
        layout.addWidget(self.container)

    def set_student(self, student_id: int, student_code: Optional[str] = None) -> None:
        if student_id != self._student_id:
            self.transfer.clear()
        self._student_id = student_id
        if student_code is not None:
            self._student_code = student_code
        self._load_documents()

    def _load_documents(self) -> None:
        if self._student_id is None:
            return
        try:
            self._documents = self._service.get_documents_for_student(self._student_id)
        except Exception as e:
            self._documents = []
            if not shown_by_main_window(e):
                QMessageBox.warning(self, "Tài liệu", f"Chưa tải được tài liệu: {e}")
        self._update_ui()

    def _update_ui(self) -> None:
        self._clear_container()
        if not self._documents:
            empty = set_role(QLabel("Chưa có tài liệu nào."), "quiet")
            self.container_layout.addWidget(empty)
            self.container_layout.addStretch()
            return

        for doc in self._documents:
            card = DocumentCard(doc)
            self._restrict_card(card)
            self.container_layout.addWidget(card)
        self.container_layout.addStretch()

    def _clear_container(self) -> None:
        while self.container_layout.count():
            item = self.container_layout.takeAt(0)
            if item.widget():
                item.widget().hide()  # It is only deleted by the next round of events.
                item.widget().deleteLater()

    def _restrict_card(self, card: DocumentCard) -> None:
        restrict(card.delete_btn, "StudentDocumentService.delete_document")
        if self.transfer.busy:
            card.delete_btn.setEnabled(False)
        card.save_as_btn.setEnabled(not self.transfer.busy)

    def _on_upload(self) -> None:
        if self._student_id is None or self.transfer.busy:
            return
        file_path, _ = QFileDialog.getOpenFileName(self, "Chọn file")
        if not file_path:
            return
        dialog = UploadDocumentDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        doc_type, description = dialog.get_data()
        if not self._student_code:
            QMessageBox.critical(self, "Chưa thêm được", "Hồ sơ học sinh chưa tải xong.")
            return
        student_id, student_code, source = self._student_id, self._student_code, Path(file_path)

        def uploaded(_document: Document) -> None:
            if self._student_id == student_id:
                show_change(self, self._load_documents)
                self.document_changed.emit()

        self.transfer.upload(
            f"“{source.name}” của {student_code}",
            lambda: self._service.upload_document(
                student_id=student_id,
                student_code=student_code,
                source_path=source,
                file_name=source.name,
                document_type=doc_type,
                description=description,
            ),
            uploaded,
        )

    def _open_document(self, document: Document) -> None:
        self.transfer.open(document.file_name, lambda: self._service.open_document(document.id))

    def _save_document_as(self, document: Document) -> None:
        self.transfer.save_as(document.file_name, lambda: self._service.open_document(document.id))

    @in_background("Đang xóa…", done="Đã xóa")
    def _delete_document(self, document_id: int) -> None:
        reply = QMessageBox.question(
            self,
            "Xóa tài liệu",
            "Xóa tài liệu này?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                yield lambda: self._service.delete_document(document_id)
                show_change(self, self._load_documents)
                self.document_changed.emit()
            except Exception as e:
                if not shown_by_main_window(e):
                    QMessageBox.critical(self, "Lỗi", str(e))

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = enabled
        self.upload_btn.setEnabled(enabled)
        restrict(self.upload_btn, capability=Capability.STUDENT_UPDATE)
        if self.transfer.busy:
            self.upload_btn.setEnabled(False)
        for card in widgets_in(self.container, DocumentCard):
            card.delete_btn.setEnabled(enabled)
            self._restrict_card(card)


class UploadDocumentDialog(AppDialog):
    def __init__(
        self, example: str = "Ví dụ: Đơn đăng ký học", parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Thêm tài liệu")
        self.setMinimumWidth(350)
        self.setModal(True)

        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.type_edit = QLineEdit()
        self.type_edit.setPlaceholderText(example)
        form.addRow("Loại tài liệu", self.type_edit)

        self.desc_edit = QLineEdit()
        self.desc_edit.setPlaceholderText("Không bắt buộc")
        form.addRow("Mô tả", self.desc_edit)

        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_data(self):
        return self.type_edit.text().strip() or None, self.desc_edit.text().strip() or None