"""Issue #109: the refund dialog explains the amount and the discount that is taken back."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from centermanager.models.income import Income
from centermanager.ui.student_workspace import enrollment_widget
from tests.test_bug_024_025_026_tuition_rules import _enroll, _pay, _teach, center  # noqa: F401
from tests.test_bug_036_tuition_refund import _credit, _lessons, _reversals


@pytest.fixture
def dialog(center, qtbot, monkeypatch):  # noqa: F811
    """The real widget and service; ``asked`` holds the text of each question."""
    asked, told = [], []

    def answer(value):
        def ask(_parent, _title, label, *_args, **_kwargs):
            asked.append(label)
            return value(), True
        return staticmethod(ask)

    def choose(_parent, _title, label, items, *_args):
        asked.append(label)
        return ("Tiền mặt" if "Tiền mặt" in items else state.invoices.pop(0)), True

    state = SimpleNamespace(amount="750,000", asked=asked, told=told, invoices=["Không hóa đơn"])
    monkeypatch.setattr(enrollment_widget, "QInputDialog", type("Dialogs", (), {
        "getText": answer(lambda: state.amount), "getItem": staticmethod(choose),
        "getMultiLineText": answer(lambda: "Stops"),
    }))

    class Anything:
        def __getattr__(self, _name):
            return lambda *a, **k: []

    class Feedback:
        def __getattr__(self, name):
            return lambda text, **_kwargs: told.append((name, text))

    widget = enrollment_widget.EnrollmentWidget(
        Anything(), Anything(), None, center.adjustments, None, feedback_controller=Feedback()
    )
    qtbot.addWidget(widget)
    widget._write_enabled = True
    state.refund = lambda enrollment_id: widget._refund(SimpleNamespace(id=enrollment_id))
    return state


def test_the_dialog_names_every_figure_and_the_discount_taken_back(center, dialog):  # noqa: F811
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_000_000)
    _credit(center, enrollment_id, 400_000)
    _teach(center, center.ids.old, *_lessons(6))
    dialog.refund(enrollment_id)
    amount, wallet, invoice, _reason = dialog.asked
    for line in ("Tiền thật đã thu (đã trừ các lần hoàn): 2.000.000", "Phần giảm giá: 400.000",
                 "Học phí đã học: 600.000", "Được hoàn tối đa: 1.500.000",
                 "Phần giảm giá bị thu hồi nếu hoàn tối đa: 300.000"):
        assert line in amount
    assert "Hoàn 750.000 đ và thu hồi 150.000 đ giảm giá." in wallet
    assert "hóa đơn" in invoice
    assert [kind for kind, _ in dialog.told] == ["success"]
    assert _reversals(center) == [150_000]


def test_without_a_discount_nothing_is_said_to_be_taken_back(center, dialog):  # noqa: F811
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_400_000)
    dialog.refund(enrollment_id)
    assert "thu hồi" not in "".join(dialog.asked)
    with center.factory() as db:
        assert db.query(Income).filter(Income.amount == -750_000).count() == 1


def test_the_refund_asks_until_an_invoice_answer_is_chosen(center, dialog):  # noqa: F811
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 2_400_000)
    dialog.invoices = ["— Chọn —", "Có hóa đơn"]
    dialog.refund(enrollment_id)
    assert dialog.asked[3].startswith("Chưa chọn")
    with center.factory() as db:
        (refund,) = db.query(Income).filter(Income.amount < 0)
        assert refund.invoice_status == "INVOICED"


def test_a_waiver_is_explained_instead_of_offered(center, dialog):  # noqa: F811
    enrollment_id = _enroll(center)
    _credit(center, enrollment_id, 2_400_000)
    dialog.refund(enrollment_id)
    assert dialog.asked == []
    ((kind, text),) = dialog.told
    assert kind == "info" and "giảm giá không được hoàn bằng tiền" in text
