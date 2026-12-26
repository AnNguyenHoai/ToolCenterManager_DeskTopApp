"""TECH-106g (D-016): screens with amounts the server withheld (``None``)."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel, QMessageBox

import centermanager.models  # noqa: F401
from centermanager.models.timeline_event import TimelineEvent
from centermanager.ui.class_workspace import class_enrollment_dialog
from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.enrollment_transfer_dialog import EnrollmentTransferDialog
from centermanager.ui.timeline import TimelineWidget

SOURCE = SimpleNamespace(id=7, student_id=1, class_id=10, class_name="CLS001")
TARGET = SimpleNamespace(id=20, name="CLS002", course="Scratch", status="ACTIVE")


class _Transfers:
    def __init__(self, credit, overridden=False) -> None:
        self.credit = credit
        self.overridden = overridden
        self.commands: list[dict] = []

    def preview(self, _source, _target) -> dict:
        return {
            "source_balance": None if self.credit is None else -self.credit,
            "available_prepaid_credit": self.credit,
            "agreed_course_fee": Decimal("800000"),
            "enrolled_from_session": 3, "enrolled_until_session": 8,
            "discount_amount": Decimal("160000"), "net_course_fee": Decimal("640000"),
            "source_fee_overridden": self.overridden,
        }

    def transfer(self, source, target, **command) -> None:
        self.commands.append({"source": source, "target": target, **command})


def _transfer_dialog(qtbot, credit, overridden=False):
    transfers = _Transfers(credit, overridden)
    classes = SimpleNamespace(
        get_student_enrollments=lambda _student: [], list_classes=lambda: [TARGET]
    )
    dialog = EnrollmentTransferDialog(transfers, classes, SOURCE)
    qtbot.addWidget(dialog)
    dialog.target_combo.setCurrentIndex(1)
    dialog.reason_input.setPlainText("Level")
    dialog.show()
    return dialog, transfers


def test_transfer_dialog_moves_the_whole_credit_when_it_is_withheld(qtbot) -> None:
    dialog, transfers = _transfer_dialog(qtbot, None)

    for hidden in (dialog.credit_input, dialog.source_balance_label, dialog.available_credit_label):
        assert not hidden.isVisible()
    assert dialog.full_credit_label.isVisible()
    assert dialog.full_credit_label.text() == (
        "Toàn bộ số dư trả trước (nếu có) sẽ được chuyển theo"
    )
    assert "800,000 VND" in dialog.target_fee_label.text()
    dialog.transfer_button.click()
    assert transfers.commands == [
        {"source": 7, "target": 20, "reason": "Level", "transfer_all_credit": True}
    ]


@pytest.mark.parametrize("credit", [Decimal("250000"), Decimal("0")])
def test_transfer_dialog_is_unchanged_when_the_credit_is_visible(qtbot, credit) -> None:
    dialog, transfers = _transfer_dialog(qtbot, credit)

    assert dialog.credit_input.isVisible() and not dialog.full_credit_label.isVisible()
    assert dialog.available_credit_label.text() == f"{credit:,.0f} VND"
    dialog.transfer_button.click()
    assert transfers.commands == [
        {"source": 7, "target": 20, "reason": "Level", "transferred_credit": credit}
    ]
    assert type(transfers.commands[0]["transferred_credit"]) is Decimal


def test_transfer_dialog_sends_the_exact_balance_or_the_entered_amount(qtbot) -> None:
    credit = Decimal("250000.6667")
    dialog, transfers = _transfer_dialog(qtbot, credit)
    dialog._submit()
    dialog.credit_input.setValue(1000)
    dialog._submit()
    sent = [command["transferred_credit"] for command in transfers.commands]
    assert sent == [credit, Decimal("1000")]
    assert {type(value) for value in sent} == {Decimal}


@pytest.mark.parametrize("credit", [Decimal("250000"), None])
@pytest.mark.parametrize("overridden", [False, True])
def test_transfer_dialog_shows_the_kept_discount(qtbot, credit, overridden) -> None:
    """BUG-024: also to a user who may not see the balances."""
    dialog, _ = _transfer_dialog(qtbot, credit, overridden)
    assert dialog.kept_discount_label.text() == "160,000 VND"
    assert dialog.net_fee_label.text() == "640,000 VND"
    assert dialog.override_label.isVisible() is overridden
    dialog.target_combo.setCurrentIndex(0)
    assert dialog.kept_discount_label.text() == dialog.net_fee_label.text() == "—"
    assert not dialog.override_label.isVisible()


def test_timeline_shows_a_payment_without_its_withheld_details(qtbot) -> None:
    now = datetime(2026, 1, 1, 8)
    widget = TimelineWidget()
    qtbot.addWidget(widget)
    widget.set_events([
        TimelineEvent(id=2, student_id=1, event_type="IncomeCreated", title="Income Recorded",
                      description=None, metadata_json=None, created_at=now),
        TimelineEvent(id=1, student_id=1, event_type="NoteAdded", title="Note added",
                      description="Kept", created_at=now - timedelta(hours=1)),
    ])
    texts = [label.text() for label in widget.findChildren(QLabel)]
    assert "Income Recorded" in texts and "Kept" in texts
    assert "None" not in texts


@pytest.mark.parametrize(("total", "shown"), [(None, "—"), (Decimal("543219"), "543,219")])
def test_duplicate_review_shows_a_dash_for_a_withheld_total(monkeypatch, qtbot, total, shown) -> None:
    texts: list[str] = []

    class _Box(QMessageBox):
        def exec(self) -> int:
            texts.append(self.text())
            return 0

    monkeypatch.setattr(class_enrollment_dialog, "QMessageBox", _Box)
    candidate = SimpleNamespace(
        student_name="Student A", class_name="CLS001", canonical_enrollment_id=2,
        duplicate_enrollment_id=1, canonical_range=(1, 10), duplicate_effective_range=(1, 2),
        tuition_income_count=1, tuition_income_total=total, blockers=(),
    )
    monkeypatch.setattr(ClassEnrollmentDialog, "_load_data", lambda _self: None)
    classes = SimpleNamespace(find_legacy_enrollment_duplicates=lambda _class_id: [candidate])
    writer = SimpleNamespace(ensure_write=lambda: True)
    dialog = ClassEnrollmentDialog(classes, 10, writer, SimpleNamespace())
    qtbot.addWidget(dialog)

    dialog._repair_legacy_duplicates()

    assert len(texts) == 1
    assert f"Active tuition amount: {shown}\n" in texts[0]
    assert "Tuition Income rows to re-attribute: 1" in texts[0]
