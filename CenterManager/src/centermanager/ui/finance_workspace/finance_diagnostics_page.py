# -*- coding: utf-8 -*-
"""Read-only, bounded evidence of the rules D01, D02 and D11 to D16 in the Finance Workspace."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QDate, QObject, QRunnable, QThreadPool, Signal
from PySide6.QtWidgets import (
    QDateEdit, QFileDialog, QLabel, QVBoxLayout, QWidget,
)

from centermanager.core.clock import get_clock
from centermanager.core.capabilities import Capability
from centermanager.core.current_user import CurrentUserContext, get_current_user
from centermanager.core.data_areas import DataArea
from centermanager.services.authorization_service import AuthorizationService
from centermanager.services.finance_diagnostics_service import FinanceDiagnosticsService
from centermanager.ui.design_system import SecondaryButton
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.flow import FlowRow
from centermanager.ui.design_system.page import HeadBar
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.finance_workspace.list_parts import choice_box
from centermanager.ui.page_loading import Read, load_rows, refresh_page
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared import DataTable, TableDensity
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.words import amount_text


_CHOOSE_TEXT = "Chọn một dòng để xem mã liên quan và cách xem lại."
_RULES = ("D01", "D02", "D11", "D12", "D13", "D14", "D15", "D16")


def _summary(total: str, counts: dict[str, str]) -> str:
    return "  ·  ".join([f"Tổng: {total}", *(f"{rule}: {counts.get(rule, '—')}" for rule in _RULES)])


class _Signals(QObject):
    finished = Signal(int, str, object, object)


class _ReadTask(QRunnable):
    """Carry only an authorization snapshot, never an ORM session, to a worker."""

    def __init__(self, generation, kind, service, principal, kwargs):
        super().__init__()
        self.generation = generation
        self.kind = kind
        self.service = service
        self.principal = principal
        self.kwargs = kwargs
        self.signals = _Signals()

    def run(self):
        try:
            with CurrentUserContext(self.principal):
                method = (self.service.get_findings if self.kind == "page"
                          else self.service.export_findings_csv)
                result = method(**self.kwargs)
            self.signals.finished.emit(self.generation, self.kind, result, None)
        except Exception as exc:
            # Do not include exception text: it may contain SQL parameters or PII.
            self.signals.finished.emit(self.generation, self.kind, None, type(exc).__name__)


def _principal_snapshot():
    user = get_current_user()
    if user is None:
        return None
    allowed = AuthorizationService.allows(user, Capability.FINANCE_VIEW)
    return SimpleNamespace(
        role=SimpleNamespace(name=getattr(getattr(user, "role", None), "name", None)),
        permissions=frozenset({"finance.view"} if allowed else ()),
        is_active=getattr(user, "is_active", True),
    )


class FinanceDiagnosticsPage(QWidget):
    """One live diagnostic run per filter/page, independent of accounting period."""

    SHOWN_AREAS = frozenset({
        DataArea.FINANCE, DataArea.CLASSES, DataArea.ENROLLMENTS, DataArea.SESSIONS,
        DataArea.STUDENTS,
    })

    PAGE_SIZE = 50

    def __init__(self, service: FinanceDiagnosticsService, parent=None):
        super().__init__(parent)
        self._service = service
        # The application pool outlives this page; closing a workspace must
        # not wait in QThreadPool's destructor for a large export to finish.
        self._pool = QThreadPool.globalInstance()
        self._generation = 0
        self._export_generation = 0
        self._tasks = set()
        self._findings = ()
        # The finding in the detail text, and the one to show again after a refresh.
        self._detail_of = None
        self._kept_detail = None
        # A local read ends after the page is back in front, so it selects the row itself.
        self._kept_row = None
        self._page = 1
        self._page_size = self.PAGE_SIZE
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["sm"])
        self.head_bar = HeadBar()
        self.export_btn = self.head_bar.add(SecondaryButton("Xuất CSV"))
        restrict(self.export_btn, "FinanceDiagnosticsService.export_findings_csv")
        self.refresh_action = self.head_bar.more.add("Tải lại", lambda: refresh_page(self))

        filters = FlowRow(self)
        filters.add(set_role(QLabel("Tính tới ngày"), "quiet"))
        self.as_of_edit = filters.add(QDateEdit())
        self.as_of_edit.setCalendarPopup(True)
        self.as_of_edit.setDisplayFormat("dd/MM/yyyy")
        self.as_of_edit.setAccessibleName("Tính tới ngày")
        today = get_clock().today()
        self.as_of_edit.setDate(QDate(today.year, today.month, today.day))
        self.rule_combo = filters.add(choice_box(
            "Quy tắc kiểm tra", [("Mọi quy tắc", None), *((rule, rule) for rule in _RULES)],
            self._filters_changed, self,
        ))
        layout.addWidget(filters)

        self.summary_label = set_role(QLabel(_summary("—", {})), "strong")
        self.metadata_label = set_role(QLabel("Tính tới: —  ·  Chạy lúc: —"), "quiet")
        self.note_label = set_role(QLabel(
            "Số tiền ở đây là dấu hiệu để xem lại, chưa chắc là thất thoát. "
            "D11 tới D16 xem ghi danh, buổi học và kỳ đã chốt như hiện nay, không theo ngày đã chọn."
        ), "quiet")
        for label in (self.summary_label, self.metadata_label, self.note_label):
            label.setWordWrap(True)
            layout.addWidget(label)

        columns = [
            {"key": "rule", "label": "Quy tắc / mức"},
            {"key": "income", "label": "Mã khoản thu"},
            {"key": "student", "label": "Mã học sinh"},
            {"key": "class", "label": "Mã lớp"},
            {"key": "enrollment", "label": "Mã ghi danh"},
            {"key": "amount", "label": "Số tiền", "align": "right"},
            {"key": "payment_date", "label": "Ngày thu"},
            {"key": "evidence", "label": "Dấu hiệu"},
        ]
        self.data_table = DataTable(
            columns, page_size=self.PAGE_SIZE, density=TableDensity.COMPACT,
            empty_title="Không có dấu hiệu nào", empty_message="Không có gì cần xem lại với bộ lọc và ngày này.",
        )
        layout.addWidget(self.data_table)
        self.detail_label = QLabel(_CHOOSE_TEXT)
        self.detail_label.setWordWrap(True)
        layout.addWidget(self.detail_label)
        self.export_status = QLabel("")
        layout.addWidget(self.export_status)

        self.export_btn.clicked.connect(self._choose_export)
        self.as_of_edit.dateChanged.connect(self._filters_changed)
        self.data_table.page_requested.connect(self._page_requested)
        offer_row_actions(self.data_table, self._row_actions)

    def _scope(self):
        return {
            "as_of_date": self.as_of_edit.date().toPython(),
            "rule_id": self.rule_combo.currentData(),
        }

    def _start(self, kind, kwargs):
        principal = _principal_snapshot()
        if kind == "page":
            self._generation += 1
            generation = self._generation
            self._findings = ()
            self._detail_of = None
            self.detail_label.setText(_CHOOSE_TEXT)
            self.summary_label.setText(_summary("—", {}))
            self.metadata_label.setText("Đang kiểm tra…")
            self.data_table.set_loading(True)
        else:
            self._export_generation += 1
            generation = self._export_generation
            self.export_btn.setEnabled(False)
            self.export_status.setText("Đang xuất…")
        task = _ReadTask(generation, kind, self._service, principal, kwargs)
        task.signals.finished.connect(self._finished)
        self._tasks.add(task)
        if server_mode():
            # Like every call to the server: its session and its error messages
            # belong to the GUI thread, and an outage stops the calls that follow.
            task.run()
        else:
            self._pool.start(task)

    def _page_request(self) -> dict:
        return {**self._scope(), "page": self._page, "per_page": self._page_size}

    def page_reads(self, **_scope):
        yield [Read(self._service, "get_findings", **self._page_request())]

    def refresh(self, **_context):
        # On a server somebody else's change refreshes the page while the user reads.
        self._kept_detail = self._detail_of if server_mode() else None
        row = self.data_table.table.currentRow()
        self._kept_row = self._key(self._findings[row]) if 0 <= row < len(self._findings) else None
        self._start("page", self._page_request())

    def _filters_changed(self, *_args):
        self._page = 1
        load_rows(self, self.refresh, self.data_table)

    def _page_requested(self, page, page_size):
        self._page = page
        self._page_size = min(page_size, 100)
        load_rows(self, self.refresh, self.data_table)

    @staticmethod
    def _key(finding) -> tuple:
        return finding.rule_id, finding.entity_id

    @staticmethod
    def _id(value):
        return "—" if value is None else str(value)

    @staticmethod
    def _income_id(finding) -> str:
        return str(finding.entity_id) if finding.entity_type == "Income" else "—"

    def _finished(self, generation, kind, result, error):
        # A previous filter/page may finish after a later one was requested.
        self._tasks = {task for task in self._tasks if not (
            task.generation == generation and task.kind == kind
        )}
        if kind == "page":
            if generation != self._generation:
                return
            user = get_current_user()
            if user is None or not AuthorizationService.allows(user, Capability.FINANCE_VIEW):
                error = "PermissionDeniedError"
            if error or result is None or result.state != "OK":
                self.metadata_label.setText("Lỗi: chưa kiểm tra được")
                self.data_table.set_error(
                    "Chưa kiểm tra được nên chưa biết số dấu hiệu.",
                    retry_callback=self.refresh,
                )
                return
            self._findings = result.findings
            self.summary_label.setText(_summary(
                f"{result.total_count:,}",
                {rule: f"{result.counts_by_rule.get(rule, 0):,}" for rule in _RULES},
            ))
            self.metadata_label.setText(
                f"Tính tới: {result.as_of_date:%d/%m/%Y}  ·  "
                f"Chạy lúc (UTC): {result.detected_at:%d/%m/%Y %H:%M:%S}  ·  Phiên bản: {result.source_version}"
            )
            rows = [{
                "_id": self._key(f),
                "rule": f"{f.rule_id} / {f.severity}", "income": self._income_id(f),
                "student": self._id(f.student_id), "class": self._id(f.class_id),
                "enrollment": self._id(f.enrollment_id), "amount": amount_text(f.observed_amount, exact=True),
                "payment_date": "—" if f.payment_date is None else f"{f.payment_date:%d/%m/%Y}", "evidence": f.evidence,
            } for f in result.findings]
            self.data_table.set_server_data(rows, result.total_count, result.page, result.per_page)
            for row, finding in enumerate(self._findings):
                if self._key(finding) == self._kept_row:
                    self.data_table.table.selectRow(row)
                if self._key(finding) == self._kept_detail:
                    self._show_detail(row)
        else:
            if generation != self._export_generation:
                return
            self.export_btn.setEnabled(True)
            user = get_current_user()
            if user is None or not AuthorizationService.allows(user, Capability.FINANCE_VIEW):
                error = "PermissionDeniedError"
            if error or result is None or result.state == "ERROR":
                self.export_status.setText("Lỗi: chưa tạo được file.")
            elif result.state == "LIMIT_EXCEEDED":
                self.export_status.setText(
                    f"Có {result.total_count:,} dấu hiệu, quá 10.000 dòng nên chưa tạo file. "
                    "Chọn một quy tắc hoặc ngày khác rồi xuất lại."
                )
            elif result.state == "OK" and result.csv_text is not None:
                try:
                    self._write_csv(self._export_path, result.csv_text)
                except OSError:
                    self.export_status.setText("Lỗi: không lưu được file CSV.")
                else:
                    self.export_status.setText(f"Đã xuất {result.total_count:,} dòng.")
            else:
                self.export_status.setText("Lỗi: chưa tạo được file.")

    def _row_actions(self, row) -> list[RowAction]:
        if not 0 <= row < len(self._findings):
            return []
        finding = self._findings[row]
        actions = [RowAction("Xem chi tiết", lambda: self._show_detail(row), main=True)]
        records = RecordNavigator.of(self)
        if records is not None:
            if finding.entity_type == "Income":
                actions.append(RowAction(
                    "Mở khoản thu", lambda: records.view_income(finding.entity_id, self)
                ))
            actions += records.student_action(finding.student_id)
            actions += records.class_action(finding.class_id)
        return actions

    def _show_detail(self, row):
        if not 0 <= row < len(self._findings):
            return
        f = self._findings[row]
        self._detail_of = self._key(f)
        self.detail_label.setText(
            f"{f.rule_id} / {f.severity} · Mã khoản thu: {self._income_id(f)} · "
            f"Mã học sinh: {self._id(f.student_id)} · Mã lớp: {self._id(f.class_id)} · "
            f"Mã ghi danh: {self._id(f.enrollment_id)} · "
            f"Học sinh/Lớp của ghi danh: {self._id(f.linked_student_id)}/{self._id(f.linked_class_id)} · "
            f"Ghi danh đúng: {self._id(f.canonical_enrollment_id)} · "
            f"Số ghi danh có thể đúng: {self._id(f.candidate_count)}\n"
            f"Dấu hiệu: {f.evidence}\nCách xem lại: {f.review_guidance}\n"
            f"Khi nào không phải lỗi: {f.false_positive_note}\n"
            f"Tính tới: {f.as_of_date:%d/%m/%Y} · Chạy lúc (UTC): {f.detected_at:%d/%m/%Y %H:%M:%S} · "
            f"Phiên bản: {f.source_version}"
        )

    def _choose_export(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Xuất kết quả chẩn đoán", "finance_diagnostics.csv", "CSV files (*.csv)",
        )
        if not path:
            return
        self._export_path = Path(path if path.lower().endswith(".csv") else path + ".csv")
        self._start("export", {**self._scope(), "max_rows": 10000})

    @staticmethod
    def _write_csv(path: Path, csv_text: str):
        """Only publish a complete BOM-encoded file after a successful result."""
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="",
                                             dir=path.parent, prefix=".finance-diagnostics-",
                                             suffix=".tmp", delete=False) as stream:
                temp_path = Path(stream.name)
                stream.write(csv_text)
            os.replace(temp_path, path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
