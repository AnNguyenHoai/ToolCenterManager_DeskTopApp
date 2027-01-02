# -*- coding: utf-8 -*-
"""The filters of the student list that are seldom needed."""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from centermanager.dto.student_filter_dto import StudentFilter
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog, button_row
from centermanager.ui.design_system.tokens import SPACING


class StudentFilterDialog(AppDialog):
    """Age, enrollment and assessment; status, class and tuition are on the page itself."""

    def __init__(self, chosen: StudentFilter, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Lọc thêm")
        self.setMinimumWidth(420)
        self._setup_ui()
        self._show(chosen)

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"], SPACING["lg"], SPACING["lg"])
        form = QFormLayout()
        form.setVerticalSpacing(SPACING["md"])

        ages = QHBoxLayout()
        self.age_min_spin, self.age_max_spin = self._age_box(), self._age_box()
        ages.addWidget(set_role(QLabel("Từ"), "quiet"))
        ages.addWidget(self.age_min_spin)
        ages.addWidget(set_role(QLabel("đến"), "quiet"))
        ages.addWidget(self.age_max_spin)
        ages.addStretch()
        form.addRow("Tuổi", ages)

        self.enrollment_combo = QComboBox()
        for text, value in (
            ("Tất cả", None), ("Đang có lớp", "enrolled"), ("Chưa có lớp", "not_enrolled"),
        ):
            self.enrollment_combo.addItem(text, value)
        form.addRow("Ghi danh", self.enrollment_combo)

        self.assessment_combo = QComboBox()
        for text, value in (
            ("Tất cả", None), ("Đã có đánh giá", "has_assessment"),
            ("Chưa có đánh giá", "no_assessment"),
        ):
            self.assessment_combo.addItem(text, value)
        form.addRow("Đánh giá", self.assessment_combo)
        layout.addLayout(form)

        self.clear_btn = QPushButton("Bỏ lọc thêm")
        self.clear_btn.clicked.connect(lambda: self._show(StudentFilter()))
        self.cancel_btn = QPushButton("Hủy")
        self.cancel_btn.clicked.connect(self.reject)
        self.apply_btn = QPushButton("Lọc")
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self.accept)
        layout.addLayout(button_row(self.cancel_btn, main=self.apply_btn, left=(self.clear_btn,)))

    @staticmethod
    def _age_box() -> QSpinBox:
        box = QSpinBox()
        box.setRange(0, 100)
        box.setSpecialValueText("bất kỳ")
        return box

    def _show(self, chosen: StudentFilter) -> None:
        self.age_min_spin.setValue(chosen.age_min or 0)
        self.age_max_spin.setValue(chosen.age_max or 0)
        self.enrollment_combo.setCurrentIndex(
            self.enrollment_combo.findData(chosen.enrollment_status)
        )
        self.assessment_combo.setCurrentIndex(
            self.assessment_combo.findData(chosen.assessment_status)
        )

    def get_filter(self) -> StudentFilter:
        return StudentFilter(
            age_min=self.age_min_spin.value() or None,
            age_max=self.age_max_spin.value() or None,
            enrollment_status=self.enrollment_combo.currentData(),
            assessment_status=self.assessment_combo.currentData(),
        )


__all__ = ["StudentFilterDialog"]
