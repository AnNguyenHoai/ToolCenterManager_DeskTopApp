"""Issue #64: a change that was saved is never reported as not saved, nor saved twice."""

from __future__ import annotations

from decimal import Decimal

import pytest
from PySide6.QtWidgets import QApplication, QInputDialog, QLabel
from sqlalchemy import func, select

from centermanager.models.income import Income
from centermanager.models.parent import Parent
from centermanager.models.tuition_adjustment import TuitionAdjustment
from centermanager.ui.design_system.feedback import FeedbackTone
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT
from centermanager.wire import WireEncodeError, encode
from test_unsaved_line import _dispose, _lines, _open


@pytest.fixture
def unencodable(monkeypatch):
    """Names of the classes whose results the server saves but cannot send."""
    names: set[str] = set()

    def encode_result(value, **kwargs):
        if type(value).__name__ in names:
            raise WireEncodeError("forced")
        return encode(value, **kwargs)

    monkeypatch.setattr("centermanager_server.app.wire_encode", encode_result)
    return names


def test_a_form_does_not_say_not_saved_when_only_the_result_is_lost(broken, unencodable) -> None:
    form, dialog = _open(broken, "add parent")
    unencodable.add("Parent")
    form.save(dialog)
    QApplication.processEvents()

    with broken.factory() as db:
        assert len(db.scalars(select(Parent).where(Parent.name == "Parent New")).all()) == 1
    assert _lines(dialog) == [OUTCOME_UNKNOWN_TEXT]
    shown = "\n".join(
        label.text() for label in dialog.findChildren(QLabel) if label.isVisible()
    ).lower()
    assert "chưa lưu" not in shown and "not saved" not in shown
    assert broken.unknown == [OUTCOME_UNKNOWN_TEXT]
    _dispose(dialog)


def _adjustments(broken) -> list[tuple[str, Decimal]]:
    with broken.factory() as db:
        return [
            (row.reason, row.amount)
            for row in db.scalars(select(TuitionAdjustment).order_by(TuitionAdjustment.id))
        ]


@pytest.mark.parametrize("lost", ["answer", "result"])
@pytest.mark.parametrize("action", ["_refund", "_credit_adjustment"])
def test_pressing_again_after_an_unknown_outcome_saves_once(
    broken, unencodable, monkeypatch, action, lost
) -> None:
    entered = {"amount": 1000.0, "reason": "Overpaid"}
    monkeypatch.setattr(QInputDialog, "getDouble",
                        staticmethod(lambda *a, **k: (entered["amount"], True)))
    monkeypatch.setattr(QInputDialog, "getText",
                        staticmethod(lambda *a, **k: (str(entered["amount"]), True)))
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(
        lambda _parent, _title, _label, items, *_: (items[-1], True)))
    monkeypatch.setattr(QInputDialog, "getMultiLineText",
                        staticmethod(lambda *a, **k: (entered["reason"], True)))
    if action == "_refund":
        # Only tuition that has not been learned can be refunded (D-021).
        with broken.factory.begin() as db:
            db.add(Income(
                student_id=broken.ids.student, class_id=broken.ids.class_,
                enrollment_id=broken.ids.enrollment, amount=Decimal("500000"),
                income_type="Tuition", payment_method="CASH",
                payment_date=broken.ids.lesson_day, status="ACTIVE",
            ))
    page = broken.open_student(broken.ids.student)
    page.tab_widget.setCurrentWidget(page.enrollment_tab)
    widget = page.enrollment_widget
    enrollment = next(
        item for item in broken.window._enrollment_service.get_student_history(broken.ids.student)
        if item.id == broken.ids.enrollment
    )

    def press() -> None:
        getattr(widget, action)(enrollment)
        QApplication.processEvents()

    if lost == "answer":
        broken.lose_answers_of_writes()
    else:
        unencodable.add("TuitionAdjustment")
    press()
    assert broken.unknown == [OUTCOME_UNKNOWN_TEXT]
    assert len(_adjustments(broken)) == 1

    unencodable.clear()
    broken.restore_connection()
    press()
    assert len(broken.saved) == 1, "the server answered the second attempt"
    assert len(_adjustments(broken)) == 1
    # Not "recorded": that would read as a second refund.
    (told,) = broken.bands
    assert told.tone is FeedbackTone.INFO
    assert "đã được lưu ở lần bấm trước" in told.message and "1,000 VND" in told.message
    broken.bands.clear()

    # Its outcome is known now, so the same content is a new command.
    press()
    entered["reason"] = "Another reason"
    press()
    assert [band.tone for band in broken.bands] == [FeedbackTone.SUCCESS] * 2
    assert [reason for reason, _ in _adjustments(broken)] == [
        "Overpaid", "Overpaid", "Another reason"
    ]
    assert broken.messages == []


def test_a_tuition_credit_saved_before_is_not_reported_as_a_second_one(broken) -> None:
    form, dialog = _open(broken, "add tuition credit only")
    broken.lose_answers_of_writes()
    form.save(dialog)
    QApplication.processEvents()
    assert _lines(dialog) == [OUTCOME_UNKNOWN_TEXT] and dialog.isVisible()

    broken.restore_connection()
    form.save(dialog)
    QApplication.processEvents()
    ((title, text),) = broken.messages
    assert title == "Đã lưu trước đó" and "đã được lưu ở lần bấm trước" in text
    assert "3,000 VND" in text and not dialog.isVisible()
    assert _adjustments(broken) == [("Sibling", Decimal("3000"))]


def test_an_income_whose_answer_was_lost_is_saved_once(broken) -> None:
    form, dialog = _open(broken, "add tuition")
    with broken.factory() as db:
        before = db.scalar(select(func.count()).select_from(Income))
    broken.lose_answers_of_writes()
    form.save(dialog)
    QApplication.processEvents()
    broken.restore_connection()
    form.save(dialog)
    QApplication.processEvents()
    assert broken.saved == ["IncomeService.create_income"] and not dialog.isVisible()
    with broken.factory() as db:
        assert db.scalar(select(func.count()).select_from(Income)) == before + 1
