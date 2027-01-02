# -*- coding: utf-8 -*-
"""
TeacherListPage - list of teachers with search, filter, CRUD.
Now with collaboration support.
"""
import logging
from typing import Optional, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QMessageBox, QMenu, QHeaderView
)
from PySide6.QtGui import QAction

from centermanager.client.read_ahead import Read
from centermanager.core.data_areas import DataArea
from centermanager.models.teacher import Teacher
from centermanager.services.teacher_service import TeacherService
from centermanager.services.teacher_assignment_service import TeacherAssignmentService
from centermanager.services.teacher_document_service import TeacherDocumentService
from centermanager.services.teacher_timeline_service import TeacherTimelineService
from centermanager.ui.design_system.foundation import ButtonVariant, Toolbar
from centermanager.ui.page_loading import Read, at_once, load_rows, refresh_page, show_change
from centermanager.ui.shared.row_actions import RowAction, add_row_actions
from centermanager.ui.shared import (
    BulkActionBar, DataTable, LoadingWidget, SearchToolbar, TableDensity
)
from centermanager.ui.teacher_workspace.teacher_form_dialog import TeacherFormDialog
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.remote_errors import show_not_loaded, shown_by_main_window
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.notification import NotificationService
from centermanager.ui.background_action import in_background, opening


logger = logging.getLogger(__name__)


