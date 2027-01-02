# -*- coding: utf-8 -*-
"""Dialog for uploading, previewing, and removing student profile image."""

import logging
from collections.abc import Generator
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFileDialog, QMessageBox, QWidget
)
from shiboken6 import isValid

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.client import WriteOutcomeUnknown
from centermanager.core.stored_files import StoredFile, StoredFileNotFoundError
from centermanager.models.student import Student
from centermanager.services.student_service import StudentService
from centermanager.ui.background import run_in_background
from centermanager.ui.background_action import in_background
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.file_transfer import (
    FileTransfer,
    can_repeat,
    tell_closed_upload,
    upload_error_text,
)
from centermanager.ui.photo_files import shrink_large_photo
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.unsaved_line import unsaved_text

logger = logging.getLogger(__name__)

PHOTO_UNCERTAIN_TEXT = (
    "Chưa chắc đã lưu ảnh: mất kết nối khi đang chờ máy chủ trả lời. Bấm Thử lại để xem "
    "ảnh trên máy chủ; ảnh chỉ được gửi lại nếu máy chủ vẫn giữ ảnh cũ."
)
PHOTO_ALREADY_CHANGED_TEXT = (
    "Ảnh trên máy chủ đã đổi: lần gửi trước đã được lưu, hoặc người khác vừa đổi ảnh. "
    "Ảnh đang hiện là ảnh mới nhất. Nếu chưa đúng, hãy chọn lại ảnh."
)


class _PhotoChangedMeanwhile(Exception):
    """Sending the photo again could undo what somebody else has set since."""

    def __init__(self, student: Student) -> None:
        super().__init__(PHOTO_ALREADY_CHANGED_TEXT)
        self.student = student


