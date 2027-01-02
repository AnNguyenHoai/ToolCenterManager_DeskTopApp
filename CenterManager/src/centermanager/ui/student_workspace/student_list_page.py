# -*- coding: utf-8 -*-
"""StudentListPage - the students with their classes, sessions left and tuition."""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDialog, QMenu, QStackedWidget, QVBoxLayout, QWidget

from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.current_user import get_current_user
from centermanager.core.data_areas import DataArea
from centermanager.dto.student_filter_dto import StudentFilter
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.context import PlatformContext
from centermanager.services.assessment_service import AssessmentService
from centermanager.services.authorization_service import AuthorizationService
from centermanager.services.parent_service import ParentService
from centermanager.services.student_export_service import StudentExportService
from centermanager.services.student_import_service import StudentImportService
from centermanager.services.student_overview_service import StudentOverviewService
from centermanager.services.student_service import StudentService
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.design_system.feedback import ConfirmationDialog, FeedbackController
from centermanager.ui.design_system.form_detail import EditStateBanner
from centermanager.ui.design_system.foundation import Button, ButtonVariant, Toolbar
from centermanager.ui.design_system.page import HeadBar, MoreButton
from centermanager.ui.design_system.state_patterns import EmptySearchState
from centermanager.ui.edit_access import holds, restrict, server_mode
from centermanager.ui.file_transfer import FileTransfer
from centermanager.ui.page_loading import Read, at_once, load_rows, refresh_page, show_change
from centermanager.ui.shared import BulkActionBar, DataTable, SearchToolbar
from centermanager.ui.shared.row_actions import RowAction, add_row_actions
from centermanager.ui.students.student_filter_dialog import StudentFilterDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from centermanager.ui.students.student_import_dialog import StudentImportDialog
from centermanager.ui.words import amount_text, money_text, state_text
from centermanager.ui.workspace_base import WorkspaceBase

logger = logging.getLogger(__name__)

STUDENT_EXPORT_METHOD = "StudentExportService.list_rows"
STUDENT_IMPORT_METHOD = "StudentImportService.import_rows"

_STATUS = {state_text("ACTIVE"): "ACTIVE", state_text("ARCHIVED"): "ARCHIVED"}
_MONEY = {"Còn nợ": StudentOverviewService.OWED, "Trả trước": StudentOverviewService.PREPAID}
_CONTRACT = {
    "Hết hợp đồng": StudentOverviewService.ENDED,
    "Sắp hết hợp đồng": StudentOverviewService.ENDING,
}
EXPORT_SHOWN, EXPORT_ACTIVE, EXPORT_SELECTED = range(3)
EXPORT_WORDS = (
    "Xuất các em đang lọc (Excel)", "Xuất mọi em đang học (Excel)", "Xuất các em đã chọn (CSV)",
)


def _sessions_text(classes: List[dict]) -> str:
    """The sessions left in each class, in the order of the classes."""
    parts = []
    for item in classes:
        left = item["sessions_left"]
        if left is None:
            parts.append("—")
        elif left == 0:
            parts.append("Hết hợp đồng")
        else:
            parts.append(f"Còn {left} buổi" if item["ending"] else f"{left} buổi")
    return ", ".join(parts[:1] + [part[0].lower() + part[1:] for part in parts[1:]]) or "—"


def _tuition_text(row: dict) -> str:
    """Debt and prepaid of different classes stand side by side, never as one balance."""
    parts = []
    if row["debt"]:
        parts.append(f"Nợ {amount_text(row['debt'])}")
    if row["prepaid"]:
        parts.append(f"Trả trước {amount_text(row['prepaid'])}")
    if parts:
        return " · ".join(parts)
    if row["unpriced"]:
        return "Chưa có học phí"
    return "Đã đủ" if row["classes"] else "—"


