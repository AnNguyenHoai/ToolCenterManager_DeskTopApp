# -*- coding: utf-8 -*-
"""What waits for somebody, at the top of Home: each row leads to where it is done.

Only what the signed-in user may deal with is read and shown.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.dto.outstanding_dto import BALANCE_STATE_OWED
from centermanager.services.outstanding_service import OutstandingService
from centermanager.ui.class_workspace.contract_alerts import alert_text
from centermanager.ui.design_system.desktop import ElidedLabel, set_role
from centermanager.ui.design_system.foundation import Badge, BadgeTone
from centermanager.ui.design_system.tokens import COLORS, RADIUS, SPACING
from centermanager.ui.edit_access import can, holds
from centermanager.ui.page_loading import Read
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.words import SHORT_WEEKDAYS, money_text

logger = logging.getLogger(__name__)

ROWS_PER_CARD = 5
_THREE_COLUMNS_FROM = 960  # below it a name would be cut
_DEBTS = dict(
    view=OutstandingService.VIEW_COURSE_BALANCES, status_filter=BALANCE_STATE_OWED,
    sort_by="outstanding", ascending=False, limit=ROWS_PER_CARD,
)


@dataclass(frozen=True)
class ToDo:
    title: str
    detail: str
    value: str
    open: Callable[[], None]
    urgent: bool = False


class _Row(QPushButton):
    """Two lines and a value; pressed as a whole, with the mouse or the keyboard."""

    def __init__(self, item: ToDo, parent: QWidget) -> None:
        super().__init__(parent)
        self.item = item
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING["md"], SPACING["xs"], SPACING["md"], SPACING["xs"])
        row.setSpacing(SPACING["md"])
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(set_role(ElidedLabel(item.title, parent=self), "strong"))
        words.addWidget(set_role(ElidedLabel(item.detail, parent=self), "caption"))
        row.addLayout(words, 1)
        self.value_label = QLabel(item.value, self)
        set_role(self.value_label, "error" if item.urgent else "quiet")
        row.addWidget(self.value_label)
        for label in self.children():
            if isinstance(label, QLabel):
                label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAccessibleName(" · ".join(filter(None, (item.title, item.detail, item.value))))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.clicked.connect(lambda: item.open())

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt
        """Enter opens as the space bar does."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)


