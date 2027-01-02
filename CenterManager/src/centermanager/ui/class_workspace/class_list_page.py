# -*- coding: utf-8 -*-
"""
ClassListPage - list of classes with search, filter, CRUD.
Now with collaboration support.
"""
import logging
from typing import Optional, List

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QMessageBox, QMenu
)
from PySide6.QtGui import QAction

from centermanager.core.data_areas import DataArea
from centermanager.models.class_ import Class
from centermanager.services.class_service import ClassService
from centermanager.services.class_timeline_service import ClassTimelineService
from centermanager.services.teacher_assignment_service import TeacherAssignmentService
from centermanager.ui.design_system.foundation import Button, ButtonVariant, Toolbar
from centermanager.ui.design_system.page import HeadBar
from centermanager.ui.page_loading import Read, at_once, refresh_page, show_change
from centermanager.ui.shared.row_actions import RowAction, add_row_actions
from centermanager.ui.shared import (
    BulkActionBar, DataTable, LoadingWidget, SearchToolbar
)
from centermanager.ui.class_workspace.class_form_dialog import ClassFormDialog
from centermanager.ui.class_workspace.contract_alerts import alert_text
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.notification import NotificationService
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.save_errors import save_error_text
from centermanager.ui.words import dates_text, money_text, state_text
from centermanager.ui.remote_errors import shown_by_main_window


logger = logging.getLogger(__name__)

MAX_NAMES_IN_QUESTION = 10
_STATUS_FILTERS = {state_text(state): state for state in ("ACTIVE", "INACTIVE", "ARCHIVED")}


