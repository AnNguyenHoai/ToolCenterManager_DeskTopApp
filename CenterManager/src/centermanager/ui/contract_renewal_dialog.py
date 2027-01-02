# -*- coding: utf-8 -*-
"""Renew contracts that ran out, for one or several students of a class (BUG-042)."""
from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from collections.abc import Generator, Iterator
from typing import Collection, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog, button_row
from centermanager.client.read_ahead import Read
from centermanager.core.capabilities import Capability
from centermanager.services.class_service import ClassNotFoundError
from centermanager.services.enrollment_service import EnrollmentError
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.services.tuition_discount_policy import TuitionDiscountPolicy
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.edit_access import can, holds
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine
from centermanager.ui.words import money_text

logger = logging.getLogger(__name__)

_COLUMNS = (
    "Học sinh", "Hợp đồng cũ", "Hợp đồng mới", "Số buổi", "Đơn giá", "Học phí",
    "Đã dạy, tính tiền ngay", "Số dư hợp đồng cũ", "Ghi chú",
)
_NOTE = len(_COLUMNS) - 1


def may_renew() -> bool:
    """Whether the user may complete a contract and open the next one."""
    return holds(Capability.STUDENT_UPDATE.value) and can(
        "ClassService.preview_renewals", "ClassService.renew_student"
    )


