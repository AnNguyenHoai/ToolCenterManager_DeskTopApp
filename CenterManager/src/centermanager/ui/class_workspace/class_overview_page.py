# -*- coding: utf-8 -*-
"""Operational overview of active classes and their active students."""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from centermanager.core.data_areas import DataArea
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import (
    Button,
    ButtonVariant,
    ComponentSize,
    Input,
)
from centermanager.ui.design_system.tokens import (
    SPACING,
)
from centermanager.ui.edit_access import server_mode
from centermanager.ui.page_loading import Read

logger = logging.getLogger(__name__)


class ClassOverviewPage(QWidget):
    """Fast read-only view of active classes and current students."""

    SHOWN_AREAS = frozenset({
        DataArea.CLASSES, DataArea.ENROLLMENTS, DataArea.STUDENTS, DataArea.TEACHERS,
    })

    class_selected = Signal(int)

    def __init__(self, class_service, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._class_service = class_service
        self._overview: list[dict] = []
        self._setup_ui()
        if not server_mode():  # There the page reads its data when it is opened.
            self.refresh()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(SPACING["md"])

        self.search_input = Input(
            "Tìm theo lớp, khóa học, giáo viên, tên hoặc mã học sinh…",
            size=ComponentSize.MEDIUM,
            clearable=True,
            parent=self,
        )
        self.search_input.setMinimumWidth(360)
        self.search_input.textChanged.connect(self._render)
        self.search_input.setMaximumWidth(520)
        self.summary_label = set_role(QLabel("", self), "quiet")
        line = QHBoxLayout()
        line.setSpacing(SPACING["md"])
        line.addWidget(self.search_input, 1)
        line.addWidget(self.summary_label)
        line.addStretch()
        root.addLayout(line)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)

        self.container = QWidget(self.scroll)
        self.cards_layout = QVBoxLayout(self.container)
        self.cards_layout.setContentsMargins(0, 0, SPACING["sm"], 0)
        self.cards_layout.setSpacing(SPACING["md"])
        self.cards_layout.addStretch()
        self.scroll.setWidget(self.container)
        root.addWidget(self.scroll, 1)

    def page_reads(self):
        yield [Read(self._class_service, "get_active_class_overview")]

    def refresh(self) -> None:
        try:
            self._overview = list(self._class_service.get_active_class_overview())
            self._render()
        except Exception:
            logger.exception("Failed to load active class overview")
            self._overview = []
            self._render(error_message="Chưa tải được danh sách lớp.")

    def _clear_cards(self) -> None:
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()  # It is only deleted by the next round of events.
                widget.deleteLater()

    @staticmethod
    def _matches_class(item: dict, term: str) -> bool:
        if not term:
            return True
        haystacks = [
            item.get("class_name", ""),
            item.get("course", ""),
            " ".join(item.get("teachers") or []),
        ]
        if any(term in str(value).casefold() for value in haystacks):
            return True
        for student in item.get("students") or []:
            if term in str(student.get("student_code", "")).casefold():
                return True
            if term in str(student.get("full_name", "")).casefold():
                return True
        return False

    @staticmethod
    def _visible_students(item: dict, term: str) -> list[dict]:
        students = list(item.get("students") or [])
        if not term:
            return students
        class_matches = any(
            term in str(value).casefold()
            for value in (
                item.get("class_name", ""),
                item.get("course", ""),
                " ".join(item.get("teachers") or []),
            )
        )
        if class_matches:
            return students
        return [
            student
            for student in students
            if term in str(student.get("student_code", "")).casefold()
            or term in str(student.get("full_name", "")).casefold()
        ]

    def _render(self, _text: str = "", *, error_message: Optional[str] = None) -> None:
        self._clear_cards()

        if error_message:
            message = set_role(QLabel(error_message, self.container), "error")
            message.setAlignment(Qt.AlignmentFlag.AlignCenter)
            message.setMargin(SPACING["xl"])
            self.cards_layout.addWidget(message)
            self.cards_layout.addStretch()
            self.summary_label.setText("")
            return

        term = self.search_input.text().strip().casefold()
        visible = [item for item in self._overview if self._matches_class(item, term)]
        total_students = sum(item.get("active_student_count", 0) for item in visible)
        self.summary_label.setText(
            f"{len(visible)} lớp đang học · {total_students} học sinh"
        )

        if not visible:
            message = set_role(QLabel("Không có lớp nào khớp từ tìm.", self.container), "quiet")
            message.setAlignment(Qt.AlignmentFlag.AlignCenter)
            message.setMargin(SPACING["xl"])
            self.cards_layout.addWidget(message)
            self.cards_layout.addStretch()
            return

        for item in visible:
            self.cards_layout.addWidget(self._build_class_card(item, term))
        self.cards_layout.addStretch()

    def _build_class_card(self, item: dict, term: str) -> QFrame:
        card = set_role(QFrame(self.container), "card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING["lg"], SPACING["md"], SPACING["lg"], SPACING["md"])
        layout.setSpacing(SPACING["sm"])

        header = QHBoxLayout()
        name = set_role(QLabel(item.get("class_name", ""), card), "sectionTitle")
        header.addWidget(name, 1)

        count = item.get("active_student_count", 0)
        capacity = item.get("capacity")
        count_text = f"{count} em" if capacity is None else f"{count} / {capacity} em"
        count_label = set_role(QLabel(count_text, card), "quiet")
        header.addWidget(count_label)

        open_btn = Button(
            "Mở lớp",
            variant=ButtonVariant.GHOST,
            size=ComponentSize.SMALL,
            parent=card,
        )
        class_id = int(item["class_id"])
        open_btn.clicked.connect(
            lambda _checked=False, cid=class_id: self.class_selected.emit(cid)
        )
        header.addWidget(open_btn)
        layout.addLayout(header)

        meta_parts = []
        if item.get("course"):
            meta_parts.append(item["course"])
        if item.get("teachers"):
            meta_parts.append("Giáo viên: " + ", ".join(item["teachers"]))
        meta = set_role(QLabel(" · ".join(meta_parts) if meta_parts else "Chưa có khóa học và giáo viên", card), "quiet")
        layout.addWidget(meta)

        students = self._visible_students(item, term)
        if not students:
            empty = set_role(QLabel("Chưa có học sinh.", card), "quiet")
            layout.addWidget(empty)
        else:
            for student in students:
                code = student.get("student_code") or "—"
                full_name = student.get("full_name") or "Chưa có tên"
                student_label = QLabel(f"{code}   {full_name}", card)
                student_label.setObjectName("ClassOverviewStudent")
                layout.addWidget(student_label)

        return card


__all__ = ["ClassOverviewPage"]
