# -*- coding: utf-8 -*-
"""One line of the history of a student, class or teacher."""
from datetime import datetime, timezone
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from centermanager.models.timeline_event import TimelineEvent
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.tokens import COLORS, SPACING
from centermanager.ui.words import event_sentence, event_title


class TimelineCard(QFrame):
    """When, what and who; read-only."""

    def __init__(self, event: TimelineEvent, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._event = event
        self.setObjectName("TimelineCard")
        self.setStyleSheet(
            f"QFrame#TimelineCard {{ border: none; "
            f"border-bottom: 1px solid {COLORS['border_subtle']}; }}"
        )
        self._setup_ui()

    def _setup_ui(self) -> None:
        row = QHBoxLayout(self)
        row.setContentsMargins(0, SPACING["sm"], 0, SPACING["sm"])
        row.setSpacing(SPACING["lg"])

        time_label = set_role(QLabel(self._format_time(self._event.created_at), self), "quiet")
        time_label.setFixedWidth(124)
        row.addWidget(time_label, 0, Qt.AlignmentFlag.AlignTop)

        words = QVBoxLayout()
        words.setSpacing(2)
        title_label = set_role(
            QLabel(event_title(self._event.title or self._event.event_type), self), "strong"
        )
        words.addWidget(title_label)
        if self._event.description:
            description = QLabel(event_sentence(self._event.description), self)
            description.setTextFormat(Qt.TextFormat.PlainText)
            description.setWordWrap(True)
            words.addWidget(description)
        row.addLayout(words, 1)

        actor = getattr(self._event, "created_by", None)
        actor_label = set_role(
            QLabel("Hệ thống" if actor in (None, "", "system") else str(actor), self), "caption"
        )
        row.addWidget(actor_label, 0, Qt.AlignmentFlag.AlignTop)

    def _format_time(self, dt: datetime) -> str:
        if dt.tzinfo is None:
            dt_utc = dt.replace(tzinfo=timezone.utc)
        else:
            dt_utc = dt.astimezone(timezone.utc)
        dt_local = dt_utc.astimezone()
        now_local = datetime.now().astimezone()

        if dt_local.date() == now_local.date():
            return f"Hôm nay {dt_local.strftime('%H:%M')}"
        elif (now_local - dt_local).days == 1:
            return f"Hôm qua {dt_local.strftime('%H:%M')}"
        else:
            return dt_local.strftime("%d/%m/%Y %H:%M")
