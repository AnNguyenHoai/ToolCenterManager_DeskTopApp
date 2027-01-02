# -*- coding: utf-8 -*-
"""
Assessment Section for Student Workspace.
Displays latest assessment and history list.
"""
import logging
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFrame
)

from centermanager.client.read_ahead import Read
from centermanager.models.assessment import Assessment
from centermanager.services.assessment_service import AssessmentService
from centermanager.ui.assessment.rating_widget import RatingWidget
from centermanager.ui.assessment.assessment_dialog import AssessmentDialog
from centermanager.ui.assessment.assessment_detail import AssessmentDetailDialog
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.edit_access import restrict
from centermanager.ui.page_loading import at_once, show_change
from centermanager.ui.words import ASSESSMENT_TYPES, choice_text

logger = logging.getLogger(__name__)


class AssessmentSection(QWidget):
    """Section displaying latest assessment and history."""
    assessment_changed = Signal()  # emitted when assessment is added/updated/deleted

    def __init__(self, assessment_service: AssessmentService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._service = assessment_service
        self._student_id: Optional[int] = None
        self._latest: Optional[Assessment] = None
        self._history: list[Assessment] = []
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.addWidget(set_role(QLabel("Đánh giá"), "sectionTitle"))
        header.addStretch()
        self.add_btn = QPushButton("Thêm đánh giá")
        self.add_btn.clicked.connect(self._on_add)
        header.addWidget(self.add_btn)
        layout.addLayout(header)

        # Content area (latest + history)
        self.content = QWidget()
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setSpacing(12)
        self.content_layout.setContentsMargins(0, 4, 0, 0)
        layout.addWidget(self.content)

        # Empty state initially
        self._show_empty()

    def _show_empty(self) -> None:
        self._clear_content()
        self.content_layout.addWidget(set_role(QLabel("Chưa có đánh giá nào."), "quiet"))

    def _clear_content(self) -> None:
        while self.content_layout.count():
            item = self.content_layout.takeAt(0)
            if item.widget():
                item.widget().hide()  # It is only deleted by the next round of events.
                item.widget().deleteLater()

    def set_student(self, student_id: int) -> None:
        """Load assessments for the given student."""
        self._student_id = student_id
        self._latest = None
        self._history = []
        self._load_data()

    def _load_data(self) -> None:
        if self._student_id is None:
            return
        try:
            self._latest = self._service.get_latest_assessment(self._student_id)
            self._history = self._service.get_assessments_for_student(self._student_id)
        except Exception as e:
            logger.exception("Error loading assessments")
            self._latest = None
            self._history = []

        self._update_ui()

    def _update_ui(self) -> None:
        self._clear_content()
        if not self._latest and not self._history:
            self._show_empty()
            return

        # Show latest assessment (if exists)
        if self._latest:
            latest_card = self._create_latest_card(self._latest)
            self.content_layout.addWidget(latest_card)

        # Show history (if more than 1 assessment)
        if len(self._history) > 1:
            history_label = set_role(QLabel("Các lần trước"), "strong")
            self.content_layout.addWidget(history_label)
            for assessment in self._history:
                if assessment.id == self._latest.id:
                    continue  # skip latest, already shown
                history_item = self._create_history_item(assessment)
                self.content_layout.addWidget(history_item)

        self.content_layout.addStretch()

    def _create_latest_card(self, assessment: Assessment) -> QWidget:
        card = set_role(QFrame(), "card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING["lg"], SPACING["md"], SPACING["lg"], SPACING["md"])
        layout.setSpacing(SPACING["sm"])
        layout.addLayout(self._head_line(assessment, newest=True))

        if assessment.overall_score is not None:
            rating = RatingWidget()
            rating.set_value(assessment.overall_score)
            rating.show_only()
            layout.addWidget(rating)

        for title, text in (
            ("Điểm mạnh", assessment.strengths), ("Cần cải thiện", assessment.improvements),
            ("Mục tiêu tiếp theo", assessment.next_goal),
        ):
            if text:
                layout.addWidget(set_role(QLabel(title), "quiet"))
                label = QLabel(text if len(text) <= 100 else text[:100] + "…")
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                layout.addWidget(label)
        return card

    def _create_history_item(self, assessment: Assessment) -> QWidget:
        item = QWidget()
        item.setLayout(self._head_line(assessment))
        return item

    def _head_line(self, assessment: Assessment, newest: bool = False) -> QHBoxLayout:
        """Kind, day and score of one assessment, and the button that opens it."""
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(SPACING["md"])
        kind = choice_text(ASSESSMENT_TYPES, assessment.assessment_type) or "Đánh giá"
        line.addWidget(set_role(QLabel(kind), "strong"))
        if assessment.assessment_date:
            line.addWidget(set_role(QLabel(f"{assessment.assessment_date:%d/%m/%Y}"), "quiet"))
        if newest:
            line.addWidget(set_role(QLabel("Mới nhất"), "quiet"))
        elif assessment.overall_score is not None:
            line.addWidget(QLabel(f"{assessment.overall_score}/5 sao"))
        line.addStretch()
        view_btn = set_role(QPushButton("Xem"), "link")
        view_btn.clicked.connect(lambda: self._on_view(assessment.id))
        line.addWidget(view_btn)
        return line

    def _on_add(self) -> None:
        if self._student_id is None:
            return
        dialog = AssessmentDialog(self._service, self._student_id, parent=self)
        if dialog.exec() == AssessmentDialog.DialogCode.Accepted:
            show_change(self, self._load_data)
            self.assessment_changed.emit()

    @in_background()
    def _on_view(self, assessment_id: int) -> None:
        dialog = yield opening(
            lambda: AssessmentDetailDialog(self._service, assessment_id, parent=self),
            lambda: at_once(Read(self._service, "get_assessment", assessment_id)),
            title="Đánh giá", size=(450, 420),
        )
        if dialog.exec() == AssessmentDetailDialog.DialogCode.Accepted:
            show_change(self, self._load_data)
            self.assessment_changed.emit()

    def refresh(self) -> None:
        if self._student_id is not None:
            self._load_data()
        else:
            self._show_empty()

    def set_write_enabled(self, enabled: bool) -> None:
        """Enable/disable write actions (Add button)."""
        self.add_btn.setEnabled(enabled)
        restrict(self.add_btn, "AssessmentService.create_assessment")
        # Các nút Edit/Delete nằm trong dialog, không cần xử lý ở đây.