class ProfileImageDialog(AppDialog):
    photo_changed = Signal()

    def __init__(
        self,
        student_service: StudentService,
        student: Student,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._service = student_service
        self._student = student

        self.setWindowTitle("Profile Image")
        self.setMinimumSize(400, 500)
        self.setModal(True)

        self._setup_ui()
        self._load_image()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Preview
        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setFixedSize(200, 200)
        self.image_label.setStyleSheet("""
            QLabel {
                border: 1px solid #ddd;
                border-radius: 4px;
                background: #f5f5f5;
            }
        """)
        self.image_label.setScaledContents(True)
        layout.addWidget(self.image_label, alignment=Qt.AlignmentFlag.AlignCenter)

        self.transfer = FileTransfer(self, title="Profile Image")
        self.transfer.busy_changed.connect(self._lock_buttons)
        layout.addWidget(self.transfer)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(8)

        self.upload_btn = QPushButton("📷 Upload")
        self.upload_btn.clicked.connect(self._on_upload)
        btn_layout.addWidget(self.upload_btn)

        self.remove_btn = QPushButton("🗑️ Remove")
        self.remove_btn.clicked.connect(self._on_remove)
        btn_layout.addWidget(self.remove_btn)

        btn_layout.addStretch()

        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.accept)
        btn_layout.addWidget(self.close_btn)

        layout.addLayout(btn_layout)
        self._lock_buttons(False)

    def _lock_buttons(self, busy: bool) -> None:
        self.upload_btn.setEnabled(not busy)
        self.remove_btn.setEnabled(not busy)
        restrict(self.remove_btn, "StudentService.remove_profile_image")

    def _load_image(self) -> None:
        """Load current image or show placeholder."""
        student = self._student
        self._show_image(None)
        if not student.profile_image_path:
            return
        if not server_mode():
            try:
                self._show_image(self._service.open_photo_of(student))
            except StoredFileNotFoundError:
                pass
            return

        def done(file: StoredFile) -> None:
            if self._student is student:
                self._show_image(file)

        run_in_background(
            self, lambda: self._service.open_photo_of(student), done,
            # The placeholder stays; the page behind this dialog tells about the connection.
            lambda _error: None,
        )

    def _show_image(self, file: Optional[StoredFile]) -> None:
        pixmap = QPixmap(str(file.path)) if file is not None else QPixmap()
        if not pixmap.isNull():
            self.image_label.setPixmap(pixmap.scaled(
                200, 200, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            ))
            return
        # Fallback: placeholder
        self.image_label.setText("📷\nNo Image")
        self.image_label.setStyleSheet("""
            QLabel {
                border: 1px solid #ddd;
                border-radius: 4px;
                background: #f5f5f5;
                font-size: 24px;
                color: #999;
            }
        """)

    def _set_student(self, student: Student) -> None:
        self._student = student
        self._load_image()
        self.photo_changed.emit()

    def _on_upload(self) -> None:
        # The server keeps only what every program can show (D-019).
        types = "*.png *.jpg *.jpeg" if server_mode() else "*.png *.jpg *.jpeg *.gif *.bmp"
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Select Profile Image", "", f"Image Files ({types})"
        )
        if not file_path:
            return

        # Validate image
        pixmap = QPixmap(file_path)
        if pixmap.isNull():
            QMessageBox.warning(self, "Error", "Invalid image file.")
            return
        if pixmap.width() < 100 or pixmap.height() < 100:
            QMessageBox.warning(self, "Error", "Image too small. Minimum 100x100.")
            return
        name = Path(file_path).name
        self._send(Path(shrink_large_photo(file_path) if server_mode() else file_path), name)

    def _send(self, source: Path, name: str, *, uncertain: bool = False) -> None:
        """``uncertain``: an earlier try may have been saved, so look before sending again."""
        service, before = self._service, self._student

        def send() -> Student:
            if uncertain:
                now = service.get_student(before.id)
                if now.profile_image_path != before.profile_image_path:
                    raise _PhotoChangedMeanwhile(now)
            return service.set_profile_image(before.id, source, file_name=name)

        def done(student: Student) -> None:
            self._set_student(student)
            QMessageBox.information(self, "Success", "Profile image updated.")

        def failed(error: Exception) -> None:
            if not server_mode():
                QMessageBox.critical(self, "Error", f"Failed to upload image: {error}")
            elif isinstance(error, _PhotoChangedMeanwhile):
                self._set_student(error.student)
                self.transfer.show_note(str(error))
            else:
                open_outcome = uncertain or isinstance(error, WriteOutcomeUnknown)
                if not can_repeat(error):
                    self.transfer.show_problem(upload_error_text(error, "ảnh"))
                    return
                self.transfer.show_problem(
                    PHOTO_UNCERTAIN_TEXT if open_outcome else upload_error_text(error, "ảnh"),
                    lambda: self._send(source, name, uncertain=open_outcome),
                )

        def closed(error: Optional[Exception], _student: Optional[Student]) -> None:
            if not isinstance(error, _PhotoChangedMeanwhile):
                tell_closed_upload(error, f"ảnh của {before.student_code}", "Profile Image")
            if isValid(self):  # closed only, so the page behind it can still listen
                self.photo_changed.emit()

        self.transfer.run("Đang tải lên ảnh…", send, done, failed, orphaned=closed)

    @in_background("Đang gỡ…")
    def _on_remove(self) -> Generator:
        if not self._student.profile_image_path:
            QMessageBox.information(self, "Info", "No image to remove.")
            return

        reply = QMessageBox.question(
            self,
            "Confirm Remove",
            "Remove profile image?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.transfer.clear()
        try:
            yield lambda: self._service.set_profile_image(self._student.id, None)
        except Exception as exc:
            logger.exception("Failed to remove image")
            if shown_by_main_window(exc):
                self.transfer.show_problem(unsaved_text(exc, "Chưa gỡ được ảnh"))
            else:
                QMessageBox.critical(self, "Error", f"Failed to remove image: {exc}")
            return
        self._student.profile_image_path = None
        self._set_student(self._student)
        QMessageBox.information(self, "Success", "Profile image removed.")