class ClassListPage(QWidget):
    SHOWN_AREAS = frozenset({
        DataArea.CLASSES, DataArea.ENROLLMENTS, DataArea.SESSIONS, DataArea.STUDENTS,
        DataArea.TEACHERS,
    })

    class_selected = Signal(int)

    def __init__(
        self,
        class_service: ClassService,
        assignment_service: TeacherAssignmentService,
        timeline_service: ClassTimelineService,
        collaboration_manager: CollaborationManager,
        notification_service: NotificationService,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._class_service = class_service
        self._assignment_service = assignment_service
        self._timeline_service = timeline_service
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._classes: List[Class] = []
        self._filtered: List[Class] = []
        self._alerts: dict = {}  # contracts that end soon or have ended, by class
        self._sort_key: Optional[str] = "name"
        self._sort_asc: bool = True
        self._selected_ids: List[int] = []

        self._setup_ui()
        if not server_mode():  # There the page reads its data when it is opened.
            self.refresh()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.head_bar = HeadBar()
        self.add_btn = self.head_bar.add(Button("Thêm lớp"))
        self.add_btn.clicked.connect(self.show_add_dialog)
        self.refresh_action = self.head_bar.more.add("Tải lại", lambda: refresh_page(self))

        toolbar = Toolbar(self)
        self.search_bar = SearchToolbar(
            placeholder="Tìm theo tên lớp, khóa học, giáo viên…",
            filters=[
                {"key": "status", "label": "Tình trạng", "all": "Mọi tình trạng",
                 "options": list(_STATUS_FILTERS)},
            ],
            parent=toolbar,
        )
        self.search_bar.search_changed.connect(self._on_search)
        self.search_bar.filters_changed.connect(self._on_status_filters_changed)
        status_control = self.search_bar.filter_controls["status"]
        self.status_filter = status_control  # compatibility alias
        previous = status_control.blockSignals(True)
        self.search_bar.set_filter_value("status", state_text("ACTIVE"))
        status_control.blockSignals(previous)
        toolbar.add_widget(self.search_bar, align="start")

        self.bulk_bar = BulkActionBar(toolbar)
        self.bulk_archive_btn = self.bulk_bar.add_action(
            "archive",
            "Lưu trữ lớp đã chọn",
            self._bulk_archive,
            variant=ButtonVariant.DANGER,
        )
        self.bulk_bar.clear_requested.connect(self._clear_selection)
        self.bulk_count_label = self.bulk_bar.count_label
        self.bulk_clear_btn = self.bulk_bar.clear_button
        toolbar.add_widget(self.bulk_bar, align="end")
        layout.addWidget(toolbar)

        # Data Table
        columns = [
            {"key": "name", "label": "Lớp", "sortable": True, "strong": True},
            {"key": "course", "label": "Khóa học", "sortable": True},
            {"key": "teacher_names", "label": "Giáo viên", "sortable": False},
            {"key": "student_count", "label": "Sĩ số", "sortable": False, "align": "right"},
            {"key": "contracts", "label": "Hợp đồng", "sortable": False},
            {"key": "status", "label": "Tình trạng", "sortable": True},
            {"key": "schedule", "label": "Thời gian", "sortable": False},
        ]
        self.data_table = DataTable(
            columns,
            page_size=20,
            empty_title="Không có lớp nào",
            empty_message="Thử đổi từ tìm hoặc bộ lọc.",
        )
        self.data_table.sort_requested.connect(self._on_sort)
        self.data_table.selection_changed.connect(self._on_selection_changed)
        self.data_table.row_double_clicked.connect(self._on_row_double_clicked)
        self.data_table.context_menu_requested.connect(self._on_context_menu)
        layout.addWidget(self.data_table)

        self.loading = LoadingWidget()
        self.loading.setVisible(False)
        layout.addWidget(self.loading)

    @staticmethod
    def _ids_in_use(classes) -> List[int]:
        return [item.id for item in classes if item.deleted_at is None]

    def page_reads(self):
        classes, = yield [Read(self._class_service, "list_classes", include_archived=True)]
        if classes is not None:
            yield [Read(
                self._class_service, "get_contract_alerts", self._ids_in_use(classes)
            )]

    def refresh(self) -> None:
        self.loading.setVisible(True)
        try:
            self._classes = self._class_service.list_classes(include_archived=True)
            self._alerts = self._class_service.get_contract_alerts(
                self._ids_in_use(self._classes)
            )
            self._apply_filters_and_sort()
        except Exception as e:
            logger.exception("Failed to refresh class list")
            if not shown_by_main_window(e):
                QMessageBox.critical(self, "Chưa tải được", "Chưa tải được danh sách lớp.")
        finally:
            self.loading.setVisible(False)

    def _apply_filters_and_sort(self) -> None:
        filtered = self._filter_classes(self.search_bar.text())
        if self._sort_key:
            filtered.sort(
                key=lambda c: (getattr(c, self._sort_key, "") or "").casefold()
                if isinstance(getattr(c, self._sort_key, ""), str)
                else getattr(c, self._sort_key, ""),
                reverse=not self._sort_asc,
            )
        self._filtered = filtered
        self._populate_table()

    def _filter_classes(self, text: str) -> List[Class]:
        status_label = self.search_bar.filters().get("status", "")
        status = _STATUS_FILTERS.get(status_label, "ALL")
        normalized = text.strip().casefold()

        if status == "ARCHIVED":
            filtered = [
                class_obj for class_obj in self._classes
                if class_obj.deleted_at is not None
            ]
        else:
            filtered = [
                class_obj
                for class_obj in self._classes
                if (
                    (status == "ALL" or (class_obj.status or "ACTIVE") == status)
                    and (status == "ALL" or class_obj.deleted_at is None)
                )
            ]
        if not normalized:
            return filtered

        result = []
        for class_obj in filtered:
            teacher_names = " ".join(
                teacher.full_name
                for teacher in (class_obj.teachers or [])
                if getattr(teacher, "full_name", None)
            )
            haystacks = (
                class_obj.name or "",
                class_obj.course or "",
                teacher_names,
            )
            if any(normalized in value.casefold() for value in haystacks):
                result.append(class_obj)
        return result

    def _populate_table(self) -> None:
        data = []
        for c in self._filtered:
            teacher_names = ", ".join([t.full_name for t in c.teachers]) if c.teachers else "—"
            state = "ARCHIVED" if c.deleted_at is not None else (c.status or "ACTIVE")
            alerts = self._alerts.get(c.id)
            data.append({
                "name": c.name,
                "course": c.course or "—",
                "teacher_names": teacher_names,
                "student_count": str(c.student_count),
                "contracts": alert_text(alerts) or "—",
                "status": state_text(state),
                "schedule": dates_text(c.start_date, c.end_date),
                "_tones": {
                    "status": "state_success" if state == "ACTIVE" else "text_secondary",
                    **({"contracts": "state_warning"} if alerts else {}),
                },
                "_id": c.id,
            })
        self.data_table.set_data(data, len(data))

    def _on_search(self, text: str) -> None:
        self._apply_filters_and_sort()

    def _on_status_filters_changed(self, _filters) -> None:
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
        self.bulk_bar.set_selection_count(count)

    def _clear_selection(self) -> None:
        self.data_table.clear_selection()
        self._selected_ids = []
        self._update_bulk_bar()

    def _selected_names(self) -> str:
        """The selected classes, one per line, for the question before archiving them."""
        names = {class_obj.id: class_obj.name for class_obj in self._classes}
        lines = [f"- {names[class_id]}" for class_id in self._selected_ids[:MAX_NAMES_IN_QUESTION]]
        others = len(self._selected_ids) - len(lines)
        if others:
            lines.append(f"và {others} lớp khác")
        return "\n".join(lines)

    @in_background("Đang lưu trữ…", done="Đã lưu trữ")
    def _bulk_archive(self) -> None:
        if not self._selected_ids:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("Bấm “Bắt đầu sửa” trước khi lưu trữ lớp.", "warning")
            return
        try:
            summaries = yield lambda: [
                self._class_service.preview_archive_class(cid)
                for cid in self._selected_ids
            ]
        except Exception as exc:
            logger.exception("Bulk archive impact preview failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Chưa lưu trữ", "Chưa kiểm được ảnh hưởng của mọi lớp đã chọn nên chưa lưu trữ lớp nào.")
            return
        active_count = sum(item["active_enrollments"] for item in summaries)
        session_count = sum(item["sessions"] for item in summaries)
        from decimal import Decimal
        debt_before = sum(Decimal(item["outstanding_before"]) for item in summaries)
        debt_after = sum(Decimal(item["outstanding_after"]) for item in summaries)
        owed_before = sum(Decimal(item["owed_before"]) for item in summaries)
        owed_after = sum(Decimal(item["owed_after"]) for item in summaries)
        credit_before = sum(Decimal(item["credit_before"]) for item in summaries)
        credit_after = sum(Decimal(item["credit_after"]) for item in summaries)
        reply = QMessageBox.question(
            self, "Lưu trữ lớp",
            f"Lưu trữ {len(self._selected_ids)} lớp?\n"
            f"{self._selected_names()}\n\n"
            f"Học sinh đang học sẽ nghỉ lớp: {active_count}\n"
            f"Buổi học được giữ lại, chỉ xem: {session_count}\n"
            f"Còn nợ trước/sau: {money_text(owed_before, exact=True)} / {money_text(owed_after, exact=True)}\n"
            f"Trả trước trước/sau: {money_text(credit_before, exact=True)} / {money_text(credit_after, exact=True)}\n"
            f"Số dư trước/sau: {money_text(debt_before, exact=True)} / {money_text(debt_after, exact=True)}\n"
            f"Chênh lệch: {money_text(debt_after - debt_before, exact=True)}\n\n"
            "Học sinh đang học sẽ được cho nghỉ; học phí còn nợ vẫn phải thu. "
            "Muốn sửa ghi danh thì khôi phục từng lớp trước.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                for cid, impact in zip(self._selected_ids, summaries):
                    yield lambda: self._class_service.archive_class(
                        cid, expected_finance_impact={
                            key: impact[key]
                            for key in (
                                "outstanding_before", "outstanding_after",
                                "outstanding_change", "owed_before", "owed_after",
                                "credit_before", "credit_after", "enrollment_finance_changes",
                            )
                        },
                    )
                self._clear_selection()
                show_change(self, self.refresh)
            except Exception as e:
                logger.exception("Bulk archive failed")
                if not shown_by_main_window(e):
                    QMessageBox.critical(
                        self, "Chưa lưu được", save_error_text(e, "Chưa lưu trữ được lớp.")
                    )

    def _on_row_double_clicked(self, row: int) -> None:
        data_index = self.data_table.data_index_for_visible_row(row)
        if data_index < 0 or data_index >= len(self._filtered):
            return
        class_obj = self._filtered[data_index]
        # Archived classes have a dedicated historical READ-only detail projection.
        self.class_selected.emit(class_obj.id)

    def _on_context_menu(self, pos, row: int) -> None:
        data_index = self.data_table.data_index_for_visible_row(row)
        if data_index < 0 or data_index >= len(self._filtered):
            return
        class_obj = self._filtered[data_index]
        menu = QMenu(self)
        add_row_actions(menu, [
            RowAction("Xem lớp", lambda: self.class_selected.emit(class_obj.id), main=True),
        ])

        if class_obj.deleted_at is None:
            edit_action = QAction("Sửa lớp", self)
            restrict(edit_action, "ClassService.update_class")
            edit_action.triggered.connect(lambda: self._edit_class(class_obj.id))
            menu.addAction(edit_action)

        menu.addSeparator()
        if class_obj.deleted_at is not None:
            restore_action = QAction("Khôi phục lớp", self)
            restrict(restore_action, "ClassService.restore_class")
            restore_action.triggered.connect(lambda: self._restore_class(class_obj.id))
            menu.addAction(restore_action)
        else:
            archive_action = QAction("Lưu trữ lớp", self)
            restrict(
                archive_action,
                "ClassService.preview_archive_class",
                "ClassService.archive_class",
            )
            archive_action.triggered.connect(lambda: self._archive_class(class_obj.id))
            menu.addAction(archive_action)

        menu.exec(pos)

    @in_background()
    def _edit_class(self, class_id: int) -> None:
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("Bấm “Bắt đầu sửa” trước khi sửa lớp.", "warning")
            return
        dialog = yield opening(
            lambda: ClassFormDialog(self._class_service, class_id=class_id, parent=self),
            lambda: at_once(Read(self._class_service, "get_class", class_id)),
            title="Sửa lớp", size=(560, 620),
        )
        if dialog.exec() == ClassFormDialog.DialogCode.Accepted:
            show_change(self, self.refresh)

    @in_background("Đang lưu trữ…", done="Đã lưu trữ")
    def _archive_class(self, class_id: int) -> None:
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("Bấm “Bắt đầu sửa” trước khi lưu trữ lớp.", "warning")
            return
        try:
            impact = yield lambda: self._class_service.preview_archive_class(class_id)
        except Exception as exc:
            logger.exception("Archive impact preview failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Chưa lưu trữ", "Chưa kiểm được ảnh hưởng nên chưa lưu trữ lớp.")
            return
        from decimal import Decimal
        finance_changes = impact["enrollment_finance_changes"]
        changed_rows = [
            row for row in finance_changes if row["before"] != row["after"]
        ]
        credit_rows = [
            row for row in finance_changes if Decimal(row["credit_after"]) > 0
        ]
        owed_rows = [
            row for row in finance_changes if Decimal(row["owed_after"]) > 0
        ]
        detail_lines = [
            f"{row['student_name']} (#{row['enrollment_id']}): "
            f"nợ {money_text(row['owed_after'], exact=True)}; trả trước {money_text(row['credit_after'], exact=True)}"
            for row in owed_rows + credit_rows
        ]
        others = len(detail_lines) - MAX_NAMES_IN_QUESTION
        if others > 0:  # A box does not scroll; its buttons must stay on the screen.
            detail_lines[MAX_NAMES_IN_QUESTION:] = [f"và {others} học sinh khác"]
        class_obj = next(item for item in self._classes if item.id == class_id)
        course = f" ({class_obj.course})" if class_obj.course else ""
        finance_message = (
            f"Còn nợ trước/sau: {money_text(impact['owed_before'], exact=True)} / {money_text(impact['owed_after'], exact=True)}\n"
            f"Trả trước trước/sau: {money_text(impact['credit_before'], exact=True)} / {money_text(impact['credit_after'], exact=True)}\n"
            f"Số dư trước/sau: {money_text(impact['outstanding_before'], exact=True)} / {money_text(impact['outstanding_after'], exact=True)}\n"
            f"Chênh lệch: {money_text(impact['outstanding_change'], exact=True)}\n"
            f"Số em đổi số dư: {len(changed_rows)}\n"
            f"Còn nợ: {len(owed_rows)} em; trả trước: {len(credit_rows)} em\n"
            + ("\n".join(detail_lines) if detail_lines else "Không em nào còn nợ hay trả trước")
            + "\n\n"
            + "Các số này tính theo quy tắc học phí đang dùng. "
            "Hãy kiểm tra trước khi đồng ý.\n\n"
        )
        reply = QMessageBox.question(
            self, "Lưu trữ lớp",
            f"Lưu trữ lớp này?\n- {class_obj.name}{course}\n\n" +
            finance_message +
            "Lớp đã lưu trữ chỉ xem được cho tới khi khôi phục. "
            "Học sinh đang học sẽ được cho nghỉ. "
            "Học phí còn nợ vẫn phải thu.\n\n"
            f"Học sinh đang học: {impact['active_enrollments']}\n"
            f"Giáo viên được phân công: {impact['teacher_assignments']}\n"
            f"Buổi học: {impact['sessions']}\n\n"
            "Vẫn lưu trữ lớp này?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                yield lambda: self._class_service.archive_class(
                    class_id, expected_finance_impact={
                        key: impact[key]
                        for key in (
                            'outstanding_before', 'outstanding_after',
                            'outstanding_change', 'owed_before', 'owed_after',
                            'credit_before', 'credit_after', 'enrollment_finance_changes',
                        )
                    },
                )
                show_change(self, self.refresh)
            except Exception as e:
                logger.exception("Archive failed")
                if not shown_by_main_window(e):
                    QMessageBox.critical(
                        self, "Chưa lưu được", save_error_text(e, "Chưa lưu trữ được lớp.")
                    )

    @in_background("Đang khôi phục…", done="Đã khôi phục")
    def _restore_class(self, class_id: int) -> None:
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify(
                "Bấm “Bắt đầu sửa” trước khi khôi phục lớp.", "warning"
            )
            return
        reply = QMessageBox.question(
            self,
            "Khôi phục lớp",
            "Khôi phục lớp đã lưu trữ này?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                yield lambda: self._class_service.restore_class(class_id)
                show_change(self, self.refresh)
            except Exception as exc:
                logger.exception("Restore failed")
                if not shown_by_main_window(exc):
                    QMessageBox.critical(
                        self, "Chưa lưu được", save_error_text(exc, "Chưa khôi phục được lớp.")
                    )

    def show_add_dialog(self) -> None:
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("Bấm “Bắt đầu sửa” trước khi thêm lớp.", "warning")
            return
        dialog = ClassFormDialog(self._class_service, parent=self)
        if dialog.exec() == ClassFormDialog.DialogCode.Accepted:
            show_change(self, self.refresh)

    def set_write_enabled(self, enabled: bool) -> None:
        self.add_btn.setEnabled(enabled)
        restrict(self.add_btn, "ClassService.create_class")
        self.bulk_archive_btn.setEnabled(enabled)
        restrict(
            self.bulk_archive_btn,
            "ClassService.preview_archive_class",
            "ClassService.archive_class",
        )