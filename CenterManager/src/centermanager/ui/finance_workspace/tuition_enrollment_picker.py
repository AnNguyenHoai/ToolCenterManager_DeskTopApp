# -*- coding: utf-8 -*-
"""Search-first picker for exact tuition Enrollment identity."""
from __future__ import annotations

from collections.abc import Generator
from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from centermanager.services.income_service import IncomeService, TuitionEnrollmentChoice
from centermanager.ui.background_action import in_background
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.words import money_text, state_text


class TuitionEnrollmentPicker(QWidget):
    """Search and select one exact Enrollment for a tuition payment."""

    selection_changed = Signal()

    def __init__(self, income_service: IncomeService, parent=None, *, search_for: str = "") -> None:
        super().__init__(parent)
        self._income_service = income_service
        self._selected: Optional[TuitionEnrollmentChoice] = None
        # The last search failed for a reason that the main window reports.
        self.not_loaded = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        search_row = QHBoxLayout()
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText(
            "Tìm theo tên, mã HS, SĐT phụ huynh, tên lớp hoặc khóa học..."
        )
        search_row.addWidget(self.search_edit, 1)

        self.mode_combo = QComboBox(self)
        self.mode_combo.addItem("Đang học", "ACTIVE")
        self.mode_combo.addItem("Công nợ cũ", "OLD_DEBT")
        self.mode_combo.addItem("Tất cả", "ALL")
        self.mode_combo.setToolTip(
            "Đang học: các ghi danh đang học. Công nợ cũ: ghi danh đã nghỉ hoặc đã "
            "hoàn thành mà còn nợ, kể cả học sinh và lớp đã lưu trữ."
        )
        search_row.addWidget(self.mode_combo)
        root.addLayout(search_row)

        self.results = QListWidget(self)
        self.results.setMinimumHeight(120)
        self.results.setSpacing(3)  # Each choice has two lines.
        root.addWidget(self.results)

        self.selection_label = QLabel("Chưa chọn ghi danh.", self)
        self.selection_label.setWordWrap(True)
        root.addWidget(self.selection_label)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self._search)

        if search_for:  # An old debt of this student is offered as well.
            self.search_edit.setText(search_for)
            self.mode_combo.setCurrentIndex(self.mode_combo.findData("ALL"))

        self.search_edit.textChanged.connect(lambda _text: self._debounce.start())
        self.mode_combo.currentIndexChanged.connect(lambda _index: self._search())
        self.results.itemSelectionChanged.connect(self._on_selection_changed)


    @staticmethod
    def _money(value) -> str:
        return money_text(value)

    @classmethod
    def _choice_label(cls, choice: TuitionEnrollmentChoice) -> str:
        if not choice.tuition_configured:
            balance = "Chưa cấu hình học phí"
        elif choice.balance_state == "OWED":
            balance = f"Còn phải đóng {cls._money(choice.debt_amount)}"
        elif choice.balance_state == "PREPAID":
            balance = f"Trả trước {cls._money(choice.prepaid_amount)}"
        else:
            balance = "Đã cân bằng học phí"

        course = f" · {choice.course_name}" if choice.course_name else ""
        flags = []
        if choice.student_status == "ARCHIVED":
            flags.append("học sinh đã lưu trữ")
        if choice.class_archived:
            flags.append("lớp đã lưu trữ")
        flag_text = f" · {' / '.join(flags)}" if flags else ""
        return (
            f"{choice.student_name} · {choice.student_code}{flag_text} · {balance}\n"
            f"{choice.class_name}{course} · {state_text(choice.enrollment_status)} · "
            f"Ghi danh #{choice.enrollment_id}"
        )

    @in_background(locks=False)
    def _search(self) -> Generator:
        """The list stays as it is until the answer to the last search is there."""
        yield self.refresh

    def refresh(self) -> None:
        previous_id = self.selected_enrollment_id()
        try:
            choices = self._income_service.search_tuition_enrollment_choices(
                self.search_edit.text(),
                mode=str(self.mode_combo.currentData() or "ACTIVE"),
                limit=20,
            )
        except Exception as exc:
            self.not_loaded = shown_by_main_window(exc)
            self._clear_results()
            item = QListWidgetItem(
                "Chưa tải được danh sách. Kiểm tra mạng rồi tìm lại."
                if self.not_loaded
                else f"Không tải được danh sách: {exc}"
            )
            item.setData(Qt.ItemDataRole.UserRole, None)
            self.results.addItem(item)
            self.results.blockSignals(False)
            self.selection_label.setText("Không tải được danh sách.")
            self.selection_changed.emit()
            return

        self.not_loaded = False
        self._clear_results()
        selected_row = None
        for row, choice in enumerate(choices):
            item = QListWidgetItem(self._choice_label(choice))
            item.setData(Qt.ItemDataRole.UserRole, choice)
            self.results.addItem(item)
            if previous_id is not None and choice.enrollment_id == previous_id:
                selected_row = row

        if not choices:
            item = QListWidgetItem("Không tìm thấy ghi danh phù hợp.")
            item.setData(Qt.ItemDataRole.UserRole, None)
            self.results.addItem(item)

        self.results.blockSignals(False)
        if selected_row is not None:
            self.results.setCurrentRow(selected_row)
        else:
            self.selection_label.setText("Chưa chọn ghi danh.")
            self.selection_changed.emit()

    def _clear_results(self) -> None:
        self.results.blockSignals(True)
        self.results.clear()
        self._selected = None

    def _on_selection_changed(self) -> None:
        item = self.results.currentItem()
        choice = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        self._selected = choice if isinstance(choice, TuitionEnrollmentChoice) else None
        if self._selected is None:
            self.selection_label.setText("Chưa chọn ghi danh.")
        else:
            self.selection_label.setText(
                f"Đã chọn: {self._selected.student_name} · "
                f"{self._selected.class_name} · Ghi danh #{self._selected.enrollment_id}"
            )
        self.selection_changed.emit()

    def selected_choice(self) -> Optional[TuitionEnrollmentChoice]:
        return self._selected

    def selected_enrollment_id(self) -> Optional[int]:
        return self._selected.enrollment_id if self._selected is not None else None

    def clear_selection(self) -> None:
        self.results.clearSelection()
        self._selected = None
        self.selection_label.setText("Chưa chọn ghi danh.")
        self.selection_changed.emit()


__all__ = ["TuitionEnrollmentPicker"]