class TeacherListPage(QWidget):
    SHOWN_AREAS = frozenset({DataArea.TEACHERS, DataArea.CLASSES})

    teacher_selected = Signal(int)
    teacher_changed = Signal()

    def __init__(
        self,
        teacher_service: TeacherService,
        assignment_service: TeacherAssignmentService,
        document_service: TeacherDocumentService,
        timeline_service: TeacherTimelineService,
        collaboration_manager: CollaborationManager,
        notification_service: NotificationService,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._teacher_service = teacher_service
        self._assignment_service = assignment_service
        self._document_service = document_service
        self._timeline_service = timeline_service
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._teachers: List[Teacher] = []
        self._filtered: List[Teacher] = []
        self._sort_key: Optional[str] = None
        self._sort_asc: bool = True
        self._selected_ids: List[int] = []
        self._status_filter: str = "ACTIVE"
        self._assignment_filter: str = "ALL"

        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        toolbar = Toolbar(self)
        self.search_bar = SearchToolbar(
            placeholder="Search by code, name, phone, email...",
            filters=[
                {"key": "status", "label": "Status", "options": ["Active", "Inactive", "Archived"]},
                {"key": "assignment", "label": "Assignment", "options": ["Has Classes", "No Classes"]},
            ],
            parent=toolbar,
        )
        self.search_bar.search_changed.connect(self._on_search)
        self.search_bar.filters_changed.connect(self._on_toolbar_filters_changed)
        self.status_filter = self.search_bar.filter_controls["status"]
        self.assignment_filter = self.search_bar.filter_controls["assignment"]
        status_control = self.status_filter
        previous = status_control.blockSignals(True)
        self.search_bar.set_filter_value("status", "Active")
        status_control.blockSignals(previous)
        toolbar.add_widget(self.search_bar, align="start")

        self.refresh_btn = toolbar.add_action(
            "Refresh", lambda: refresh_page(self), variant=ButtonVariant.SECONDARY
        )
        self.add_btn = toolbar.add_action(
            "Add Teacher", self.show_add_dialog, variant=ButtonVariant.PRIMARY
        )

        self.bulk_bar = BulkActionBar(toolbar)
        self.bulk_archive_btn = self.bulk_bar.add_action(
            "archive",
            "Archive selected",
            self._bulk_archive,
            variant=ButtonVariant.DANGER,
        )
        self.bulk_bar.clear_requested.connect(self._clear_selection)
        self.bulk_count_label = self.bulk_bar.count_label
        self.bulk_clear_btn = self.bulk_bar.clear_button
        toolbar.add_widget(self.bulk_bar, align="end")
        layout.addWidget(toolbar)

        columns = [
            {"key": "teacher_code", "label": "Code", "sortable": True},
            {"key": "full_name", "label": "Name", "sortable": True},
            {"key": "phone", "label": "Phone", "sortable": True},
            {"key": "email", "label": "Email", "sortable": True},
            {"key": "status", "label": "Status", "sortable": True},
            {"key": "classes", "label": "Assigned Classes", "sortable": False},
        ]
        self.data_table = DataTable(
            columns,
            page_size=20,
            density=TableDensity.COMPACT,
            empty_title="No teachers found",
            empty_message="Teacher records matching the current view will appear here.",
        )
        self.data_table.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.data_table.table.horizontalHeader().setStretchLastSection(False)
        self.data_table.sort_requested.connect(self._on_sort)
        self.data_table.selection_changed.connect(self._on_selection_changed)
        self.data_table.row_double_clicked.connect(self._on_row_double_clicked)
        self.data_table.context_menu_requested.connect(self._on_context_menu)
        layout.addWidget(self.data_table)

        self.loading = LoadingWidget()
        self.loading.setVisible(False)
        layout.addWidget(self.loading)

    def page_reads(self):
        reads = []
        if self._status_filter != "ARCHIVED":
            reads.append(Read(self._teacher_service, "list_teachers"))
        if self._status_filter in ("ARCHIVED", "ALL"):
            reads.append(Read(self._teacher_service, "list_archived_teachers"))
        yield reads

    def refresh(self) -> None:
        self.loading.setVisible(True)
        try:
            if self._status_filter == "ARCHIVED":
                self._teachers = self._teacher_service.list_archived_teachers()
            elif self._status_filter == "ALL":
                self._teachers = (
                    self._teacher_service.list_teachers()
                    + self._teacher_service.list_archived_teachers()
                )
            else:
                self._teachers = self._teacher_service.list_teachers()
            self._clear_selection()
            self._apply_filters_and_sort()
        except Exception as e:
            logger.exception("Failed to refresh teacher list")
            if shown_by_main_window(e):
                self._teachers = self._filtered = []
                self._clear_selection()
                show_not_loaded(self.data_table)
            else:
                QMessageBox.critical(self, "Error", "Failed to load teachers.")
        finally:
            self.loading.setVisible(False)

    def _apply_filters_and_sort(self) -> None:
        filtered = self._filter_teachers(self.search_bar.text())
        if self._sort_key:
            filtered.sort(key=lambda t: getattr(t, self._sort_key, ""), reverse=not self._sort_asc)
        self._filtered = filtered
        self._populate_table()

    def _filter_teachers(self, text: str) -> List[Teacher]:
        teachers = self._teachers[:]

        if self._status_filter == "ACTIVE":
            teachers = [t for t in teachers if t.status == Teacher.STATUS_ACTIVE]
        elif self._status_filter == "INACTIVE":
            teachers = [t for t in teachers if t.status == Teacher.STATUS_INACTIVE]

        if self._assignment_filter == "ASSIGNED":
            teachers = [t for t in teachers if bool(t.assigned_classes)]
        elif self._assignment_filter == "UNASSIGNED":
            teachers = [t for t in teachers if not bool(t.assigned_classes)]

        if not text.strip():
            return teachers

        lower = text.strip().lower()
        return [
            t for t in teachers
            if lower in (t.teacher_code or "").lower()
            or lower in (t.full_name or "").lower()
            or lower in (t.phone or "").lower()
            or lower in (t.email or "").lower()
        ]

    def _populate_table(self) -> None:
        data = []
        for t in self._filtered:
            classes = ", ".join([c.name for c in t.assigned_classes]) if t.assigned_classes else "-"
            data.append({
                "teacher_code": t.teacher_code,
                "full_name": t.full_name,
                "phone": t.phone or "-",
                "email": t.email or "-",
                "status": "ARCHIVED" if t.deleted_at is not None else (t.status or "-"),
                "classes": classes,
                "_id": t.id,
            })
        self.data_table.set_data(data, len(data))

    def _on_search(self, text: str) -> None:
        self._apply_filters_and_sort()

    def _on_toolbar_filters_changed(self, filters) -> None:
        status_map = {
            "Active": "ACTIVE",
            "Inactive": "INACTIVE",
            "Archived": "ARCHIVED",
        }
        assignment_map = {
            "Has Classes": "ASSIGNED",
            "No Classes": "UNASSIGNED",
        }
        previous_status = self._status_filter
        status_label = filters.get("status", "")
        assignment_label = filters.get("assignment", "")
        self._status_filter = status_map.get(status_label, "ALL")
        self._assignment_filter = assignment_map.get(assignment_label, "ALL")
        assignment_control = self.search_bar.filter_controls.get("assignment")
        if assignment_control is not None:
            assignment_control.setEnabled(self._status_filter != "ARCHIVED")
        self.add_btn.setEnabled(self._status_filter != "ARCHIVED")
        restrict(self.add_btn, "TeacherService.create_teacher")
        dataset_scope_changed = (
            previous_status in {"ARCHIVED", "ALL"}
            or self._status_filter in {"ARCHIVED", "ALL"}
        ) and previous_status != self._status_filter
        if dataset_scope_changed:
            load_rows(self, self.refresh, self.data_table)
        else:
            self._clear_selection()
            self._apply_filters_and_sort()

    def _on_sort(self, key: str, ascending: bool) -> None:
        self._sort_key = key
        self._sort_asc = ascending
        self._apply_filters_and_sort()

    def _on_selection_changed(self, indices: List[int]) -> None:
        self._selected_ids = []
        for visible_row in indices:
            data_index = self.data_table.data_index_for_visible_row(visible_row)
            if 0 <= data_index < len(self._filtered):
                self._selected_ids.append(self._filtered[data_index].id)
        self._update_bulk_bar()

    def _update_bulk_bar(self) -> None:
        count = len(self._selected_ids)
        can_archive = self._status_filter != "ARCHIVED"
        self.bulk_bar.setVisible(count > 0 and can_archive)
        self.bulk_count_label.setText(f"{count} selected")

    def _clear_selection(self) -> None:
        self.data_table.clear_selection()
        self._selected_ids = []
        self._update_bulk_bar()

    @in_background("Đang lưu trữ…", done="Đã lưu trữ")
    def _bulk_archive(self) -> None:
        if not self._selected_ids:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("You must be in WRITE mode to archive teachers.", "warning")
            return
        reply = QMessageBox.question(
            self, "Confirm Archive",
            f"Archive {len(self._selected_ids)} teachers?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                for tid in self._selected_ids:
                    yield lambda: self._teacher_service.delete_teacher(tid)
                self._clear_selection()
                show_change(self, self.refresh)
                self.teacher_changed.emit()
            except Exception as e:
                logger.exception("Bulk archive failed")
                if not shown_by_main_window(e):
                    QMessageBox.critical(self, "Error", "Failed to archive teachers.")
                    if server_mode():
                        # Those before the refused one are archived.
                        show_change(self, self.refresh)

    def _on_row_double_clicked(self, row: int) -> None:
        data_index = self.data_table.data_index_for_visible_row(row)
        if 0 <= data_index < len(self._filtered):
            self.teacher_selected.emit(self._filtered[data_index].id)

    def _on_context_menu(self, pos, row: int) -> None:
        data_index = self.data_table.data_index_for_visible_row(row)
        if data_index < 0 or data_index >= len(self._filtered):
            return
        teacher = self._filtered[data_index]
        menu = QMenu(self)
        add_row_actions(menu, [
            RowAction("View Teacher", lambda: self.teacher_selected.emit(teacher.id), main=True),
        ])

        if teacher.deleted_at is not None:
            restore_action = QAction("Restore Teacher", self)
            restrict(restore_action, "TeacherService.restore_teacher")
            restore_action.triggered.connect(lambda: self._restore_teacher(teacher.id))
            menu.addAction(restore_action)
        else:
            edit_action = QAction("Edit Teacher", self)
            restrict(edit_action, "TeacherService.update_teacher")
            edit_action.triggered.connect(lambda: self._edit_teacher(teacher.id))
            menu.addAction(edit_action)

            menu.addSeparator()
            archive_action = QAction("Archive Teacher", self)
            restrict(archive_action, "TeacherService.delete_teacher")
            archive_action.triggered.connect(lambda: self._archive_teacher(teacher.id))
            menu.addAction(archive_action)

        menu.exec(pos)

    @in_background("Đang khôi phục…", done="Đã khôi phục")
    def _restore_teacher(self, teacher_id: int) -> None:
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify(
                "You must be in WRITE mode to restore a teacher.", "warning"
            )
            return
        reply = QMessageBox.question(
            self,
            "Confirm Restore",
            "Restore this teacher? The teacher will return to the current teacher list.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            yield lambda: self._teacher_service.restore_teacher(teacher_id)
            show_change(self, self.refresh)
            self.teacher_changed.emit()
            self._notification_service.notify("Teacher restored successfully.", "success")
        except Exception as exc:
            logger.exception("Restore teacher failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Error", "Failed to restore teacher.")

    @in_background()
    def _edit_teacher(self, teacher_id: int) -> None:
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("You must be in WRITE mode to edit.", "warning")
            return
        dialog = yield opening(
            lambda: TeacherFormDialog(self._teacher_service, teacher_id=teacher_id, parent=self),
            lambda: at_once(Read(self._teacher_service, "get_teacher", teacher_id)),
            title="Edit Teacher", size=(450, 480),
        )
        if dialog.exec() == TeacherFormDialog.DialogCode.Accepted:
            show_change(self, self.refresh)
            self.teacher_changed.emit()

    @in_background("Đang lưu trữ…", done="Đã lưu trữ")
    def _archive_teacher(self, teacher_id: int) -> None:
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("You must be in WRITE mode to archive.", "warning")
            return
        reply = QMessageBox.question(
            self, "Confirm Archive",
            "Archive this teacher?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                yield lambda: self._teacher_service.delete_teacher(teacher_id)
                show_change(self, self.refresh)
                self.teacher_changed.emit()
            except Exception as e:
                logger.exception("Archive failed")
                if not shown_by_main_window(e):
                    QMessageBox.critical(self, "Error", "Failed to archive teacher.")

    def show_add_dialog(self) -> None:
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("You must be in WRITE mode to add a teacher.", "warning")
            return
        dialog = TeacherFormDialog(self._teacher_service, parent=self)
        if dialog.exec() == TeacherFormDialog.DialogCode.Accepted:
            show_change(self, self.refresh)
            self.teacher_changed.emit()

    def set_write_enabled(self, enabled: bool) -> None:
        self.add_btn.setEnabled(enabled and self._status_filter != "ARCHIVED")
        restrict(self.add_btn, "TeacherService.create_teacher")
        self.bulk_archive_btn.setEnabled(enabled and self._status_filter != "ARCHIVED")
        restrict(self.bulk_archive_btn, "TeacherService.delete_teacher")
