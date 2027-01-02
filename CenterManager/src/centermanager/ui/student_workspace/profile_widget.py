# -*- coding: utf-8 -*-
"""ProfileWidget - unified student profile display."""
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QPushButton, QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from centermanager.core.stored_files import StoredFile, StoredFileNotFoundError
from centermanager.models.student import Student
from centermanager.services.student_service import StudentService
from centermanager.ui.background import run_in_background
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.edit_access import server_mode
from centermanager.ui.students.helpers import calculate_age, format_date_for_display
from centermanager.ui.design_system.tokens import (
    COLORS,
    RADIUS,
    SPACING,
)
from centermanager.ui.words import GENDERS, choice_text


class ProfileWidget(QWidget):
    """The photo and the personal facts, in the narrow column of the profile."""

    def __init__(self, student_service: StudentService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._student_service = student_service
        # Which photo from the server is shown or on its way, and the picture once here.
        self._photo_of: Optional[tuple[int, str]] = None
        self._photo = QPixmap()
        self._setup_ui()
        self.clear()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["sm"])

        head = QHBoxLayout()
        head.setSpacing(SPACING["md"])
        self.image_label = QLabel()
        self.image_label.setObjectName("StudentProfileImage")
        self.image_label.setFixedSize(64, 64)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setScaledContents(True)
        set_role(self.image_label, "strong")
        head.addWidget(self.image_label)
        self.photo_btn = set_role(QPushButton("Đổi ảnh"), "link")
        head.addWidget(self.photo_btn)
        head.addStretch()
        layout.addLayout(head)

        layout.addWidget(set_role(QLabel("Thông tin"), "strong"))
        self.details_grid = QGridLayout()
        self.details_grid.setHorizontalSpacing(SPACING["md"])
        self.details_grid.setVerticalSpacing(SPACING["sm"])
        self.details_grid.setColumnStretch(1, 1)
        layout.addLayout(self.details_grid)
        self.setStyleSheet(
            f"""QLabel#StudentProfileImage {{
                background: {COLORS["surface_card"]};
                border: 1px solid {COLORS["border_default"]};
                border-radius: {RADIUS["md"]}px;
            }}"""
        )

    def set_student(self, student: Student) -> None:
        self.clear()
        if not student:
            return
        self._update_image(student)
        for row, (name, value) in enumerate((
            ("Tên thường gọi", student.preferred_name),
            ("Ngày sinh", format_date_for_display(student.date_of_birth)),
            ("Tuổi", str(calculate_age(student.date_of_birth)) if student.date_of_birth else ""),
            ("Giới tính", choice_text(GENDERS, student.gender)),
            ("Trình độ", student.current_level),
            ("Vào học", format_date_for_display(student.enrollment_date)),
            ("Ghi chú hồ sơ", student.notes),
        )):
            if name == "Ghi chú hồ sơ" and not value:
                continue
            title = set_role(QLabel(name), "quiet")
            self.details_grid.addWidget(title, row, 0, Qt.AlignmentFlag.AlignTop)
            label = QLabel(value or "—")
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignmentFlag.AlignRight)
            self.details_grid.addWidget(label, row, 1)

    def _update_image(self, student: Student) -> None:
        """Show the photo, or the initials if there is none and until it is here."""
        self.image_label.setPixmap(QPixmap())
        self.image_label.setText(self._initials(student.full_name))
        if not student.profile_image_path:
            self._photo_of = None
        elif not server_mode():
            try:
                self._show_photo(self._student_service.open_photo_of(student))
            except StoredFileNotFoundError:
                pass
        elif self._photo_of == (student.id, student.profile_image_path):
            self._show_pixmap()
        else:
            self._fetch_photo(student)

    def _fetch_photo(self, student: Student) -> None:
        """Every refresh of the page comes here, so a known photo is not asked for again."""
        photo_of = self._photo_of = (student.id, student.profile_image_path)
        self._photo = QPixmap()

        def done(file: StoredFile) -> None:
            if self._photo_of == photo_of:
                self._show_photo(file)

        def failed(error: Exception) -> None:
            # A missing file stays missing; after any other problem the next refresh tries.
            if self._photo_of == photo_of and not isinstance(error, StoredFileNotFoundError):
                self._photo_of = None

        run_in_background(
            self, lambda: self._student_service.open_photo_of(student), done, failed
        )

    def _show_photo(self, file: StoredFile) -> None:
        self._photo = QPixmap(str(file.path))
        self._show_pixmap()

    def _show_pixmap(self) -> None:
        if self._photo.isNull():
            return
        self.image_label.setPixmap(
            self._photo.scaled(
                64,
                64,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    @staticmethod
    def _initials(name: str) -> str:
        parts = [part for part in (name or "").strip().split() if part]
        if not parts:
            return "—"
        if len(parts) == 1:
            return parts[0][:2].upper()
        return f"{parts[0][0]}{parts[-1][0]}".upper()

    def clear(self) -> None:
        while self.details_grid.count():
            item = self.details_grid.takeAt(0)
            if item.widget():
                item.widget().hide()  # It is only deleted by the next round of events.
                item.widget().deleteLater()
        self.image_label.setText("—")
        self.image_label.setPixmap(QPixmap())
