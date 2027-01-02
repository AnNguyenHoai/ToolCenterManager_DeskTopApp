# -*- coding: utf-8 -*-
"""Home: first what is to be done, then the parts of the app with their figures.

The figures come from the permission-filtered ``WorkspaceSummary`` objects of
``HomeDashboardService``; what is to be done is in ``to_do``. ``workspace_selected``
leaves the navigation to the main window.
"""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.services.home_dashboard_service import HomeDashboardService
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import Button, ButtonVariant, EmptyState, ErrorState
from centermanager.ui.design_system.page import PageHead, page_margins
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.home.to_do import ToDoArea
from centermanager.ui.home.workspace_card import WorkspaceCard
from centermanager.ui.page_loading import Read, load_page
from centermanager.ui.words import WEEKDAYS

logger = logging.getLogger(__name__)

_ORDER = ("student", "class", "finance", "teacher", "employee", "admin")


class HomePage(QWidget):
    """Where everybody starts; backed by ``HomeDashboardService``."""

    SHOWN_AREAS = frozenset({
        DataArea.STUDENTS, DataArea.CLASSES, DataArea.ENROLLMENTS, DataArea.SESSIONS,
        DataArea.FINANCE, DataArea.TEACHERS, DataArea.EMPLOYEES,
    })

    workspace_selected = Signal(str)
    page_selected = Signal(str, str)  # a workspace and its page

    def __init__(
        self, home_service: HomeDashboardService, parent: Optional[QWidget] = None, *,
        class_service, session_service, outstanding_service, to_do_follows: bool = False,
    ) -> None:
        """``to_do_follows``: the figures are shown first, ``load_to_do`` reads the rest."""
        super().__init__(parent)
        self._service = home_service
        self._cards: list[WorkspaceCard] = []
        self._closed_parts: frozenset[str] = frozenset()
        self._state_widget: Optional[QWidget] = None
        self._setup_ui(class_service, session_service, outstanding_service)
        self._shows_to_do = not to_do_follows
        self.refresh()
        self._shows_to_do = True

    def _setup_ui(self, class_service, session_service, outstanding_service) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        root.addWidget(self.scroll_area)
        container = QWidget(self.scroll_area)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(*page_margins())
        layout.setSpacing(SPACING["lg"])
        self.scroll_area.setWidget(container)

        self.head = PageHead("Trang chủ", parent=container)
        self.refresh_button = self.head.add(
            Button("Tải lại", variant=ButtonVariant.SECONDARY, parent=self.head)
        )
        self.refresh_button.clicked.connect(self._on_refresh_clicked)
        layout.addWidget(self.head)

        self.dashboard_content = QWidget(container)
        content = QVBoxLayout(self.dashboard_content)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(SPACING["md"])
        self.to_do_title = set_role(QLabel("Việc cần làm", self.dashboard_content), "sectionTitle")
        content.addWidget(self.to_do_title)
        self.to_do = ToDoArea(
            class_service=class_service, session_service=session_service,
            outstanding_service=outstanding_service,
            open_class_list=lambda: self.page_selected.emit("class", "classes"),
            open_debts=lambda: self.page_selected.emit("finance", "outstanding"),
            parent=self.dashboard_content,
        )
        content.addWidget(self.to_do)
        for widget in (self.to_do_title, self.to_do):
            widget.setVisible(not self.to_do.is_empty)
        content.addSpacing(SPACING["sm"])
        content.addWidget(
            set_role(QLabel("Cả trung tâm", self.dashboard_content), "sectionTitle")
        )
        self.workspace_grid = QGridLayout()
        self.workspace_grid.setSpacing(SPACING["md"])
        for column in range(3):
            self.workspace_grid.setColumnStretch(column, 1)
        content.addLayout(self.workspace_grid)
        layout.addWidget(self.dashboard_content)

        self.state_host = QWidget(container)
        self.state_layout = QVBoxLayout(self.state_host)
        self.state_host.hide()
        layout.addWidget(self.state_host, 1)
        layout.addStretch()

    # ---- Reading ----

    def _on_refresh_clicked(self) -> None:
        load_page(self, lambda: self.refresh(force=True), always=True)

    def page_reads(self):
        """The figures together with the first reads of what is to be done."""
        to_do = self.to_do.page_reads()
        first = next(to_do, [])
        answers = yield [Read(self._service, "get_workspace_summaries"), *first]
        if first:
            try:
                yield to_do.send(answers[1:])
            except StopIteration:
                pass

    def load_to_do(self) -> None:
        """After signing in: Home is already there, this follows in the background."""
        if not self.to_do.is_empty:
            load_page(
                self, self.to_do.refresh, reads=self.to_do.page_reads, part=self.to_do, always=True
            )

    def refresh(self, *, force: bool = False) -> None:
        today = get_clock().today()
        self.head.set_note(f"{WEEKDAYS[today.weekday()]}, {today:%d/%m/%Y}")
        try:
            if force and hasattr(self._service, "refresh"):
                self._service.refresh()
            self._populate_workspace_cards()
        except Exception:
            logger.exception("Failed to refresh Home")
            self._show_error_state()
            return
        if self._shows_to_do:
            self.to_do.refresh()

    def _populate_workspace_cards(self) -> None:
        summaries = list(self._service.get_workspace_summaries())
        self._clear_workspace_grid()
        if not summaries:
            self._show_empty_state()
            return
        summaries.sort(key=lambda item: (
            _ORDER.index(item.workspace_id) if item.workspace_id in _ORDER else len(_ORDER),
            item.name.casefold(),
        ))
        for summary in summaries:
            if summary.workspace_id in self._closed_parts:
                continue
            card = WorkspaceCard(
                workspace_id=summary.workspace_id, name=summary.name,
                summary_text=summary.summary_text, health_details=summary.health_details,
                parent=self.dashboard_content,
            )
            card.clicked.connect(self._on_workspace_clicked)
            self._cards.append(card)
        self._place_cards()
        self._show_dashboard_content()

    def _place_cards(self) -> None:
        for index, card in enumerate(self._cards):
            self.workspace_grid.addWidget(card, index // 3, index % 3)

    def close_parts(self, parts: frozenset[str]) -> None:
        """Parts that the server refuses to this user: no card leads to a locked page."""
        self._closed_parts = parts
        for card in [card for card in self._cards if card.workspace_id in parts]:
            self._cards.remove(card)
            self.workspace_grid.removeWidget(card)
            card.hide()
            card.deleteLater()
        self._place_cards()

    def _clear_workspace_grid(self) -> None:
        self._cards.clear()
        while self.workspace_grid.count():
            widget = self.workspace_grid.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    # ---- Instead of the content ----

    def _clear_state(self) -> None:
        if self._state_widget is None:
            return
        self.state_layout.removeWidget(self._state_widget)
        self._state_widget.hide()
        self._state_widget.deleteLater()
        self._state_widget = None

    def _show_dashboard_content(self) -> None:
        self._clear_state()
        self.state_host.hide()
        self.dashboard_content.show()

    def _show_state(self, widget: QWidget) -> None:
        self.dashboard_content.hide()
        self._clear_state()
        self._state_widget = widget
        self.state_layout.addWidget(widget)
        self.state_host.show()

    def _show_empty_state(self) -> None:
        self._show_state(EmptyState(
            icon=None, title="Chưa có mục nào để mở",
            description="Tài khoản của bạn chưa được cấp quyền. Hãy hỏi người quản trị.",
            parent=self.state_host,
        ))

    def _show_error_state(self) -> None:
        self._show_state(ErrorState(
            title="Chưa tải được trang chủ", description="Hãy thử tải lại.",
            retry_text="Thử lại", retry_callback=self._on_refresh_clicked, parent=self.state_host,
        ))

    def _on_workspace_clicked(self, workspace_id: str) -> None:
        self.workspace_selected.emit(workspace_id)

    # ---- The way back from a record that was opened here ----

    def visible_page(self) -> QWidget:
        return self

    def current_record(self) -> tuple:
        return ()

    def show_record(self) -> None:
        load_page(self)


__all__ = ["HomePage"]
