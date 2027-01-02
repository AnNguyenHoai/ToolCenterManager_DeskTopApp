# -*- coding: utf-8 -*-
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Optional

from PySide6.QtCore import QRegularExpression, Qt, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from centermanager.client import WriteOutcomeUnknown
from centermanager.core.based_on import RowVersion, based_on
from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.services.exceptions import ConcurrentModificationError
from centermanager.services.financial_settlement_service import FinancialSettlementService
from centermanager.services.opening_balance import MANUAL, WAITING
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.tokens import (
    COLORS,
    FONT_FAMILY,
    FONT_WEIGHTS,
    RADIUS,
    SPACING,
    TYPOGRAPHY,
)
from centermanager.ui.edit_access import restrict
from centermanager.ui.finance_workspace.action_state import (
    PERIOD_CLOSED_TEXT, can_mutate, has_capability,
)
from centermanager.ui.page_loading import Read
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine


# A server from before FEAT-014 sends none of these, and has no transfer to report.
_TRANSFER_FIELDS = (
    "transfer_in_cash", "transfer_in_bank", "transfer_out_cash", "transfer_out_bank",
)

# The rows below the income: field part and text.
_INVOICE_ROWS = (
    ("invoiced", "Thu có hóa đơn"),
    ("not_invoiced", "Thu không hóa đơn"),
    ("unclassified", "Chưa phân loại"),
)
_NO_SPLIT_TEXT = "Không có dữ liệu"


def _format_vnd(value) -> str:
    """Format persisted Decimal-compatible money without changing its precision."""
    if value is None:
        return "-"
    amount = Decimal(str(value))
    if amount == amount.to_integral_value():
        return f"{amount:,.0f} ₫"
    return f"{amount:,.2f} ₫"


