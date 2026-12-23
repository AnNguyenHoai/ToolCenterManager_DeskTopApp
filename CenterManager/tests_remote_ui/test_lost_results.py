"""Issue #64: a change that was saved is never reported as not saved, nor saved twice."""

from __future__ import annotations

from decimal import Decimal

import pytest
from PySide6.QtWidgets import QApplication, QInputDialog, QLabel
from sqlalchemy import select

from centermanager.models.parent import Parent
from centermanager.models.tuition_adjustment import TuitionAdjustment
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
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(lambda *a, **k: ("CASH", True)))
    monkeypatch.setattr(QInputDialog, "getMultiLineText",
                        staticmethod(lambda *a, **k: (entered["reason"], True)))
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

    # Its outcome is known now, so the same content is a new command.
    press()
    entered["reason"] = "Another reason"
    press()
    assert [reason for reason, _ in _adjustments(broken)] == [
        "Overpaid", "Overpaid", "Another reason"
    ]
    assert broken.messages == []