class ContractRenewalDialog(AppDialog):
    """Every open contract of the class; those that ran out can be chosen."""

    renewed = Signal()

    @staticmethod
    def reads(
        class_service, class_id: int, *, only: Optional[list[int]] = None
    ) -> Iterator[list[Read]]:
        """What the constructor reads."""
        yield [Read(class_service, "preview_renewals", int(class_id), student_ids=only)]

    def __init__(
        self, class_service, class_id: int, parent=None, *, student_ids: Collection[int] = (),
        only: bool = False,
    ) -> None:
        """``student_ids`` are chosen at the start; ``only`` lists nobody else."""
        super().__init__(parent)
        self._service = class_service
        self._class_id = int(class_id)
        self._only = [int(item) for item in student_ids] if only else None
        self._chosen = {int(item) for item in student_ids}
        self._rows: list[dict] = []
        self._results: dict[int, str] = {}  # by student, what the last attempt did
        self._may_discount = holds(Capability.TUITION_ENROLLMENT_OVERRIDE.value)
        self.setWindowTitle("Gia hạn hợp đồng")
        self.setMinimumSize(1040, 600)
        self._build_ui()
        try:
            self._load()
        except Exception as exc:
            logger.exception("Could not load the contracts to renew")
            if shown_by_main_window(exc):
                close_unloaded(self)
            else:
                self.error_label.setText(str(exc))
            self.renew_btn.setEnabled(False)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(SPACING["sm"])
        intro = QLabel(
            "Hợp đồng cũ được hoàn tất và hợp đồng mới bắt đầu ngay sau đó, theo giá niêm yết của lớp. "
            "Số dư của hợp đồng cũ không tự chuyển sang hợp đồng mới."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.table = QTableWidget(0, len(_COLUMNS), self)
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setMinimumSectionSize(36)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(_NOTE, QHeaderView.ResizeMode.Interactive)
        self.table.itemChanged.connect(self._on_checked)
        layout.addWidget(self.table, 1)

        form = QFormLayout()
        self.first_spin = self._session_spin("Ngay sau hợp đồng cũ")
        form.addRow("Bắt đầu từ buổi", self.first_spin)
        self.last_spin = self._session_spin("Buổi cuối của lớp")
        form.addRow("Kết thúc ở buổi", self.last_spin)
        self.discount_type = QComboBox(self)
        self.discount_type.addItem("Không giảm giá", None)
        self.discount_type.addItem("Giảm số tiền", "FIXED")
        self.discount_type.addItem("Giảm theo %", "PERCENT")
        self.discount_value = QLineEdit(self)
        self.discount_value.setPlaceholderText("Số tiền hoặc phần trăm, cho mỗi em")
        self.discount_reason = QLineEdit(self)
        self.discount_reason.setPlaceholderText("Lý do giảm giá (bắt buộc)")
        discount = QHBoxLayout()
        for field in (self.discount_type, self.discount_value, self.discount_reason):
            discount.addWidget(field)
        form.addRow("Giảm giá", discount)
        form.setRowVisible(discount, self._may_discount)
        self.discount_type.currentIndexChanged.connect(self._on_discount_type)
        self.discount_value.editingFinished.connect(self._on_terms_changed)
        self._on_discount_type()
        layout.addLayout(form)

        self.error_label = QLabel("", self)
        self.error_label.setWordWrap(True)
        set_role(self.error_label, "error")
        layout.addWidget(self.error_label)
        self.unsaved_line = UnsavedLine(self)
        layout.addWidget(self.unsaved_line)

        self.all_btn = QPushButton("Chọn tất cả em gia hạn được", self)
        self.all_btn.setAutoDefault(False)
        self.all_btn.clicked.connect(self._choose_all)
        self.renew_btn = QPushButton("Gia hạn", self)
        self.renew_btn.setAutoDefault(False)
        self.renew_btn.clicked.connect(self._renew_chosen)
        self.close_btn = QPushButton("Đóng", self)
        self.close_btn.setAutoDefault(False)
        self.close_btn.clicked.connect(self.reject)
        layout.addLayout(button_row(self.close_btn, main=self.renew_btn, left=(self.all_btn,)))

    def _session_spin(self, unset: str) -> QSpinBox:
        spin = QSpinBox(self)
        spin.setRange(0, 1000)
        spin.setSpecialValueText(unset)
        spin.setKeyboardTracking(False)  # one preview for a number, not one for each digit
        spin.valueChanged.connect(self._on_terms_changed)
        return spin

    def _on_discount_type(self) -> None:
        enabled = self.discount_type.currentData() is not None
        self.discount_value.setEnabled(enabled)
        self.discount_reason.setEnabled(enabled)
        if self._rows:
            self._on_terms_changed()

    def _terms(self) -> dict:
        """The chosen terms, without those left at their default."""
        terms: dict = {}
        if self.first_spin.value():
            terms["enrolled_from_session"] = self.first_spin.value()
        if self.last_spin.value():
            terms["enrolled_until_session"] = self.last_spin.value()
        if self._may_discount and self.discount_type.currentData() is not None:
            try:
                value = Decimal(self.discount_value.text().replace(",", "").strip() or "0")
            except InvalidOperation as exc:
                raise ValueError("Mức giảm giá chưa đúng. Hãy nhập như 300000 hoặc 10.") from exc
            terms.update(
                discount_type=self.discount_type.currentData(), discount_value=value,
                discount_source=TuitionDiscountPolicy.SOURCE_MANUAL,
                discount_reason=self.discount_reason.text().strip() or None,
            )
        return terms

    def _load(self) -> None:
        self._rows = self._service.preview_renewals(
            self._class_id, student_ids=self._only, **self._terms()
        )
        self._show_rows()

    @in_background(locks=False)
    def _on_terms_changed(self) -> Generator:
        yield self._refresh

    def _refresh(self) -> None:
        self.error_label.clear()
        try:
            self._load()
        except Exception as exc:
            self._rows = []
            self._show_rows()
            if not shown_by_main_window(exc):
                self.error_label.setText(str(exc))

    def _show_rows(self) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._rows))
        for number, row in enumerate(self._rows):
            terms = row["terms"]
            student = f"{row['student_name']} ({row['student_code']})"
            old = (
                f"{row['old_from_session']}–{row['old_until_session']}"
                if row["old_until_session"] else "—"
            )
            taught = terms["taught_sessions"] if terms else []
            result = self._results.get(row["student_id"], "")
            cells = [
                student, old,
                f"{terms['enrolled_from_session']}–{terms['enrolled_until_session']}" if terms else "—",
                str(terms["planned_sessions"]) if terms else "—",
                money_text(terms["unit_fee"]) if terms else "—",
                money_text(terms["net_course_fee"]) if terms else "—",
                f"{len(taught)} buổi: {', '.join(map(str, taught))}" if taught
                else ("Không" if terms else "—"),
                self._balance_text(row["old_balance"]),
                result or row["problem"],
            ]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                item.setToolTip(text)
                if column == 0:
                    if terms:
                        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(
                        Qt.CheckState.Checked if terms and row["student_id"] in self._chosen
                        else Qt.CheckState.Unchecked
                    )
                self.table.setItem(number, column, item)
        self.table.blockSignals(False)
        self._fit_note()
        self._update_button()

    def _fit_note(self) -> None:
        """The note takes what is left, but never so little that its lines fill the table."""
        header = self.table.horizontalHeader()
        others = sum(header.sectionSize(column) for column in range(_NOTE))
        header.resizeSection(_NOTE, max(260, self.table.viewport().width() - others))
        self.table.resizeRowsToContents()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_note()

    @staticmethod
    def _balance_text(balance) -> str:
        if balance is None:
            return "—"
        if balance == 0:
            return "0"
        return f"Còn nợ {money_text(balance)}" if balance > 0 else f"Trả dư {money_text(-balance)}"

    def _on_checked(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        student = self._rows[item.row()]["student_id"]
        if item.checkState() == Qt.CheckState.Checked:
            self._chosen.add(student)
        else:
            self._chosen.discard(student)
        self._update_button()

    def _choose_all(self) -> None:
        self._chosen |= {row["student_id"] for row in self._rows if row["terms"]}
        self._show_rows()

    def chosen_rows(self) -> list[dict]:
        return [row for row in self._rows if row["terms"] and row["student_id"] in self._chosen]

    def _update_button(self) -> None:
        count = len(self.chosen_rows())
        self.renew_btn.setText(f"Gia hạn {count} em" if count else "Gia hạn")
        self.renew_btn.setEnabled(count > 0)
        self.all_btn.setEnabled(any(row["terms"] for row in self._rows))

    def _problem_of_terms(self, terms: dict) -> Optional[str]:
        if "discount_type" in terms and not terms["discount_reason"]:
            return "Hãy nhập lý do giảm giá."
        return None

    @in_background("Đang gia hạn…", done="Đã gia hạn")
    def _renew_chosen(self) -> None:
        self.unsaved_line.clear()
        self.error_label.clear()
        self._results.clear()
        try:
            # A discount that is still being typed has not reached the preview yet.
            terms = self._terms()
            yield self._load
        except Exception as exc:
            self.unsaved_line.explain(exc, "Chưa gia hạn")
            if not shown_by_main_window(exc):
                self.error_label.setText(str(exc))
            return
        problem = self._problem_of_terms(terms)
        if problem:
            self.error_label.setText(problem)
            return
        rows = self.chosen_rows()
        if not rows or not self._confirmed(rows):
            return
        done = False
        for row in rows:
            student = row["student_id"]
            try:
                # The start that the user has seen, whatever happens meanwhile.
                new = yield lambda: self._service.renew_student(
                    self._class_id, row["enrollment_id"],
                    **{**terms, "enrolled_from_session": row["terms"]["enrolled_from_session"]},
                )
            except (EnrollmentError, PermissionDeniedError, ClassNotFoundError) as exc:
                self._results[student] = f"Chưa gia hạn: {exc}"
            except Exception as exc:
                logger.exception("Could not renew enrollment %s", row["enrollment_id"])
                if self.unsaved_line.explain(exc, "Chưa gia hạn"):
                    break  # the others would only meet the same problem
                self._results[student] = f"Chưa gia hạn: {exc}"
            else:
                done = True
                self._chosen.discard(student)
                self._results[student] = (
                    f"Đã gia hạn: buổi {new.enrolled_from_session}–{new.enrolled_until_session}"
                )
        if done:
            self.renewed.emit()
        if self.unsaved_line.isHidden():
            yield self._refresh
        else:
            self._show_results()

    def _show_results(self) -> None:
        """What was done, without a server to read the contracts again."""
        for row in self._rows:
            if self._results.get(row["student_id"], "").startswith("Đã gia hạn"):
                row["terms"] = None
        self._show_rows()

    def _confirmed(self, rows: list[dict]) -> bool:
        charged = sum(len(row["terms"]["taught_sessions"]) for row in rows)
        text = f"Gia hạn hợp đồng cho {len(rows)} em?"
        if charged:
            text += f"\n\n{charged} buổi đã dạy (cộng của các em) sẽ tính học phí ngay."
        return QMessageBox.question(
            self, "Gia hạn hợp đồng", text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes


__all__ = ["ContractRenewalDialog", "may_renew"]
