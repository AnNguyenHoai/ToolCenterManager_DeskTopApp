# -*- coding: utf-8 -*-
"""
Assessment detail dialog (read-only with Edit/Delete buttons).
"""
import logging
from typing import Optional

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QFormLayout, QLabel, QPushButton,
    QMessageBox
)

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog, button_row
from centermanager.client.read_ahead import Read
from centermanager.services.assessment_service import AssessmentService
from centermanager.ui.assessment.rating_widget import RatingWidget
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.edit_access import restrict
from centermanager.ui.page_loading import at_once
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine
from centermanager.ui.words import ASSESSMENT_TYPES, choice_text

logger = logging.getLogger(__name__)


class AssessmentDetailDialog(AppDialog):
    def __init__(
        self,
        assessment_service: AssessmentService,
        assessment_id: int,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._service = assessment_service
        self._assessment_id = assessment_id
        self.setWindowTitle("Đánh giá")
        self.setMinimumWidth(450)
        self.setModal(True)

        self._setup_ui()
        self._load_data()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Fields (read-only)
        self.form = QFormLayout()
        self.form.setSpacing(8)

        self.date_label = QLabel()
        self.type_label = QLabel()
        self.rating_widget = RatingWidget()
        self.rating_widget.show_only()
        self.strengths_label = QLabel()
        self.strengths_label.setWordWrap(True)
        self.improvements_label = QLabel()
        self.improvements_label.setWordWrap(True)
        self.next_goal_label = QLabel()
        self.next_goal_label.setWordWrap(True)
        self.comment_label = QLabel()
        self.comment_label.setWordWrap(True)

        self.form.addRow("Ngày", self.date_label)
        self.form.addRow("Loại", self.type_label)
        self.form.addRow("Điểm", self.rating_widget)
        self.form.addRow("Điểm mạnh", self.strengths_label)
        self.form.addRow("Cần cải thiện", self.improvements_label)
        self.form.addRow("Mục tiêu tiếp theo", self.next_goal_label)
        self.form.addRow("Nhận xét của giáo viên", self.comment_label)

        layout.addLayout(self.form)

        self.unsaved_line = UnsavedLine(self)
        layout.addWidget(self.unsaved_line)

        # Buttons
        self.edit_btn = QPushButton("Sửa")
        self.delete_btn = set_role(QPushButton("Xóa"), "danger")
        self.close_btn = QPushButton("Đóng")
        layout.addLayout(button_row(self.close_btn, main=self.edit_btn, left=(self.delete_btn,)))

        self.edit_btn.clicked.connect(self._on_edit)
        self.delete_btn.clicked.connect(self._on_delete)
        self.close_btn.clicked.connect(self.accept)
        restrict(self.edit_btn, "AssessmentService.update_assessment")
        restrict(self.delete_btn, "AssessmentService.delete_assessment")

    def _load_data(self) -> None:
        try:
            assessment = self._service.get_assessment(self._assessment_id)
            self.date_label.setText(assessment.assessment_date.strftime("%d/%m/%Y") if assessment.assessment_date else "—")
            self.type_label.setText(choice_text(ASSESSMENT_TYPES, assessment.assessment_type) or "—")
            self.rating_widget.set_value(assessment.overall_score or 0)
            self.strengths_label.setText(assessment.strengths or "—")
            self.improvements_label.setText(assessment.improvements or "—")
            self.next_goal_label.setText(assessment.next_goal or "—")
            self.comment_label.setText(assessment.teacher_comment or "—")
        except Exception as e:
            logger.exception("Error loading assessment")
            if shown_by_main_window(e):
                close_unloaded(self)
                return
            QMessageBox.critical(self, "Lỗi", "Chưa tải được đánh giá.")
            self.reject()

    @in_background()
    def _on_edit(self) -> None:
        from centermanager.ui.assessment.assessment_dialog import AssessmentDialog
        dialog = yield opening(
            lambda: AssessmentDialog(
                self._service,
                student_id=0,  # not needed for edit
                assessment_id=self._assessment_id,
                parent=self
            ),
            lambda: at_once(Read(self._service, "get_assessment", self._assessment_id)),
            title="Sửa đánh giá", size=(500, 520),
        )
        if dialog.exec() == AssessmentDialog.DialogCode.Accepted:
            # The page behind reads it again.
            self.accept()  # close detail, workspace will refresh

    @in_background("Đang xóa…")
    def _on_delete(self) -> None:
        reply = QMessageBox.question(
            self,
            "Xóa đánh giá",
            "Xóa đánh giá này?\nXóa rồi thì không lấy lại được.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.unsaved_line.clear()
            try:
                yield lambda: self._service.delete_assessment(self._assessment_id)
                QMessageBox.information(self, "Đánh giá", "Đã xóa đánh giá.")
                self.accept()  # close detail, workspace will refresh
            except Exception as e:
                logger.exception("Error deleting assessment")
                self.unsaved_line.explain(e, "Chưa xóa")
                if not shown_by_main_window(e):
                    QMessageBox.critical(self, "Lỗi", "Chưa xóa được đánh giá.")