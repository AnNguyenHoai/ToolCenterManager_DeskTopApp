# -*- coding: utf-8 -*-
"""
DiagnosticsPage - displays collaboration and system diagnostics.
"""
import logging
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from centermanager.platform.collaboration import CollaborationManager
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.page import HeadBar
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.edit_words import in_words

logger = logging.getLogger(__name__)

_HEALTH = {
    "HEALTHY": ("Bình thường", "done"),
    "WARNING": ("Cần chú ý", "attention"),
    "UNKNOWN": ("Chưa rõ", "quiet"),
}
_SYNC = {"enabled": "Đang dùng", "disabled": "Chưa thiết lập"}
_NAMES = {
    "mode": "Chế độ", "session": "Mã phiên", "lock": "Đang khóa", "lock_stale": "Khóa đã quá hạn",
    "has_lease": "Có hạn giữ quyền sửa", "error": "Lỗi",
}


def _value(value: object) -> str:
    """A fact as the user reads it; a missing one is a dash."""
    if value is None or value == "":
        return "–"
    if isinstance(value, bool):
        return "Có" if value else "Không"
    return in_words(str(value))


def _get(part: object, name: str) -> object:
    """Older parts of the platform answer with dictionaries, newer ones with objects."""
    return part.get(name) if isinstance(part, dict) else getattr(part, name, None)


class DiagnosticsPage(QWidget):
    def __init__(
        self,
        collaboration_manager: CollaborationManager,
        parent: Optional[QWidget] = None
    ):
        super().__init__(parent)
        self._collaboration_manager = collaboration_manager
        self._setup_ui()
        self.refresh()

    def _setup_ui(self) -> None:
        self.head_bar = HeadBar(self)
        self.head_bar.more.add("Tải lại", self.refresh)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        self.container_layout = QVBoxLayout(container)
        self.container_layout.setContentsMargins(0, 0, 0, 0)
        self.container_layout.setSpacing(SPACING["md"])
        self.container_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(container)
        layout.addWidget(scroll)

    def refresh(self) -> None:
        self._clear_container()
        try:
            diag = self._collaboration_manager.get_diagnostics()
            try:
                health = self._collaboration_manager.get_health()
            except AttributeError:
                health = {"status": "UNKNOWN", "details": {}}
            self._add_health(health)
            self._add_parts(diag)
        except Exception as exc:
            logger.exception("Failed to refresh diagnostics")
            self._add_section("Chưa đọc được tình trạng", [("Lỗi", str(exc), "error")])

    def _add_health(self, health: object) -> None:
        status = _get(health, "status")
        status = str(getattr(status, "value", status))
        words, role = _HEALTH.get(status, ("Có lỗi", "error"))
        details = _get(health, "details")
        facts = [("Chung", words, role)]
        if isinstance(details, dict):
            facts += [(_NAMES.get(name, name), _value(fact)) for name, fact in details.items()]
        elif details:
            facts.append(("Chi tiết", str(details)))
        self._add_section("Tình trạng", facts)

    def _add_parts(self, diag: dict) -> None:
        lock, session = diag.get("lock", {}), diag.get("session", {})
        git, beat = diag.get("git", {}), diag.get("heartbeat", {})
        self._add_section("Chế độ làm việc", [
            ("Chế độ", _value(diag.get("mode"))), ("Người dùng", _value(diag.get("user"))),
        ])
        self._add_section("Quyền sửa", [
            ("Đang khóa", _value(bool(_get(lock, "locked")))),
            ("Người giữ", _value(_get(lock, "owner"))),
            ("Mã phiên", _value(_get(lock, "session_id"))),
            ("Bắt đầu lúc", _value(_get(lock, "started_at"))),
            ("Tín hiệu gần nhất", _value(_get(lock, "last_heartbeat"))),
            ("Đã quá hạn", _value(bool(_get(lock, "is_stale")))),
        ])
        self._add_section("Phiên sửa trên máy này", [
            ("Đang sửa", _value(bool(_get(session, "active")))),
            ("Người dùng", _value(_get(session, "owner"))),
            ("Mã phiên", _value(_get(session, "session_id"))),
        ])
        state = _get(git, "state")
        facts = [("Trạng thái", _SYNC.get(str(state), _value(state)))]
        if state != "disabled":
            facts += [
                ("Tình trạng", _value(_get(git, "status"))),
                ("Nhánh", _value(_get(git, "branch"))),
                ("Bản dữ liệu", _value(_get(git, "commit"))),
                ("Lỗi gần nhất", _value(_get(git, "last_error"))),
            ]
        self._add_section("Đồng bộ qua Git", facts)
        self._add_section("Tín hiệu giữ phiên", [
            ("Đang chạy", _value(bool(_get(beat, "is_running")))),
            ("Số lần", _value(_get(beat, "heartbeat_count"))),
            ("Lần gần nhất", _value(_get(beat, "last_heartbeat"))),
            ("Người dùng", _value(_get(beat, "owner"))),
        ])
        self._add_section("Nền tảng", [
            ("Phiên bản", _value(diag.get("platform_version", 0))),
            ("Cách cài đặt", _value(diag.get("deployment_profile"))),
        ])

    def _clear_container(self) -> None:
        while self.container_layout.count():
            widget = self.container_layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    def _add_section(self, title: str, facts: list) -> None:
        card = set_role(QFrame(), "card")
        layout = QVBoxLayout(card)
        layout.addWidget(set_role(QLabel(title), "sectionTitle"))
        form = QFormLayout()
        form.setHorizontalSpacing(SPACING["xl"])
        layout.addLayout(form)
        for name, text, *role in facts:
            value = QLabel(text)
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if role:
                set_role(value, role[0])
            caption = set_role(QLabel(name), "quiet")
            caption.setMinimumWidth(170)
            form.addRow(caption, value)
        self.container_layout.addWidget(card)
