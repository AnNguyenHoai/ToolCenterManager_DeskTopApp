# -*- coding: utf-8 -*-
"""
ParentCard widget - displays a single parent with Edit/Delete buttons.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLabel, QFrame, QPushButton
)

from centermanager.models.parent import Parent
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.words import RELATIONS, choice_text


class ParentCard(QFrame):
    """Card displaying parent information with action buttons."""
    edit_clicked = Signal(int)      # parent_id
    delete_clicked = Signal(int)    # parent_id

    def __init__(self, parent: Parent, parent_widget=None) -> None:
        super().__init__(parent_widget)
        self._parent = parent
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["xs"])

        name = set_role(QLabel(parent.name or "—", self), "strong")
        name.setWordWrap(True)
        layout.addWidget(name)
        about = [choice_text(RELATIONS, parent.relation_type)]
        if parent.is_primary_contact:
            about.append("liên hệ chính")
        if any(about):
            layout.addWidget(set_role(QLabel(" · ".join(filter(None, about)), self), "quiet"))
        for title, value in (
            ("Điện thoại", parent.phone), ("Email", parent.email),
            ("Nghề nghiệp", parent.occupation), ("Địa chỉ", parent.address),
            ("Ghi chú", parent.notes),
        ):
            if value:
                line = QLabel(value if title == "Điện thoại" else f"{title}: {value}", self)
                line.setTextFormat(Qt.TextFormat.PlainText)
                line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                line.setToolTip(title)
                line.setWordWrap(True)
                layout.addWidget(line)

        buttons = QHBoxLayout()
        self.edit_btn = set_role(QPushButton("Sửa", self), "link")
        self.edit_btn.setAccessibleName(f"Sửa phụ huynh {parent.name}")
        self.delete_btn = set_role(QPushButton("Xóa", self), "link")
        self.delete_btn.setAccessibleName(f"Xóa phụ huynh {parent.name}")
        buttons.addWidget(self.edit_btn)
        buttons.addWidget(self.delete_btn)
        buttons.addStretch()
        layout.addLayout(buttons)

        # Connect signals
        self.edit_btn.clicked.connect(lambda: self.edit_clicked.emit(self._parent.id))
        self.delete_btn.clicked.connect(lambda: self.delete_clicked.emit(self._parent.id))