class ToDoCard(QFrame):
    """One kind of work: how much there is, the first few, and the way to all of it."""

    def __init__(self, title: str, all_text: str, open_all: Callable[[], None], parent: QWidget) -> None:
        super().__init__(parent)
        set_role(self, "card")
        self.rows: list[_Row] = []
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(SPACING["sm"], SPACING["md"], SPACING["sm"], SPACING["sm"])
        self._layout.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(SPACING["md"], 0, SPACING["md"], SPACING["xs"])
        head.addWidget(set_role(QLabel(title, self), "sectionTitle"))
        head.addStretch(1)
        self.count_badge = Badge("", parent=self)
        head.addWidget(self.count_badge)
        self._layout.addLayout(head)
        self.note_label = set_role(QLabel("", self), "quiet")
        self.note_label.setWordWrap(True)
        self.note_label.setContentsMargins(SPACING["md"], SPACING["sm"], SPACING["md"], SPACING["sm"])
        self._layout.addWidget(self.note_label)
        self._layout.addStretch(1)
        self.all_button = set_role(QPushButton(all_text, self), "link")
        self.all_button.clicked.connect(lambda: open_all())
        self._layout.addWidget(self.all_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.setStyleSheet(f"""
            QPushButton[row="true"] {{
                background: transparent; border: 1px solid transparent; padding: 0;
                min-height: 46px; max-height: 46px; border-radius: {RADIUS['md']}px; text-align: left;
            }}
            QPushButton[row="true"]:hover {{ background: {COLORS['surface_hover']}; }}
            QPushButton[row="true"]:pressed {{ background: {COLORS['surface_pressed']}; }}
            QPushButton[row="true"]:focus {{ border: 2px solid {COLORS['focus_ring']}; }}
        """)

    def show_items(self, items: Sequence[ToDo], count: int, unit: str, nothing: str) -> None:
        self._clear()
        self.count_badge.setText(f"{count} {unit}")
        self.count_badge.set_tone(BadgeTone.WARNING)
        self.count_badge.setVisible(count > 0)
        self.note_label.setText(nothing)
        self.note_label.setVisible(not items)
        for item in items:
            row = _Row(item, self)
            row.setProperty("row", True)
            self._layout.insertWidget(2 + len(self.rows), row)
            self.rows.append(row)

    def show_failure(self) -> None:
        self._clear()
        self.count_badge.hide()
        self.note_label.setText("Chưa tải được. Hãy bấm Tải lại.")
        self.note_label.show()

    def _clear(self) -> None:
        for row in self.rows:
            self._layout.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.rows.clear()


class ToDoArea(QWidget):
    """Sessions without attendance, contracts that end, and tuition that is owed."""

    def __init__(
        self, *, class_service, session_service, outstanding_service,
        open_class_list: Callable[[], None], open_debts: Callable[[], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._classes = class_service
        self._known_ids: list[int] = []  # the active classes when this was last filled
        self._sessions = session_service
        self._outstanding = outstanding_service
        self._open_debts = open_debts
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(SPACING["md"])
        self.sessions_card = self.contracts_card = self.debts_card = None
        sees_classes = RecordNavigator.can_open_class()
        if (
            sees_classes and holds(Capability.LESSON_VIEW) and holds(Capability.ATTENDANCE_UPDATE)
            and can("SessionService.get_sessions_for_classes")
        ):
            self.sessions_card = ToDoCard(
                "Buổi chờ điểm danh", "Xem danh sách lớp", open_class_list, self
            )
        if sees_classes and holds(Capability.STUDENT_UPDATE) and can(
            "ClassService.get_contract_alerts", "ClassService.renew_student"
        ):
            self.contracts_card = ToDoCard(
                "Hợp đồng cần gia hạn", "Xem danh sách lớp", open_class_list, self
            )
        if holds(Capability.FINANCE_VIEW) and can("OutstandingService.get_outstanding_page"):
            self.debts_card = ToDoCard("Học phí còn nợ", "Xem trang Công nợ", open_debts, self)
        self.cards = [
            card for card in (self.sessions_card, self.contracts_card, self.debts_card)
            if card is not None
        ]
        self._columns = 0
        self._arrange(3)

    @property
    def is_empty(self) -> bool:
        """Whether there is nothing that this user could deal with."""
        return not self.cards

    def _arrange(self, columns: int) -> None:
        columns = min(columns, len(self.cards))
        if columns == self._columns:
            return
        for column in range(3):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)
        for index, card in enumerate(self.cards):
            self._grid.addWidget(card, index // columns, index % columns)
        self._columns = columns

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt
        super().resizeEvent(event)
        self._arrange(3 if event.size().width() >= _THREE_COLUMNS_FROM else 2)

    # ---- Reading ----

    def page_reads(self):
        """One trip if the classes are those of the last time, else a second for the new ones."""
        first, of_classes = [], bool(self.sessions_card or self.contracts_card)
        if of_classes:
            first.append(Read(self._classes, "list_classes"))
        if self.debts_card:
            first.append(Read(self._outstanding, "get_outstanding_page", **_DEBTS))
        if not first:
            return
        known = self._known_ids
        answers = yield first + (self._reads_of(known) if of_classes and known else [])
        if of_classes and answers[0] is not None:
            ids = self._ids(answers[0])
            if ids != known:
                yield self._reads_of(ids)

    def _reads_of(self, ids: list[int]) -> list[Read]:
        reads = []
        if self.sessions_card:
            reads.append(Read(self._sessions, "get_sessions_for_classes", ids))
        if self.contracts_card:
            reads.append(Read(self._classes, "get_contract_alerts", ids))
        return reads

    @staticmethod
    def _ids(classes) -> list[int]:
        return [item.id for item in classes if item.is_active]

    def refresh(self) -> None:
        classes = []
        if self.sessions_card or self.contracts_card:
            try:
                classes = [item for item in self._classes.list_classes() if item.is_active]
                self._known_ids = self._ids(classes)
            except Exception:
                logger.exception("Home could not read the classes")
                classes = None
        for card, fill in (
            (self.sessions_card, lambda: self._show_sessions(classes)),
            (self.contracts_card, lambda: self._show_contracts(classes)),
            (self.debts_card, self._show_debts),
        ):
            if card is None:
                continue
            if classes is None and card is not self.debts_card:
                card.show_failure()
                continue
            try:
                fill()
            except Exception:
                logger.exception("Home could not read what is to be done")
                card.show_failure()

    def _show_sessions(self, classes) -> None:
        today = get_clock().today()
        names = {item.id: item.name for item in classes}
        due = sorted(
            (lesson for lessons in self._sessions.get_sessions_for_classes(list(names)).values()
             for lesson in lessons
             if lesson.status == "Scheduled" and lesson.scheduled_date <= today),
            key=lambda lesson: (lesson.scheduled_date, str(lesson.start_time or ""), lesson.id),
        )
        self.sessions_card.show_items(
            [ToDo(
                names[lesson.class_id], self._session_text(lesson),
                self._waiting_text(lesson.scheduled_date, today),
                lambda class_id=lesson.class_id: self._open_class(class_id),
                urgent=lesson.scheduled_date < today,
            ) for lesson in due[:ROWS_PER_CARD]],
            len(due), "buổi", "Mọi buổi đã qua đều được điểm danh.",
        )

    @staticmethod
    def _session_text(lesson) -> str:
        day = lesson.scheduled_date
        text = f"Buổi {lesson.session_number} · {SHORT_WEEKDAYS[day.weekday()]}, {day:%d/%m/%Y}"
        return f"{text} · {lesson.start_time:%H:%M}" if lesson.start_time else text

    @staticmethod
    def _waiting_text(day: date, today: date) -> str:
        days = (today - day).days
        return "Hôm nay" if not days else f"Trễ {days} ngày"

    def _show_contracts(self, classes) -> None:
        names = {item.id: item.name for item in classes}
        alerts = self._classes.get_contract_alerts(list(names))
        order = sorted(
            alerts, key=lambda item: (-alerts[item]["ended"], -alerts[item]["ending"], names[item])
        )
        self.contracts_card.show_items(
            [ToDo(
                names[class_id], alert_text(alerts[class_id]), "",
                lambda class_id=class_id: self._open_class(class_id),
            ) for class_id in order[:ROWS_PER_CARD]],
            sum(item["ended"] + item["ending"] for item in alerts.values()), "em",
            "Chưa có hợp đồng nào hết hoặc sắp hết.",
        )

    def _show_debts(self) -> None:
        rows, _total, stats = self._outstanding.get_outstanding_page(**_DEBTS)
        self.debts_card.show_items(
            [ToDo(
                row.student_name, row.class_name, money_text(row.debt_amount),
                lambda student_id=row.student_id: self._open_debt(student_id), urgent=True,
            ) for row in rows],
            stats.get("total_students_with_debt", 0), "em", "Không có học sinh nào còn nợ.",
        )

    # ---- Where the rows lead ----

    def _open_class(self, class_id: int) -> None:
        records = RecordNavigator.of(self)
        if records is not None:
            records.open_class(class_id)

    def _open_debt(self, student_id: int) -> None:
        records = RecordNavigator.of(self)
        if records is not None and records.can_open_student():
            records.open_student_finance(student_id)
        else:
            self._open_debts()


__all__ = ["ROWS_PER_CARD", "ToDo", "ToDoArea", "ToDoCard"]
