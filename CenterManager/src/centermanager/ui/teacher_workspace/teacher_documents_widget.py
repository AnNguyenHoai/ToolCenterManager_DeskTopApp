# -*- coding: utf-8 -*-
"""
TeacherDocumentsWidget - display and manage teacher documents.
"""
from pathlib import Path
from typing import Optional, List

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFrame, QFileDialog, QMessageBox, QDialog
)

from centermanager.core.capabilities import Capability
from centermanager.models.teacher_document import TeacherDocument
from centermanager.services.teacher_document_service import TeacherDocumentService
from centermanager.ui.background_action import in_background
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.file_transfer import SAVE_AS_LABEL, FileTransfer
from centermanager.ui.remote_errors import NOT_LOADED_TITLE, shown_by_main_window
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.design_system.desktop import ElidedLabel, set_role
from centermanager.ui.page_loading import show_change
from centermanager.ui.student_workspace.documents_widget import UploadDocumentDialog


class TeacherDocumentCard(QFrame):
    def __init__(self, doc: TeacherDocument, parent: Optional[QWidget] = None) -> None:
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
        while parent and not isinstance(parent, TeacherDocumentsWidget):
            parent = parent.parent()
        if parent:
            getattr(parent, action)(*(args or (self._doc,)))

    def mouseDoubleClickEvent(self, event) -> None:
        self._ask_widget("_open_document")


class TeacherDocumentsWidget(QWidget):
    document_changed = Signal()

    def __init__(self, doc_service: TeacherDocumentService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._service = doc_service
        self._teacher_id: Optional[int] = None
        # How messages about a file call the teacher.
        self.owner_name = ""
        self._documents: List[TeacherDocument] = []
        self._write_enabled = False
        self._loaded = False

        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING['sm'])

        header = QHBoxLayout()
        header.addWidget(set_role(QLabel("Tài liệu"), "sectionTitle"))
        header.addStretch()

        self.upload_btn = QPushButton("Thêm tài liệu")
        self.upload_btn.clicked.connect(self._on_upload)
        header.addWidget(self.upload_btn)
        layout.addLayout(header)
        self.transfer = FileTransfer(self, title="Tài liệu")
        self.transfer.busy_changed.connect(lambda _busy: self.set_write_enabled(self._write_enabled))
        layout.addWidget(self.transfer)
        self._restrict_upload()

        self.container = QWidget()
        self.container_layout = QVBoxLayout(self.container)
        self.container_layout.setContentsMargins(0, 0, 0, 0)
        self.container_layout.setSpacing(SPACING['sm'])
        layout.addWidget(self.container)

    def set_teacher(self, teacher_id: int) -> None:
        if teacher_id != self._teacher_id:
            self.transfer.clear()
        self._teacher_id = teacher_id
        self._load_documents()

    def _load_documents(self) -> None:
        if self._teacher_id is None:
            return
        try:
            self._documents = self._service.get_documents_for_teacher(self._teacher_id)
            self._loaded = True
        except Exception:
            self._documents = []
            self._loaded = False
        self._update_ui()

    def _update_ui(self) -> None:
        self._clear_container()
        if not self._documents:
            empty = QLabel(
                NOT_LOADED_TITLE if server_mode() and not self._loaded else "Chưa có tài liệu nào."
            )
            set_role(empty, "quiet")
            self.container_layout.addWidget(empty)
            self.container_layout.addStretch()
            return

        for doc in self._documents:
            card = TeacherDocumentCard(doc)
            card.delete_btn.setEnabled(self._write_enabled)
            restrict(card.delete_btn, "TeacherDocumentService.delete_document")
            if self.transfer.busy:
                card.delete_btn.setEnabled(False)
            card.save_as_btn.setEnabled(not self.transfer.busy)
            self.container_layout.addWidget(card)
        self.container_layout.addStretch()

    def _clear_container(self) -> None:
        while self.container_layout.count():
            item = self.container_layout.takeAt(0)
            if item.widget():
                item.widget().hide()  # It is only deleted by the next round of events.
                item.widget().deleteLater()

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self.upload_btn.setEnabled(self._write_enabled)
        self._restrict_upload()
        self._update_ui()

    def _restrict_upload(self) -> None:
        restrict(self.upload_btn, capability=Capability.TEACHER_UPDATE)
        if self.transfer.busy:
            self.upload_btn.setEnabled(False)

    def _on_upload(self) -> None:
        if not self._write_enabled or self._teacher_id is None:
            return

        file_path, _ = QFileDialog.getOpenFileName(
            self, "Chọn file"
        )
        if not file_path:
            return

        dialog = UploadDocumentDialog("Ví dụ: CV, hợp đồng", parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        doc_type, description = dialog.get_data()

        try:
            teacher_code = self._service.get_teacher_code(self._teacher_id)
        except Exception as e:
            if not shown_by_main_window(e):
                QMessageBox.critical(self, "Chưa thêm được", str(e))
            return
        teacher_id, source = self._teacher_id, Path(file_path)

        def uploaded(_document: TeacherDocument) -> None:
            if self._teacher_id == teacher_id:
                show_change(self, self._load_documents)
                self.document_changed.emit()

        self.transfer.upload(
            f"“{source.name}” của {self.owner_name}",
            lambda: self._service.upload_document(
                teacher_id=teacher_id,
                teacher_code=teacher_code,
                source_path=source,
                file_name=source.name,
                document_type=doc_type,
                description=description,
            ),
            uploaded,
        )

    def _open_document(self, document: TeacherDocument) -> None:
        self.transfer.open(document.file_name, lambda: self._service.open_document(document.id))

    def _save_document_as(self, document: TeacherDocument) -> None:
        self.transfer.save_as(document.file_name, lambda: self._service.open_document(document.id))

    @in_background("Đang xóa…", done="Đã xóa")
    def _delete_document(self, document_id: int) -> None:
        if not self._write_enabled:
            return
        reply = QMessageBox.question(
            self, "Xóa tài liệu",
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
