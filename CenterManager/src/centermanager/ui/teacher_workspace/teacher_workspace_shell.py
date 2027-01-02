# -*- coding: utf-8 -*-
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QStackedWidget,
    QFrame, QSizePolicy
)

from centermanager.ui.edit_access import server_mode
from centermanager.ui.page_loading import load_page, refresh_page
from centermanager.ui.workspace_navigation import WorkspaceNavigation
from centermanager.ui.workspace_header import WorkspaceHeader
from centermanager.ui.record_navigation import go_back, note_origin
from centermanager.ui.teacher_workspace.teacher_list_page import TeacherListPage
from centermanager.ui.teacher_workspace.teacher_detail_page import TeacherDetailPage
from centermanager.ui.teacher_workspace.teacher_dashboard_page import TeacherDashboardPage


class _NullNotificationService:
    def notify(self, *args, **kwargs) -> None:
        return None


class TeacherWorkspaceShell(QWidget):
    go_home = Signal()
    navigate_to_class = Signal(int)

    def __init__(
        self,
        teacher_service,
        assignment_service,
        document_service,
        timeline_service,
        platform_context=None,          # <-- THÊM
        collaboration_manager=None,     # <-- THÊM
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._teacher_service = teacher_service
        self._assignment_service = assignment_service
        self._document_service = document_service
        self._timeline_service = timeline_service
        self._platform_context = platform_context
        self._collaboration_manager = collaboration_manager

        self._current_teacher_id: Optional[int] = None
        self._notification_service = _NullNotificationService()

        # A page reads its data when it is opened, not while the window is built.
        self._setup_ui()
        self.nav.set_active_page("dashboard")

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.header = WorkspaceHeader("Teacher Workspace", "Dashboard")
        self.header.back_home_clicked.connect(self.go_home.emit)
        layout.addWidget(self.header)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        pages = [
            {"id": "dashboard", "icon": "📊", "label": "Dashboard"},
            {"id": "teachers", "icon": "👨‍🏫", "label": "Teachers"},
        ]
        self.nav = WorkspaceNavigation("Teacher Workspace", pages)
        self.nav.page_selected.connect(self.navigate_to)
        body.addWidget(self.nav)

        self.content_stack = QStackedWidget()
        self.content_stack.setFrameShape(QFrame.Shape.NoFrame)

        # Dashboard
        self.dashboard_page = TeacherDashboardPage(
            self._teacher_service,
            self._assignment_service,
            self._timeline_service
        )
        self.content_stack.addWidget(self.dashboard_page)

        # Teacher List
        self.list_page = TeacherListPage(
            self._teacher_service,
            self._assignment_service,
            self._document_service,
            self._timeline_service,
            self._collaboration_manager,
            self._notification_service,
        )
        self.list_page.teacher_selected.connect(self._on_teacher_selected)
        self.list_page.teacher_changed.connect(self._on_teacher_changed)
        self.content_stack.addWidget(self.list_page)

        # Teacher Detail
        self.detail_page = TeacherDetailPage(
            self._teacher_service,
            self._assignment_service,
            self._document_service,
            self._timeline_service,
            self._collaboration_manager,
            self._notification_service,
        )
        self.detail_page.back_clicked.connect(self._on_back_from_detail)
        self.detail_page.teacher_updated.connect(self._on_teacher_updated)
        self.detail_page.class_clicked.connect(self.navigate_to_class.emit)
        self.content_stack.addWidget(self.detail_page)

        body.addWidget(self.content_stack, 1)
        layout.addLayout(body)

    def navigate_to(self, page_id: str) -> None:
        if page_id == "dashboard":
            self.content_stack.setCurrentWidget(self.dashboard_page)
            self.nav.set_active_page("dashboard")
            self.header.set_context("Teacher Workspace", "Dashboard")
            load_page(self.dashboard_page)
        elif page_id == "teachers":
            self.content_stack.setCurrentWidget(self.list_page)
            self.nav.set_active_page("teachers")
            self.header.set_context("Teacher Workspace", "Teachers")
            load_page(self.list_page)

    def _on_teacher_selected(self, teacher_id: int) -> None:
        note_origin(self, teacher_id)
        self._current_teacher_id = teacher_id
        self._open_teacher(teacher_id)
        self.content_stack.setCurrentWidget(self.detail_page)
        self.nav.set_active_page("teachers")
        self.header.set_context("Teacher Workspace", "Teacher Detail")

    def _on_back_from_detail(self) -> None:
        """``navigate_to`` reads ``list_page`` again, so its rows are current."""
        if not go_back(self):
            self.navigate_to("teachers")

    def current_record(self) -> Optional[tuple]:
        """What ``show_record`` needs to show the teacher in front again, if one is."""
        if self.content_stack.currentWidget() is not self.detail_page:
            return None
        return (self._current_teacher_id,)

    def show_record(self, teacher_id: int) -> None:
        self._on_teacher_selected(teacher_id)

    def _on_teacher_updated(self) -> None:
        self._refresh_teacher_views()

    def _on_teacher_changed(self) -> None:
        self._refresh_teacher_views()

    def visible_page(self):
        """The page in front, for the automatic refresh."""
        return self.content_stack.currentWidget()

    def reload_current_page(self) -> None:
        """Read the visible page again without leaving it."""
        page = self.content_stack.currentWidget()
        if page is self.detail_page:
            if self._current_teacher_id is not None:
                self._open_teacher(self._current_teacher_id, always=True)
        else:
            refresh_page(page)

    def _open_teacher(self, teacher_id: int, *, always: bool = False) -> None:
        load_page(
            self.detail_page, lambda: self.detail_page.load_teacher(teacher_id),
            subject=teacher_id, reads=lambda: self.detail_page.reads_for(teacher_id),
            always=always,
        )

    def _refresh_teacher_views(self) -> None:
        if server_mode():
            # The page of the change has read its data again already, and the
            # other pages do so when they are opened.
            return
        # Mutations may originate from the list or detail page. Keep all
        # dependent read models synchronized without changing navigation.
        self.list_page.refresh()
        self.dashboard_page.refresh()

        # If the detail page is currently visible, reload the same aggregate
        # so edits, assignments and documents cannot leave stale detail data.
        if (
            self._current_teacher_id is not None
            and self.content_stack.currentWidget() is self.detail_page
        ):
            self.detail_page.load_teacher(self._current_teacher_id)

    def set_write_enabled(self, enabled: bool) -> None:
        if hasattr(self.list_page, 'set_write_enabled'):
            self.list_page.set_write_enabled(enabled)
        if hasattr(self.detail_page, 'set_write_enabled'):
            self.detail_page.set_write_enabled(enabled)