class StudentListPage(WorkspaceBase):
    """Filters, order and pages come from one read, ``list_student_page``."""

    SHOWN_AREAS = frozenset({
        DataArea.STUDENTS, DataArea.ENROLLMENTS, DataArea.CLASSES, DataArea.SESSIONS,
        DataArea.FINANCE,
    })

    student_selected = Signal(int)
    data_updated = Signal()
    filter_clicked = Signal()

    def __init__(
        self,
        student_service: StudentService,
        parent_service: ParentService,
        assessment_service: AssessmentService,
        import_service: StudentImportService,
        export_service: StudentExportService,
        platform_context: PlatformContext,
        collaboration_manager: CollaborationManager,
        notification_service,
        parent: Optional[QWidget] = None,
        feedback_controller: Optional[FeedbackController] = None,
        *,
        overview_service: StudentOverviewService,
    ):
        self._student_service = student_service
        self._parent_service = parent_service
        self._assessment_service = assessment_service
        self._overview_service = overview_service
        self._import_service = import_service
        self._export_service = export_service
        self._notification_service = notification_service

        super().__init__(
            workspace_id="student_list",
            platform_context=platform_context,
            collaboration_manager=collaboration_manager,
            parent=parent,
        )

        self._feedback = feedback_controller or FeedbackController(self)
        self._sees_money = holds(Capability.FINANCE_VIEW.value)
        self._tuition_filters = {**(_MONEY if self._sees_money else {}), **_CONTRACT}
        self._rows: List[dict] = []
        self._matching_ids: List[int] = []  # everybody found, for the export
        self._sort_key = "student_code"
        self._sort_asc = True
        self._current_page = 1
        self._page_size = 20
        self._more_filters = StudentFilter()
        self._selected_ids: List[int] = []
        self._write_enabled = False

        self._setup_ui()
        if not server_mode():  # There the page reads its data when it is opened.
            self.refresh()
        self._is_initialized = True

    def set_feedback_controller(self, controller: FeedbackController) -> None:
        """Rebind transient feedback to the application-level UI-PROD-07 host."""
        self._feedback = controller

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.head_bar = HeadBar()
        self.files_btn = self.head_bar.add(MoreButton("Nhập / Xuất file"))
        self.files_btn.setToolTip("Nhập học sinh từ Excel, xuất danh sách ra file")
        self.import_action = self.files_btn.add("Nhập từ Excel…", self.show_import_dialog)
        self.files_btn.actions_menu.addSeparator()
        self.export_actions = [
            self.files_btn.add(text, lambda scope=scope: self.export_students(scope))
            for scope, text in enumerate(EXPORT_WORDS)
        ]
        self.add_btn = self.head_bar.add(Button("Thêm học sinh"))
        self.add_btn.clicked.connect(self.show_add_dialog)
        self.refresh_action = self.head_bar.more.add("Tải lại", lambda: refresh_page(self))
        self.head_bar.more.actions_menu.addSeparator()
        self.head_bar.more.add(
            "Xếp em mới thêm lên đầu", lambda: self._on_sort("created_at", False)
        )
        self.head_bar.more.add(
            "Xếp theo trình độ", lambda: self._on_sort("current_level", True)
        )

        self.edit_state_banner = EditStateBanner("readonly", parent=self)
        layout.addWidget(self.edit_state_banner)

        toolbar = Toolbar(self)
        self.search_bar = SearchToolbar(
            placeholder="Tìm theo tên, mã, tên hoặc số điện thoại phụ huynh",
            filters=[
                {"key": "status", "label": "Tình trạng", "all": "Mọi tình trạng",
                 "options": list(_STATUS)},
                {"key": "class", "label": "Lớp", "all": "Mọi lớp", "options": []},
                {"key": "tuition", "label": "Học phí" if self._sees_money else "Hợp đồng",
                 "all": "Mọi tình trạng học phí" if self._sees_money else "Mọi hợp đồng",
                 "options": list(self._tuition_filters)},
            ],
            parent=toolbar,
        )
        self.search_bar.search_changed.connect(self._on_search_text_changed)
        self.search_bar.filters_changed.connect(self._on_filter_changed)
        # Product default: the operational list opens on students that still learn here.
        status_control = self.search_bar.filter_controls["status"]
        previous = status_control.blockSignals(True)
        self.search_bar.set_filter_value("status", state_text("ACTIVE"))
        status_control.blockSignals(previous)
        toolbar.add_widget(self.search_bar, align="start")
        self.filter_btn = self.search_bar.add_button("Lọc thêm", self.filter_clicked.emit)
        # Clearing is one read, not one for each control.
        self.search_bar.clear_btn.clicked.disconnect(self.search_bar.clear)
        self.search_bar.clear_btn.clicked.connect(self._clear_filters)

        # It takes the place of the filters, so that choosing a row moves nothing.
        self.bulk_bar = BulkActionBar(toolbar)
        self.bulk_delete_btn = self.bulk_bar.add_action(
            "delete", "Xóa các em đã chọn", self._bulk_delete, variant=ButtonVariant.DANGER
        )
        self.bulk_export_btn = self.bulk_bar.add_action(
            "export", "Xuất CSV", lambda: self.export_students(EXPORT_SELECTED),
            variant=ButtonVariant.SECONDARY,
        )
        self.bulk_bar.clear_requested.connect(self._clear_selection)
        self.bulk_count_label = self.bulk_bar.count_label
        self.bulk_clear_btn = self.bulk_bar.clear_button
        toolbar.add_widget(self.bulk_bar, align="start")
        layout.addWidget(toolbar)
        self.transfer = FileTransfer(self, title="Xuất danh sách học sinh")
        self.transfer.busy_changed.connect(lambda _busy: self._update_button_states())
        layout.addWidget(self.transfer)

        columns = [
            {"key": "full_name", "label": "Họ tên", "sortable": True, "strong": True},
            {"key": "student_code", "label": "Mã", "sortable": True},
            {"key": "classes", "label": "Lớp", "sortable": True},
            {"key": "sessions_left", "label": "Buổi còn lại", "sortable": True},
            {"key": "tuition", "label": "Học phí", "sortable": True, "align": "right"},
            {"key": "parent", "label": "Phụ huynh", "sortable": False},
        ]
        if not self._sees_money:
            columns = [column for column in columns if column["key"] != "tuition"]
        self.data_table = DataTable(
            columns,
            page_size=20,
            empty_title="Chưa có học sinh nào",
            empty_message="Bấm “Thêm học sinh” hoặc nhập từ Excel.",
        )
        self.data_table.sort_requested.connect(self._on_sort)
        self.data_table.page_requested.connect(self._on_page_requested)
        self.data_table.selection_changed.connect(self._on_selection_changed)
        self.data_table.row_double_clicked.connect(self._on_row_double_clicked)
        self.data_table.context_menu_requested.connect(self._on_context_menu)

        self.empty_search_state = EmptySearchState(
            clear_callback=self._clear_filters, parent=self,
        )
        self.list_state_stack = QStackedWidget(self)
        self.list_state_stack.addWidget(self.data_table)
        self.list_state_stack.addWidget(self.empty_search_state)
        self.list_state_stack.setCurrentWidget(self.data_table)
        layout.addWidget(self.list_state_stack, 1)

        self.loading = self.data_table.loading_state

        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(300)
        self._search_debounce.timeout.connect(self._show_first_page)

        self._update_button_states()

    def _update_button_states(self) -> None:
        self._apply_write_state(bool(self._write_enabled or self.can_write()))
        can_export = AuthorizationService.allows(get_current_user(), Capability.STUDENT_EXPORT)
        for control in (*self.export_actions, self.bulk_export_btn):
            control.setToolTip("" if can_export else "Bạn không có quyền xuất danh sách học sinh.")
            control.setEnabled(can_export)
            restrict(control, STUDENT_EXPORT_METHOD)
            if self.transfer.busy:
                control.setEnabled(False)

    def _apply_write_state(self, enabled: bool) -> None:
        self.add_btn.setEnabled(enabled)
        restrict(self.add_btn, "StudentService.create_student")
        self.bulk_delete_btn.setEnabled(enabled)
        restrict(self.bulk_delete_btn, "StudentService.delete_student")
        self.import_action.setEnabled(enabled)
        restrict(self.import_action, STUDENT_IMPORT_METHOD)

    def initialize(self) -> None:
        pass

    # ---- Reading ----

    def _page_request(self) -> dict:
        """The search, filters, order and page on the screen, as the service takes them."""
        filters = self.search_bar.filters()
        more = self._more_filters
        return dict(
            search_text=self.search_bar.text().strip(),
            status=_STATUS.get(filters["status"]),
            class_id=self.search_bar.filter_controls["class"].currentData(),
            tuition=self._tuition_filters.get(filters["tuition"]),
            enrollment_status=more.enrollment_status,
            assessment_status=more.assessment_status,
            age_min=more.age_min,
            age_max=more.age_max,
            page=self._current_page,
            per_page=self._page_size,
            sort_by=self._sort_key,
            ascending=self._sort_asc,
        )

    def page_reads(self):
        yield [Read(self._overview_service, "list_student_page", **self._page_request())]

    def refresh(self) -> None:
        """Read the page in front again, with the filters, order and page of the user."""
        self.list_state_stack.setCurrentWidget(self.data_table)
        self.data_table.set_loading(True)
        self._selected_ids = []
        self._update_bulk_bar()
        try:
            answer = self._overview_service.list_student_page(**self._page_request())
            self._rows = answer["rows"]
            self._matching_ids = answer["matching_ids"]
            self._current_page = answer["page"]
            self.head_bar.set_note(f"{answer['active_students']} em đang học")
            self._offer_classes(answer["class_names"])
            self._populate_table(answer["total"])
        except Exception as exc:
            logger.exception("Failed to refresh student list")
            self.data_table.set_error(
                "Chưa tải được danh sách học sinh.",
                title="Chưa tải được",
                retry_callback=lambda: refresh_page(self),
            )
            self._feedback.system_error(
                exc,
                message="Chưa tải được danh sách học sinh. Hãy thử lại.",
                retry_action_id="student-list-refresh",
                key="student-list-load",
            )
        self.data_updated.emit()
        self._update_button_states()

    def _offer_classes(self, classes) -> None:
        """The classes of the center as they are now; the chosen one stays chosen."""
        control = self.search_bar.filter_controls["class"]
        offered = [(control.itemText(at), control.itemData(at)) for at in range(1, control.count())]
        names = [(name or f"Lớp #{class_id}", class_id) for class_id, name in classes]
        if offered == names:
            return
        chosen = control.currentData(), control.currentText()
        if chosen[0] is not None and chosen[0] not in {class_id for _name, class_id in names}:
            names.append((chosen[1], chosen[0]))  # archived meanwhile, but still the filter
        previous = control.blockSignals(True)
        while control.count() > 1:
            control.removeItem(1)
        for name, class_id in names:
            control.addItem(name, class_id)
        control.setCurrentIndex(max(0, control.findData(chosen[0])) if chosen[0] is not None else 0)
        control.blockSignals(previous)

    def _populate_table(self, total: int) -> None:
        data = []
        for row in self._rows:
            ending = any(item["ending"] for item in row["classes"])
            archived = row["status"] == "ARCHIVED"
            data.append({
                "_id": row["student_id"],
                "full_name": row["full_name"],
                "student_code": row["student_code"],
                "classes": ", ".join(item["name"] for item in row["classes"]) or "—",
                "sessions_left": state_text("ARCHIVED") if archived and not row["classes"]
                else _sessions_text(row["classes"]),
                "tuition": _tuition_text(row),
                "parent": row["parent_phone"] or row["parent_name"] or "—",
                "_tones": {
                    **({"sessions_left": "state_warning"} if ending else {}),
                    **({"tuition": "state_danger"} if row["debt"] else {}),
                    **({"full_name": "text_secondary"} if archived else {}),
                },
                "_tips": {
                    "full_name": self._name_tip(row),
                    "parent": " · ".join(filter(None, (row["parent_name"], row["parent_phone"]))),
                },
            })
        self.data_table.set_server_data(
            data, total, page=self._current_page, page_size=self._page_size,
        )
        if data or not self._is_filtered():
            self.list_state_stack.setCurrentWidget(self.data_table)
            return
        query = self.search_bar.text().strip()
        self.empty_search_state.title_label.setText("Không tìm thấy em nào")
        self.empty_search_state.message_label.setText(
            f"Không có em nào khớp “{query}”. Thử từ khác hoặc xóa bộ lọc."
            if query else "Không có em nào khớp bộ lọc đang chọn."
        )
        self.empty_search_state.message_label.show()
        self.list_state_stack.setCurrentWidget(self.empty_search_state)

    @staticmethod
    def _name_tip(row: dict) -> str:
        parts = [row["full_name"], state_text(row["status"] or "ACTIVE")]
        if row["current_level"]:
            parts.append(f"Trình độ: {row['current_level']}")
        if row["created_at"]:
            parts.append(f"Thêm ngày {row['created_at']:%d/%m/%Y}")
        return "\n".join(parts)

    def _is_filtered(self) -> bool:
        return bool(
            self.search_bar.text().strip() or any(self.search_bar.filters().values())
            or self._more_filters != StudentFilter()
        )

    # ---- Search, filters, order and pages ----

    def _show_first_page(self) -> None:
        self._search_debounce.stop()
        self._current_page = 1
        load_rows(self, self.refresh, self.data_table)

    def _on_search_text_changed(self, _text: str) -> None:
        self._search_debounce.start()

    def _on_filter_changed(self, _filters: Dict[str, str]) -> None:
        self._show_first_page()

    def _set_more_filters(self, chosen: StudentFilter) -> None:
        self._more_filters = chosen
        count = sum((
            chosen.age_min is not None or chosen.age_max is not None,
            chosen.enrollment_status is not None, chosen.assessment_status is not None,
        ))
        self.filter_btn.setText(f"Lọc thêm ({count})" if count else "Lọc thêm")

    def _clear_filters(self) -> None:
        """Everything at once, so that it is one read."""
        widgets = [self.search_bar.search_input, *self.search_bar.filter_controls.values()]
        previous = [widget.blockSignals(True) for widget in widgets]
        try:
            self.search_bar.search_input.clear()
            for combo in self.search_bar.filter_controls.values():
                combo.setCurrentIndex(0)
        finally:
            for widget, blocked in zip(widgets, previous):
                widget.blockSignals(blocked)
        self._set_more_filters(StudentFilter())
        self._show_first_page()

    def _on_sort(self, key: str, ascending: bool) -> None:
        self._sort_key = key
        self._sort_asc = ascending
        self._show_first_page()

    def _on_page_requested(self, page: int, page_size: int) -> None:
        self._current_page = page
        self._page_size = page_size
        load_rows(self, self.refresh, self.data_table)

    def show_filter_dialog(self) -> None:
        dialog = StudentFilterDialog(self._more_filters, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._set_more_filters(dialog.get_filter())
            self._show_first_page()

    # ---- Chosen rows ----

    def _id_of_row(self, row: int) -> Optional[int]:
        at = self.data_table.data_index_for_visible_row(row)
        return self._rows[at]["student_id"] if 0 <= at < len(self._rows) else None

    def _on_selection_changed(self, indices: List[int]) -> None:
        chosen = (self._id_of_row(row) for row in indices)
        self._selected_ids = [student_id for student_id in chosen if student_id is not None]
        self._update_bulk_bar()

    def _update_bulk_bar(self) -> None:
        self.bulk_bar.set_selection_count(len(self._selected_ids))
        self.search_bar.setVisible(not self._selected_ids)

    def _clear_selection(self) -> None:
        self.data_table.clear_selection()
        self._selected_ids = []
        self._update_bulk_bar()

    def _require_write_action(self, action: str) -> bool:
        if self._collaboration_manager.ensure_write():
            return True
        self._feedback.warning(
            f"Bấm “Bắt đầu sửa” trước khi {action}.",
            title="Đang ở chế độ chỉ xem",
            key="student-write-required",
        )
        return False

    def _confirm(self, title: str, message: str, confirm_text: str, *, dangerous: bool) -> bool:
        dialog = ConfirmationDialog(
            title,
            message,
            confirm_text=confirm_text,
            dangerous=dangerous,
            parent=self,
        )
        return dialog.exec() == QDialog.DialogCode.Accepted

    @in_background("Đang xóa…")
    def _bulk_delete(self) -> None:
        if not self._selected_ids or not self._require_write_action("xóa học sinh"):
            return
        count = len(self._selected_ids)
        if not self._confirm(
            "Xóa học sinh",
            f"Xóa {count} em đã chọn? Hồ sơ của các em sẽ không còn trong danh sách.",
            "Xóa học sinh",
            dangerous=True,
        ):
            return
        operation_id = "student-bulk-delete"
        if not self._feedback.begin_operation(operation_id, "Đang xóa…"):
            return
        try:
            for student_id in list(self._selected_ids):
                yield lambda: self._student_service.delete_student(student_id)
            self._clear_selection()
            show_change(self, self.refresh)
            self._feedback.finish_operation(operation_id)
            self._feedback.deleted(message=f"Đã xóa {count} em", key="student-delete")
        except Exception as exc:
            self._feedback.finish_operation(operation_id)
            logger.exception("Bulk delete failed")
            self._feedback.system_error(
                exc,
                message="Chưa xóa được các em đã chọn.",
                key="student-delete",
            )

    def _on_row_double_clicked(self, row: int) -> None:
        student_id = self._id_of_row(row)
        if student_id is not None:
            self.student_selected.emit(student_id)

    def _on_context_menu(self, pos, row: int) -> None:
        student_id = self._id_of_row(row)
        if student_id is None:
            return
        status = self._rows[self.data_table.data_index_for_visible_row(row)]["status"]
        menu = QMenu(self)
        add_row_actions(menu, [
            RowAction("Xem hồ sơ", lambda: self.student_selected.emit(student_id), main=True)
        ])

        can_write = self._write_enabled or self.can_write()

        def offer(text: str, method: str, callback) -> None:
            action = QAction(text, self)
            action.setEnabled(can_write)
            restrict(action, f"StudentService.{method}")
            action.triggered.connect(lambda: callback(student_id))
            menu.addAction(action)

        offer("Sửa hồ sơ", "update_student", self._edit_student)
        menu.addSeparator()
        if status == "ARCHIVED":
            offer("Cho học lại", "activate_student", self._activate_student)
        else:
            offer("Lưu trữ học sinh", "archive_student", self._archive_student)
        menu.addSeparator()
        offer("Xóa học sinh", "delete_student", self._delete_student)
        menu.exec(pos)

    @in_background("Đang lưu trữ…")
    def _archive_student(self, student_id: int) -> None:
        if not self._require_write_action("lưu trữ học sinh"):
            return
        try:
            preview = yield lambda: self._student_service.preview_archive_student(student_id)
        except Exception as exc:
            logger.exception("Archive preview failed")
            self._feedback.system_error(exc, message="Chưa lưu trữ được học sinh.", key="student-lifecycle")
            return
        frozen = [item["class_name"] for item in preview["enrollments"] if item["open_freeze"]]
        if frozen:
            self._feedback.warning(
                f"Học sinh đang bảo lưu ở lớp: {', '.join(frozen)}. "
                "Hãy kết thúc bảo lưu trước khi lưu trữ.",
                title="Chưa lưu trữ được học sinh",
                key="student-lifecycle",
            )
            return
        if not self._confirm(
            "Lưu trữ học sinh", self._archive_question(preview), "Lưu trữ", dangerous=False
        ):
            return
        try:
            yield lambda: self._student_service.archive_student(student_id)
            show_change(self, self.refresh)
            self._feedback.success("Đã lưu trữ học sinh", key="student-lifecycle")
        except Exception as exc:
            logger.exception("Archive failed")
            self._feedback.system_error(exc, message="Chưa lưu trữ được học sinh.", key="student-lifecycle")

    @staticmethod
    def _archive_question(preview: dict) -> str:
        lines = [f"Lưu trữ học sinh {preview['student_name']}? Học sinh sẽ không còn trong danh sách mặc định."]
        if preview["enrollments"]:
            lines.append("\nCác ghi danh sau sẽ kết thúc từ hôm nay:")
            for item in preview["enrollments"]:
                balance = item["balance"]
                if not preview["amounts_visible"]:
                    amount = ""
                elif balance is None:
                    amount = ": chưa xác định được số dư"
                elif balance > 0:
                    amount = f": còn nợ {money_text(balance)}"
                elif balance < 0:
                    amount = f": còn dư {money_text(-balance)}"
                else:
                    amount = ": không nợ, không dư"
                lines.append(f"• {item['class_name']}{amount}")
            lines.append("Số nợ và số dư cũ được giữ nguyên.")
        lines.append("\nCho học lại sau này không tự mở lại ghi danh.")
        return "\n".join(lines)

    @in_background("Đang mở lại hồ sơ…")
    def _activate_student(self, student_id: int) -> None:
        if not self._require_write_action("cho học lại"):
            return
        if not self._confirm(
            "Cho học lại",
            "Cho em này học lại? Các ghi danh đã kết thúc không tự mở lại; "
            "nếu học tiếp, hãy khôi phục hoặc ghi danh lại ở từng lớp.",
            "Cho học lại",
            dangerous=False,
        ):
            return
        try:
            yield lambda: self._student_service.activate_student(student_id)
            show_change(self, self.refresh)
            self._feedback.success("Đã cho học lại", key="student-lifecycle")
        except Exception as exc:
            logger.exception("Activate failed")
            self._feedback.system_error(exc, message="Chưa cho học lại được.", key="student-lifecycle")

    @in_background()
    def _edit_student(self, student_id: int) -> None:
        if not self._require_write_action("sửa hồ sơ"):
            return
        dialog = yield opening(
            lambda: StudentFormDialog(
                self._student_service,
                student_id=student_id,
                parent=self,
                feedback_controller=self._feedback,
            ),
            lambda: at_once(Read(self._student_service, "get_student", student_id)),
            title="Sửa hồ sơ học sinh", size=(640, 620),
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            show_change(self, self.refresh)

    def _name_of(self, student_id: int) -> str:
        return next(
            (row["full_name"] for row in self._rows if row["student_id"] == student_id), "em này"
        )

    @in_background("Đang xóa…")
    def _delete_student(self, student_id: int) -> None:
        if not self._require_write_action("xóa học sinh"):
            return
        if not self._confirm(
            "Xóa học sinh",
            f"Xóa hồ sơ {self._name_of(student_id)}?",
            "Xóa học sinh",
            dangerous=True,
        ):
            return
        operation_id = f"student-delete-{student_id}"
        if not self._feedback.begin_operation(operation_id, "Đang xóa…"):
            return
        try:
            yield lambda: self._student_service.delete_student(student_id)
            show_change(self, self.refresh)
            self._feedback.finish_operation(operation_id)
            self._feedback.deleted(message="Đã xóa học sinh", key="student-delete")
        except Exception as exc:
            self._feedback.finish_operation(operation_id)
            logger.exception("Delete failed")
            self._feedback.system_error(exc, message="Chưa xóa được học sinh.", key="student-delete")

    def show_add_dialog(self) -> None:
        if not self._require_write_action("thêm học sinh"):
            return
        dialog = StudentFormDialog(
            self._student_service,
            parent=self,
            feedback_controller=self._feedback,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            show_change(self, self.refresh)

    def show_import_dialog(self) -> None:
        if not self._require_write_action("nhập file"):
            return
        dialog = StudentImportDialog(self._import_service, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            show_change(self, self.refresh)
            if dialog.outcome_unknown:
                return
            self._feedback.success("Đã nhập xong danh sách học sinh", key="student-import")

    def export_students(self, scope: int = EXPORT_SHOWN) -> None:
        """Write a file; ``EXPORT_SHOWN`` takes everybody found, not only the page in front."""
        if scope == EXPORT_SELECTED and not self._selected_ids:
            self.transfer.show_problem("Hãy chọn ít nhất một học sinh trong danh sách trước.")
            return
        student_ids = list(self._selected_ids if scope == EXPORT_SELECTED else self._matching_ids)
        if scope == EXPORT_SHOWN and not student_ids:
            self.transfer.show_problem("Bộ lọc đang chọn không có em nào để xuất.")
            return
        if server_mode():
            selection = {"status": "ACTIVE"} if scope == EXPORT_ACTIVE else {"student_ids": student_ids}
            ending, write = (
                ("csv", self._export_service.write_csv) if scope == EXPORT_SELECTED
                else ("xlsx", self._export_service.write_excel)
            )
            self.transfer.export(
                "Xuất danh sách học sinh", f"students_{get_clock().now():%Y%m%d_%H%M%S}.{ending}",
                lambda path: write(path, **selection),
            )
            return
        operation_id = "student-export"
        if not self._feedback.begin_operation(operation_id, "Đang xuất danh sách…"):
            return
        try:
            if scope == EXPORT_ACTIVE:
                file_path = self._export_service.export_all_active()
            else:
                students = self._export_service.list_rows(student_ids=student_ids)
                export = (
                    self._export_service.export_csv if scope == EXPORT_SELECTED
                    else self._export_service.export_excel
                )
                file_path = export(students)
            self._feedback.finish_operation(operation_id)
            self._feedback.success(f"Đã xuất danh sách ra {file_path}", key="student-export")
        except Exception as exc:
            self._feedback.finish_operation(operation_id)
            logger.exception("Export failed")
            self._feedback.system_error(
                exc, message="Chưa xuất được danh sách học sinh.", key="student-export"
            )

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self.edit_state_banner.set_state("editing" if enabled else "readonly")
        self._apply_write_state(enabled)
        # Export/filter/refresh/search remain available in read-only mode.
