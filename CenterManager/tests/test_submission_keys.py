"""Issue #64: a repeated refund or credit with the same content keeps its key."""
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from centermanager.client import WriteOutcomeUnknown
from centermanager.core.clock import get_clock, set_clock, zoned_clock
from centermanager.services.tuition_adjustment_service import TuitionAdjustmentValidationError
from centermanager.ui.student_workspace import enrollment_widget
from centermanager.ui.submission_keys import SubmissionKeys


@pytest.fixture
def at():
    installed = get_clock()

    def choose(*wall_time: int) -> None:
        instant = datetime(*wall_time, tzinfo=timezone.utc)
        set_clock(zoned_clock(timezone.utc, lambda: instant))

    yield choose
    set_clock(installed)


def test_the_same_content_keeps_its_key_and_date_until_settled(at):
    keys = SubmissionKeys()
    at(2026, 12, 5, 23, 59)
    first = keys.begin("ui-refund", 1, 100.0, "CASH", "Overpaid")
    at(2026, 12, 6, 0, 1)
    assert keys.begin("ui-refund", 1, 100.0, "CASH", "Overpaid") == first
    assert first[1] == date(2026, 12, 5)

    keys.settle("ui-refund", 1, 100.0, "CASH", "Overpaid")
    key, day = keys.begin("ui-refund", 1, 100.0, "CASH", "Overpaid")
    assert key != first[0] and day == date(2026, 12, 6)


@pytest.mark.parametrize("other", [
    ("ui-refund", 2, 100.0, "CASH", "Overpaid"),
    ("ui-refund", 1, 100.5, "CASH", "Overpaid"),
    ("ui-refund", 1, 100.0, "BANK", "Overpaid"),
    ("ui-refund", 1, 100.0, "CASH", "Moved away"),
])
def test_other_content_gets_another_key(other):
    keys = SubmissionKeys()
    first, _ = keys.begin("ui-refund", 1, 100.0, "CASH", "Overpaid")
    assert keys.begin(*other)[0] != first


class _Adjustments:
    def __init__(self) -> None:
        self.keys, self.error = [], None

    def preview(self, _enrollment_id):
        return {"refundable_amount": 500, "cash_collected": 500, "credit_balance": 0,
                "accrued_tuition": 0, "credit_reversed": 0}

    def refund(self, *_args, idempotency_key, **_kwargs):
        self.keys.append(idempotency_key)
        if self.error is not None:
            raise self.error

    credit_adjustment = refund


@pytest.mark.parametrize("action", ["_refund", "_credit_adjustment"])
def test_only_an_unknown_outcome_keeps_the_key(qtbot, monkeypatch, action):
    class Dialogs:
        getDouble = staticmethod(lambda *a, **k: (100.0, True))
        getText = staticmethod(lambda *a, **k: ("100", True))
        # The last item: BANK for the wallet, a real answer for the invoice.
        getItem = staticmethod(lambda _parent, _title, _label, items, *_: (items[-1], True))
        getMultiLineText = staticmethod(lambda *a, **k: ("Overpaid", True))

    class Feedback:
        warning = success = system_error = info = lambda *a, **k: None

    class Classes:
        def __getattr__(self, _name):
            return lambda *a, **k: []

    monkeypatch.setattr(enrollment_widget, "QInputDialog", Dialogs)
    service = _Adjustments()
    widget = enrollment_widget.EnrollmentWidget(
        Classes(), Classes(), None, service, None, feedback_controller=Feedback()
    )
    qtbot.addWidget(widget)
    widget._write_enabled = True
    enrollment = type("E", (), {"id": 7})()

    for error in (WriteOutcomeUnknown(), None, TuitionAdjustmentValidationError("no"), None):
        service.error = error
        getattr(widget, action)(enrollment)
    lost, repeated, refused, after_refusal = service.keys
    assert lost == repeated
    assert len({repeated, refused, after_refusal}) == 3


@pytest.mark.parametrize(("entries", "amount", "problems"), [
    (["2,100,000.50"], Decimal("2100000.50"), []),
    (["300000"], Decimal("300000"), []),
    # "300.000" could mean 300 or 300,000, so it is asked again.
    (["300.000", "abc", "1,50", "300,000"], Decimal("300000"), ["chưa đúng"] * 3),
    (["0", "2,100,000.51", "0.01"], Decimal("0.01"), ["không quá"] * 2),
    (["abc", None], None, ["chưa đúng"]),
])
def test_the_refund_amount_is_entered_as_a_decimal(monkeypatch, entries, amount, problems):
    labels = []

    def ask(_parent, _title, label, _echo, _text):
        labels.append(label)
        entry = entries[len(labels) - 1]
        return entry or "", entry is not None

    monkeypatch.setattr(enrollment_widget, "QInputDialog", type("D", (), {"getText": staticmethod(ask)}))
    result = enrollment_widget.EnrollmentWidget._ask_refund_amount(None, Decimal("2100000.50"))
    assert result == amount and type(result) is type(amount)
    assert all("2.100.000,50 đ" in label for label in labels)
    assert not labels[0].startswith("Số tiền chưa")
    for label, problem in zip(labels[1:], problems, strict=True):
        assert problem in label