class MoneyLineEdit(QLineEdit):
    """Numeric-only VND editor with grouped display and Decimal output."""

    def __init__(
        self,
        *,
        optional: bool,
        placeholder: str = "0 ₫",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._optional = optional
        self.setPlaceholderText(placeholder)
        self.setAlignment(Qt.AlignmentFlag.AlignRight)
        # Allows digits, optional leading minus sign, grouping separators and
        # at most two decimal places. Currency symbol is presentation-only.
        pattern = QRegularExpression(r"^-?[0-9,]*(?:\.[0-9]{0,2})?$")
        self.setValidator(QRegularExpressionValidator(pattern, self))
        self.editingFinished.connect(self._normalize_display)

    @staticmethod
    def _parse(text: str) -> Optional[Decimal]:
        normalized = (
            (text or "")
            .replace(",", "")
            .replace("₫", "")
            .replace("VND", "")
            .strip()
        )
        if not normalized:
            return None
        try:
            return Decimal(normalized)
        except InvalidOperation as exc:
            raise ValueError("Settlement balances must be valid numbers.") from exc

    def money_value(self) -> Optional[Decimal]:
        value = self._parse(self.text())
        if value is None and not self._optional:
            return Decimal("0")
        return value

    def set_money_value(self, value) -> None:
        if value is None:
            self.clear()
            return
        self.setText(_format_vnd(value))

    def focusInEvent(self, event) -> None:  # noqa: N802
        value = self._parse(self.text())
        if value is not None:
            editable = (
                f"{value:,.0f}"
                if value == value.to_integral_value()
                else f"{value:,.2f}"
            )
            self.setText(editable)
        super().focusInEvent(event)

    def _normalize_display(self) -> None:
        value = self._parse(self.text())
        if value is None:
            if not self._optional:
                self.setText(_format_vnd(Decimal("0")))
            return
        self.setText(_format_vnd(value))


class FinancialSettlementPage(QWidget):
    """FinancePeriod reconciliation UI driven by the workspace shared period."""

    SHOWN_AREAS = frozenset({DataArea.FINANCE})
    # For the question before the user closes the app or signs out.
    UNSAVED_INPUT_TEXT = "Nội dung chốt sổ đã nhập nhưng chưa lưu"

    settlement_changed = Signal()

    def __init__(self, settlement_service, notification_service=None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._settlement_service = settlement_service
        self._notification_service = notification_service
        self._write_enabled = False
        self._loaded_status = "DRAFT"
        self._loaded_id = None
        # Where the opening balance comes from; only a MANUAL one is typed in.
        self._opening_source = MANUAL
        self._confirm_obstacle = ""
        self._reopen_obstacle = ""
        self._unclassified_count = 0
        # The draft that the form is based on; None if the period had none.
        self._version: RowVersion | FinancialSettlement | None = None
        self._target_date = get_clock().today()
        # Only ledger totals returned by the last successful period preview
        # may be used for a local, unsaved projection.
        self._projection_totals = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        # The form is higher than a small screen, so it scrolls above the line of a
        # failed save and the buttons.
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        scroll.setWidget(body)
        for surface in (scroll.viewport(), body):
            surface.setAutoFillBackground(False)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll, 1)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(SPACING["xl"], SPACING["lg"], SPACING["xl"], SPACING["xl"])
        layout.setSpacing(SPACING["lg"])

        header = QFrame(self)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(SPACING["sm"])

        title_block = QVBoxLayout()
        title_block.setSpacing(SPACING["xs"])
        title = QLabel("Financial Settlement", self)
        title.setStyleSheet(
            f"font-family:{FONT_FAMILY}; font-size:{TYPOGRAPHY['page_title']}px; "
            f"font-weight:{FONT_WEIGHTS['semibold']}; color:{COLORS['text_primary']};"
        )
        title_block.addWidget(title)

        period_row = QHBoxLayout()
        period_caption = QLabel("Settlement period:", self)
        period_caption.setStyleSheet(
            f"font-size:{TYPOGRAPHY['body']}px; color:{COLORS['text_muted']};"
        )
        period_row.addWidget(period_caption)
        self.period_label = QLabel("", self)
        self.period_label.setStyleSheet(
            f"font-size:{TYPOGRAPHY['body']}px; font-weight:{FONT_WEIGHTS['semibold']}; "
            f"color:{COLORS['text_primary']};"
        )
        period_row.addWidget(self.period_label)
        period_row.addStretch()
        title_block.addLayout(period_row)
        header_layout.addLayout(title_block, 1)

        self.status_label = QLabel("DRAFT", self)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setMinimumWidth(120)
        self.status_label.setStyleSheet(
            f"padding:{SPACING['sm']}px {SPACING['md']}px; "
            f"font-size:{TYPOGRAPHY['body']}px; font-weight:{FONT_WEIGHTS['bold']}; "
            f"background:{COLORS['state_warning_bg']}; color:{COLORS['state_warning']}; "
            f"border-radius:{RADIUS['pill']}px;"
        )
        header_layout.addWidget(self.status_label)
        layout.addWidget(header)

        group = QGroupBox("Reconciliation", self)
        group.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        group.setMinimumWidth(820)
        group.setStyleSheet(
            f"""
            QGroupBox {{
                font-family: {FONT_FAMILY};
                font-size: {TYPOGRAPHY['section_title']}px;
                font-weight: {FONT_WEIGHTS['semibold']};
                color: {COLORS['text_primary']};
                border: 1px solid {COLORS['border_default']};
                border-radius: {RADIUS['lg']}px;
                margin-top: {SPACING['md']}px;
                padding-top: {SPACING['md']}px;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: {SPACING['md']}px;
                padding: 0 {SPACING['xs']}px;
            }}
            """
        )
        grid = QGridLayout(group)
        grid.setContentsMargins(SPACING["lg"], SPACING["xl"], SPACING["lg"], SPACING["lg"])
        grid.setHorizontalSpacing(SPACING["xl"])
        grid.setVerticalSpacing(SPACING["md"])
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 3)

        grid.addWidget(self._column_header(""), 0, 0)
        grid.addWidget(self._column_header("Cash"), 0, 1)
        grid.addWidget(self._column_header("Bank"), 0, 2)

        grid.addWidget(self._row_label("Opening balance"), 1, 0)
        self.opening_cash = self._money_input(optional=False)
        self.opening_bank = self._money_input(optional=False)
        for editor in (self.opening_cash, self.opening_bank):
            # A carried balance is locked, but it is still a figure to be read.
            editor.setStyleSheet(
                f"QLineEdit {{ {editor.styleSheet()} }} "
                f"QLineEdit:disabled {{ color:{COLORS['text_primary']}; }}"
            )
        grid.addWidget(self.opening_cash, 1, 1)
        grid.addWidget(self.opening_bank, 1, 2)
        # The preview is deliberately local. Save Draft/Confirm remain the
        # only operations that persist values or close a finance period.
        for editor in (self.opening_cash, self.opening_bank):
            editor.textChanged.connect(self._update_live_projection)

        grid.addWidget(self._row_label("System income"), 2, 0)
        self.income_cash = self._money_label()
        self.income_bank = self._money_label()
        grid.addWidget(self.income_cash, 2, 1)
        grid.addWidget(self.income_bank, 2, 2)

        # The income again, by invoice: a part of the row above, never added to it.
        self._split_labels: dict[str, QLabel] = {}
        for row, (part, text) in enumerate(_INVOICE_ROWS, start=3):
            caption = self._sub_label(f"    {text}")
            grid.addWidget(caption, row, 0)
            for column, wallet in enumerate(("cash", "bank"), start=1):
                amount = self._sub_label("0 ₫", right=True)
                grid.addWidget(amount, row, column)
                self._split_labels[f"income_{part}_{wallet}"] = amount
            if part == "unclassified":
                self._unclassified_row = (
                    caption, *(self._split_labels[f"income_{part}_{w}"] for w in ("cash", "bank")),
                )
                for widget in self._unclassified_row:
                    widget.setVisible(False)

        grid.addWidget(self._row_label("System expense"), 6, 0)
        self.expense_cash = self._money_label()
        self.expense_bank = self._money_label()
        grid.addWidget(self.expense_cash, 6, 1)
        grid.addWidget(self.expense_bank, 6, 2)

        # Neither income nor expense: what one wallet receives has left the other.
        grid.addWidget(self._row_label("Chuyển vào"), 7, 0)
        self.transfer_in_cash = self._money_label()
        self.transfer_in_bank = self._money_label()
        grid.addWidget(self.transfer_in_cash, 7, 1)
        grid.addWidget(self.transfer_in_bank, 7, 2)

        grid.addWidget(self._row_label("Chuyển ra"), 8, 0)
        self.transfer_out_cash = self._money_label()
        self.transfer_out_bank = self._money_label()
        grid.addWidget(self.transfer_out_cash, 8, 1)
        grid.addWidget(self.transfer_out_bank, 8, 2)

        grid.addWidget(self._row_label("Expected closing", strong=True), 9, 0)
        self.expected_cash = self._money_label(strong=True)
        self.expected_bank = self._money_label(strong=True)
        grid.addWidget(self.expected_cash, 9, 1)
        grid.addWidget(self.expected_bank, 9, 2)

        separator = QFrame(group)
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setStyleSheet(f"color:{COLORS['border_default']};")
        grid.addWidget(separator, 10, 0, 1, 3)

        grid.addWidget(self._row_label("Actual closing", strong=True), 11, 0)
        self.actual_cash = self._money_input(optional=True)
        self.actual_bank = self._money_input(optional=True)
        grid.addWidget(self.actual_cash, 11, 1)
        grid.addWidget(self.actual_bank, 11, 2)
        for editor in (self.actual_cash, self.actual_bank):
            editor.textChanged.connect(self._update_live_projection)

        grid.addWidget(self._row_label("Difference", strong=True), 12, 0)
        self.difference_cash = self._money_label(strong=True)
        self.difference_bank = self._money_label(strong=True)
        grid.addWidget(self.difference_cash, 12, 1)
        grid.addWidget(self.difference_bank, 12, 2)
        # Where the opening balance comes from, and why the period cannot be
        # closed or reopened now.
        self.opening_note = QLabel("", group)
        self.obstacle_note = QLabel("", group)
        for row, (note, color) in enumerate((
            (self.opening_note, "text_secondary"), (self.obstacle_note, "state_warning"),
        ), start=13):
            note.setWordWrap(True)
            note.setVisible(False)
            note.setStyleSheet(
                f"font-family:{FONT_FAMILY}; font-size:{TYPOGRAPHY['body']}px; "
                f"font-weight:{FONT_WEIGHTS['medium']}; color:{COLORS[color]};"
            )
            grid.addWidget(note, row, 0, 1, 3)
        layout.addWidget(group)

        note_label = QLabel("Comment / reconciliation note", self)
        note_label.setStyleSheet(
            f"font-size:{TYPOGRAPHY['body']}px; font-weight:{FONT_WEIGHTS['semibold']}; "
            f"color:{COLORS['text_primary']};"
        )
        layout.addWidget(note_label)

        self.comment_edit = QPlainTextEdit(self)
        self.comment_edit.setMinimumHeight(120)
        self.comment_edit.setMaximumHeight(180)
        self.comment_edit.setPlaceholderText(
            "Add a reconciliation note. A comment is required when actual and expected balances differ."
        )
        self.comment_edit.setStyleSheet(
            f"font-family:{FONT_FAMILY}; font-size:{TYPOGRAPHY['body']}px; "
            f"padding:{SPACING['sm']}px;"
        )
        layout.addWidget(self.comment_edit)

        layout.addStretch(1)
        layout = QVBoxLayout()
        layout.setContentsMargins(SPACING["xl"], SPACING["sm"], SPACING["xl"], SPACING["lg"])
        layout.setSpacing(SPACING["sm"])
        outer.addLayout(layout)

        self.unsaved_line = UnsavedLine(self, reload=self._reload)
        layout.addWidget(self.unsaved_line)
        # What the user typed and the server did not save, with its period.
        self._unsaved: Optional[dict] = None
        # What the form showed after it was read; None while there is nothing to save.
        self._loaded_payload: Optional[dict] = None
        # Not saved because somebody else has changed the draft.
        self._outdated = False

        buttons = QHBoxLayout()
        buttons.setSpacing(SPACING["sm"])
        buttons.addStretch()
        self.save_btn = QPushButton("Save Draft", self)
        self.confirm_btn = QPushButton("Confirm Settlement", self)
        self.reopen_btn = QPushButton("Reopen Settlement", self)
        for button in (self.save_btn, self.confirm_btn, self.reopen_btn):
            button.setMinimumHeight(40)
            button.setStyleSheet(
                f"font-size:{TYPOGRAPHY['body']}px; padding:0 {SPACING['lg']}px;"
            )
        self.save_btn.clicked.connect(self._save_draft)
        self.confirm_btn.clicked.connect(self._confirm)
        self.reopen_btn.clicked.connect(self._reopen)
        buttons.addWidget(self.save_btn)
        buttons.addWidget(self.confirm_btn)
        buttons.addWidget(self.reopen_btn)
        layout.addLayout(buttons)
        self._apply_write_state()

    @staticmethod
    def _column_header(text: str) -> QLabel:
        label = QLabel(text)
        label.setAlignment(Qt.AlignmentFlag.AlignRight)
        label.setStyleSheet(
            f"font-family:{FONT_FAMILY}; font-size:{TYPOGRAPHY['body']}px; "
            f"font-weight:{FONT_WEIGHTS['bold']}; color:{COLORS['text_secondary']};"
        )
        return label

    @staticmethod
    def _row_label(text: str, *, strong: bool = False) -> QLabel:
        label = QLabel(text)
        weight = FONT_WEIGHTS["semibold"] if strong else FONT_WEIGHTS["medium"]
        size = TYPOGRAPHY["body"] + (1 if strong else 0)
        label.setStyleSheet(
            f"font-family:{FONT_FAMILY}; font-size:{size}px; "
            f"font-weight:{weight}; color:{COLORS['text_primary']};"
        )
        return label

    @staticmethod
    def _sub_label(text: str, *, right: bool = False) -> QLabel:
        label = QLabel(text)
        if right:
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        label.setStyleSheet(
            f"font-family:{FONT_FAMILY}; font-size:{TYPOGRAPHY['body']}px; "
            f"color:{COLORS['text_secondary']};"
        )
        return label

    @staticmethod
    def _money_input(*, optional: bool) -> MoneyLineEdit:
        edit = MoneyLineEdit(optional=optional)
        edit.setMinimumHeight(42)
        edit.setMinimumWidth(220)
        edit.setStyleSheet(
            f"font-family:{FONT_FAMILY}; font-size:{TYPOGRAPHY['body'] + 1}px; "
            f"padding:0 {SPACING['sm']}px;"
        )
        if not optional:
            edit.set_money_value(Decimal("0"))
        return edit

    @staticmethod
    def _money_label(*, strong: bool = False) -> QLabel:
        label = QLabel("0 ₫")
        label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        size = TYPOGRAPHY["body"] + (2 if strong else 1)
        weight = FONT_WEIGHTS["semibold"] if strong else FONT_WEIGHTS["medium"]
        label.setMinimumHeight(38)
        label.setStyleSheet(
            f"font-family:{FONT_FAMILY}; font-size:{size}px; "
            f"font-weight:{weight}; color:{COLORS['text_primary']};"
        )
        return label

    @staticmethod
    def _format_money(value) -> str:
        return _format_vnd(value)

    @staticmethod
    def _optional_text_money(edit: MoneyLineEdit):
        return edit.money_value()

    @staticmethod
    def _set_optional_money(edit: MoneyLineEdit, value) -> None:
        edit.set_money_value(value)

    def _set_difference(self, label: QLabel, value) -> None:
        label.setText(self._format_money(value))
        if value is None:
            color = COLORS["text_muted"]
        elif Decimal(str(value)) == Decimal("0"):
            color = COLORS["state_success"]
        else:
            color = COLORS["state_danger"]
        label.setStyleSheet(
            f"font-family:{FONT_FAMILY}; font-size:{TYPOGRAPHY['body'] + 2}px; "
            f"font-weight:{FONT_WEIGHTS['semibold']}; color:{color};"
        )

    def _update_live_projection(self, *_args) -> None:
        """Recalculate unsaved Expected Closing/Difference from cached totals.

        No database reads, writes, audit event or Recovery mutation occurs
        when a user types. Invalid intermediate input stays a visual preview
        error instead of causing a service-side or persistence error.
        """
        if self._projection_totals is None:
            return
        try:
            calculated = FinancialSettlementService.calculate(
                self._opening_value(self.opening_cash),
                self._opening_value(self.opening_bank),
                self._projection_totals,
                self.actual_cash.money_value(),
                self.actual_bank.money_value(),
            )
        except (ValueError, InvalidOperation):
            self.expected_cash.setText("-")
            self.expected_bank.setText("-")
            self._set_difference(self.difference_cash, None)
            self._set_difference(self.difference_bank, None)
            return

        self.expected_cash.setText(self._format_money(calculated["expected_closing_cash"]))
        self.expected_bank.setText(self._format_money(calculated["expected_closing_bank"]))
        self._set_difference(self.difference_cash, calculated["difference_cash"])
        self._set_difference(self.difference_bank, calculated["difference_bank"])

    def _notify(self, message: str, level: str = "warning") -> None:
        if self._notification_service is not None and hasattr(self._notification_service, "notify"):
            self._notification_service.notify(message, level)
        else:
            QMessageBox.warning(self, "Financial Settlement", message)

    def _opening_value(self, edit: MoneyLineEdit) -> Optional[Decimal]:
        """The balance shown; None while the period before is not closed."""
        if self._opening_source == WAITING:
            return None
        return edit.money_value() or Decimal("0")

    @staticmethod
    def _show_note(label: QLabel, text: str) -> None:
        label.setText(text)
        label.setVisible(bool(text))

    def _show_chain(self, data: dict) -> None:
        self._opening_source = data.get("carry_state", MANUAL)
        self._confirm_obstacle = data.get("confirm_obstacle", "")
        self._reopen_obstacle = data.get("reopen_obstacle", "")
        for editor in (self.opening_cash, self.opening_bank):
            editor.setPlaceholderText("Chưa có" if self._opening_source == WAITING else "0 ₫")
        note = data.get("carry_note", "")
        self._show_note(self.opening_note, f"Số dư đầu kỳ: {note}" if note else "")
        # The opening note already says it when the period before is not closed.
        repeated = self._opening_source == WAITING and note and note in self._confirm_obstacle
        self._show_note(
            self.obstacle_note,
            "" if repeated else self._confirm_obstacle or self._reopen_obstacle,
        )

    def _show_invoice_split(self, data: dict) -> None:
        """A period closed before FEAT-017 has no split, which is not 0."""
        for field, label in self._split_labels.items():
            amount = data.get(field)
            label.setText(_NO_SPLIT_TEXT if amount is None else self._format_money(amount))
        unclassified = any(
            data.get(f"income_unclassified_{wallet}") for wallet in ("cash", "bank")
        )
        for widget in self._unclassified_row:
            widget.setVisible(unclassified)
        self._unclassified_count = data.get("unclassified_count", 0)

    def _clear_projection(self, message: str) -> None:
        self._show_chain({})
        self._show_invoice_split({})
        self._projection_totals = None
        self._loaded_payload = None
        self.period_label.setText(message)
        self._loaded_status = "UNAVAILABLE"
        self._loaded_id = None
        self.status_label.setText("UNAVAILABLE")
        for label in (
            self.income_cash,
            self.income_bank,
            *self._split_labels.values(),
            self.expense_cash,
            self.expense_bank,
            self.transfer_in_cash,
            self.transfer_in_bank,
            self.transfer_out_cash,
            self.transfer_out_bank,
            self.expected_cash,
            self.expected_bank,
            self.difference_cash,
            self.difference_bank,
        ):
            label.setText("-")
        self.opening_cash.set_money_value(Decimal("0"))
        self.opening_bank.set_money_value(Decimal("0"))
        self.actual_cash.clear()
        self.actual_bank.clear()
        self.comment_edit.clear()
        self._apply_write_state()

    def show_not_loaded(self) -> None:
        self._clear_projection("Chưa tải được dữ liệu chốt sổ")

    def page_reads(self, *, target_date=None, period_configured=None, **_scope):
        if (
            period_configured is not False and has_capability(Capability.FINANCE_SETTLEMENT_VIEW)
            and not (self._outdated and self._holds_unsaved())
        ):
            yield [Read(
                self._settlement_service, "get_preview",
                target_date=target_date or self._target_date,
            )]

    def refresh(
        self,
        *_args,
        target_date: Optional[date] = None,
        period_start=None,
        period_end=None,
        period_configured=None,
        **_kwargs,
    ) -> None:
        del period_start, period_end
        if target_date is not None:
            self._target_date = target_date
        if self._holds_unsaved():
            # Also what was typed after the failed save.
            try:
                self._unsaved = self._request_payload()
            except (ValueError, InvalidOperation):
                pass
        if period_configured is False:
            self._clear_projection("Finance period not configured")
            return
        if self._settlement_service is None:
            self._clear_projection("Settlement service unavailable")
            return
        if not has_capability(Capability.FINANCE_SETTLEMENT_VIEW):
            self._clear_projection("Settlement access restricted")
            return
        if self._outdated and self._holds_unsaved():
            return  # The form stays as it is until the user asks for the new version.
        try:
            data = self._settlement_service.get_preview(target_date=self._target_date)
        except Exception as exc:
            if not shown_by_main_window(exc):
                self._clear_projection(str(exc))
            elif not self._holds_unsaved():
                self.show_not_loaded()
            return
        self._show_preview(data)

    def _reload(self) -> None:
        data = self._settlement_service.get_preview(target_date=self._target_date)
        self._forget_unsaved()
        self._show_preview(data)

    def has_unsaved_input(self) -> bool:
        if self._holds_unsaved():
            return True
        if self._loaded_payload is None or self._loaded_status != "DRAFT":
            return False
        try:
            return self._request_payload() != self._loaded_payload
        except (ValueError, InvalidOperation):
            return True  # an amount that is not finished yet

    def load_new_version(self) -> None:
        self._reload()

    def _show_preview(self, data: dict) -> None:
        # Suppress transient calculations during programmatic repopulation.
        self._projection_totals = None
        self.period_label.setText(data["period_label"])
        self._loaded_status = data["status"]
        self._loaded_id = data.get("id")
        self.status_label.setText(data["status"])
        if data.get("confirmed_at") is not None:
            self.status_label.setToolTip(f"Confirmed: {data['confirmed_at']}")
        else:
            self.status_label.setToolTip("")

        self._show_chain(data)
        self.opening_cash.set_money_value(data["opening_cash"])
        self.opening_bank.set_money_value(data["opening_bank"])
        self.income_cash.setText(self._format_money(data["income_cash"]))
        self.income_bank.setText(self._format_money(data["income_bank"]))
        self._show_invoice_split(data)
        self.expense_cash.setText(self._format_money(data["expense_cash"]))
        self.expense_bank.setText(self._format_money(data["expense_bank"]))
        transfers = {key: data.get(key, 0) for key in _TRANSFER_FIELDS}
        for key, amount in transfers.items():
            getattr(self, key).setText(self._format_money(amount))
        self.expected_cash.setText(self._format_money(data["expected_closing_cash"]))
        self.expected_bank.setText(self._format_money(data["expected_closing_bank"]))
        self._set_optional_money(self.actual_cash, data["actual_closing_cash"])
        self._set_optional_money(self.actual_bank, data["actual_closing_bank"])
        self._set_difference(self.difference_cash, data["difference_cash"])
        self._set_difference(self.difference_bank, data["difference_bank"])
        self.comment_edit.setPlainText(data.get("comment", ""))
        self._projection_totals = {
            key: Decimal(str(data[key]))
            for key in ("income_cash", "income_bank", "expense_cash", "expense_bank")
        } | {key: Decimal(str(amount)) for key, amount in transfers.items()}
        self._loaded_payload = self._request_payload()
        if not self._restore_unsaved():
            self._version = self._version_of(data)
        self._apply_write_state()

    @staticmethod
    def _version_of(data: dict) -> Optional[RowVersion]:
        if data.get("id") is None or data.get("updated_at") is None:
            return None
        return RowVersion(FinancialSettlement.__tablename__, data["id"], data["updated_at"])

    def _request_payload(self) -> dict:
        return {
            "target_date": self._target_date,
            # Also when it was carried over: the service refuses it if it has changed.
            "opening_cash": self._opening_value(self.opening_cash),
            "opening_bank": self._opening_value(self.opening_bank),
            "actual_closing_cash": self._optional_text_money(self.actual_cash),
            "actual_closing_bank": self._optional_text_money(self.actual_bank),
            "comment": self.comment_edit.toPlainText(),
        }

    def _holds_unsaved(self) -> bool:
        return self._unsaved is not None and self._unsaved["target_date"] == self._target_date

    def _restore_unsaved(self) -> bool:
        """Keep what a lost connection left unsaved when the page reads again.

        It is still based on the version read before: somebody may have changed
        the draft in the meantime.
        """
        if self._holds_unsaved() and self._loaded_status == "DRAFT":
            if self._opening_source == MANUAL:
                self.opening_cash.set_money_value(self._unsaved["opening_cash"])
                self.opening_bank.set_money_value(self._unsaved["opening_bank"])
            self._set_optional_money(self.actual_cash, self._unsaved["actual_closing_cash"])
            self._set_optional_money(self.actual_bank, self._unsaved["actual_closing_bank"])
            self.comment_edit.setPlainText(self._unsaved["comment"])
            self._update_live_projection()
            return True
        self._forget_unsaved()
        return False

    def _forget_unsaved(self) -> None:
        self._unsaved = None
        self._outdated = False
        self.unsaved_line.clear()

    def _write_failed(self, exc: Exception, action: Optional[str], payload: Optional[dict]) -> None:
        if not self.unsaved_line.explain(exc, action):
            self._notify(str(exc))
        elif not isinstance(exc, WriteOutcomeUnknown):
            # After an unknown outcome the page must show what the server has.
            self._unsaved = payload
            self._outdated = isinstance(exc, ConcurrentModificationError)

    @in_background("Đang lưu…", done="Đã lưu nháp")
    def _save_draft(self) -> None:
        self._forget_unsaved()
        payload = None
        try:
            payload = self._request_payload()
            with based_on(self._version):
                self._version = yield lambda: self._settlement_service.save_draft(**payload)
        except Exception as exc:
            self._write_failed(exc, None, payload)
            return
        self.settlement_changed.emit()

    @in_background("Đang chốt…", done="Đã chốt sổ")
    def _confirm(self) -> None:
        self._forget_unsaved()
        payload = None
        try:
            payload = self._request_payload()
            question = "Confirm this FinancePeriod settlement? Confirmed settlements close the period for normal ledger mutation."
            if self._unclassified_count:
                question = (
                    f"Còn {self._unclassified_count} khoản thu chưa phân loại hóa đơn. Sau khi chốt "
                    "không sửa được nữa, trừ khi mở lại kỳ. Để phân loại trước, bấm No rồi vào "
                    f"trang Income, lọc Hóa đơn: Chưa phân loại.\n\n{question}"
                )
            answer = QMessageBox.question(
                self,
                "Confirm Settlement",
                question,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            with based_on(self._version):
                self._version = yield lambda: self._settlement_service.confirm(**payload)
        except Exception as exc:
            self._write_failed(exc, "Chưa chốt sổ", payload)
            return
        self.settlement_changed.emit()

    @in_background("Đang mở lại…", done="Đã mở lại")
    def _reopen(self) -> None:
        reason, accepted = QInputDialog.getText(
            self,
            "Reopen Settlement",
            "Reason *:",
        )
        if not accepted:
            return
        self._forget_unsaved()
        try:
            yield lambda: self._settlement_service.reopen(
                target_date=self._target_date,
                reason=reason,
            )
        except Exception as exc:
            self._write_failed(exc, "Chưa mở lại kỳ", None)
            return
        self.settlement_changed.emit()

    def _apply_write_state(self) -> None:
        is_draft = self._loaded_status == "DRAFT"
        save_capability = (
            Capability.FINANCE_SETTLEMENT_CREATE
            if self._loaded_id is None
            else Capability.FINANCE_SETTLEMENT_UPDATE
        )
        editable = can_mutate(
            write_enabled=self._write_enabled,
            capability=save_capability,
            domain_allowed=is_draft,
        )
        confirmable = editable and has_capability(
            Capability.FINANCE_SETTLEMENT_CONFIRM
        )
        reopenable = can_mutate(
            write_enabled=self._write_enabled,
            capability=Capability.FINANCE_SETTLEMENT_REOPEN,
            domain_allowed=self._loaded_status == "CONFIRMED",
        )
        for widget in (self.opening_cash, self.opening_bank):
            widget.setEnabled(editable and self._opening_source == MANUAL)
        for widget in (
            self.actual_cash,
            self.actual_bank,
            self.comment_edit,
        ):
            widget.setEnabled(editable)
        self.save_btn.setEnabled(editable)
        self.confirm_btn.setEnabled(confirmable and not self._confirm_obstacle)
        self.reopen_btn.setVisible(self._loaded_status == "CONFIRMED")
        self.reopen_btn.setEnabled(reopenable and not self._reopen_obstacle)
        closed = PERIOD_CLOSED_TEXT if self._loaded_status == "CONFIRMED" else ""
        restrict(self.save_btn, "FinancialSettlementService.save_draft", unavailable=closed)
        restrict(self.confirm_btn, "FinancialSettlementService.confirm",
                 unavailable=closed or self._confirm_obstacle)
        restrict(self.reopen_btn, "FinancialSettlementService.reopen",
                 unavailable=self._reopen_obstacle)

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self._apply_write_state()
