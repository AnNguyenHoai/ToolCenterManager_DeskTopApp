"""Issue #127: "Enroll in class" on the student profile for a student who left that class."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import (
    QApplication, QDialogButtonBox, QInputDialog, QLabel, QMessageBox, QPushButton,
)

from centermanager.models.enrollment import Enrollment
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT
from centermanager.ui.student_workspace.enrollment_pricing_dialog import EnrollmentPricingDialog


class _Answers:
    """Answers the restore question, the reason and the tuition terms, in this order."""

    def __init__(self, monkeypatch, choice: str = "", reason: str | None = "By mistake") -> None:
        self.asked: list[str] = []
        self.offered: list[str] = []
        self.priced: list[int] = []
        self.choice, self.reason = choice, reason
        answers = self

        def choose(box) -> int:
            answers.asked.append(box.text())
            next(item for item in box.findChildren(QPushButton)
                 if item.text().replace("&", "") == answers.choice).click()
            return 0

        def enter(*_args, text: str = "", **_kwargs):
            answers.offered.append(text)
            return text or answers.reason or "", answers.reason is not None

        def accept(dialog) -> int:
            answers.priced.append(dialog._class_id)
            dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
            return dialog.result()

        monkeypatch.setattr(QMessageBox, "exec", choose)
        monkeypatch.setattr(QInputDialog, "getText", enter)
        monkeypatch.setattr(EnrollmentPricingDialog, "exec", accept)


def _press(window, class_id: int | None = None):
    page = window.open_student(window.ids.withdrawn)
    page.tab_widget.setCurrentWidget(page.enrollment_tab)
    widget = page.enrollment_widget
    combo = widget.class_combo
    combo.setCurrentIndex(combo.findData(class_id or window.ids.class_))
    assert widget.enroll_btn.isEnabled()
    widget.enroll_btn.click()
    QApplication.processEvents()
    return widget


def _statuses(window) -> list[str]:
    with window.factory() as db:
        rows = db.query(Enrollment).filter_by(
            student_id=window.ids.withdrawn, class_id=window.ids.class_)
        return [row.status for row in rows.order_by(Enrollment.id)]


@pytest.mark.parametrize("role", ["reception", "teacher"])
def test_others_are_referred_to_a_manager_before_the_terms(desktop, monkeypatch, role) -> None:
    window = desktop(role)
    answers = _Answers(monkeypatch)
    _press(window)
    (shown,) = [item for item in window.window.findChildren(QLabel)
                if item.isVisible() and "từng học rồi nghỉ lớp" in item.text()]
    assert "nhờ quản lý" in shown.text() and "enrollment.manage" not in shown.text()
    assert shown.height() >= shown.heightForWidth(shown.width())
    assert [item for item in window.window.findChildren(QLabel)
            if item.isVisible() and item.text() == "Cần quản lý xử lý"]
    assert answers.asked == answers.priced == [] and _statuses(window) == ["WITHDRAWN"]
    assert window.messages == []


def test_others_still_enroll_the_student_in_another_class(desktop, monkeypatch) -> None:
    window = desktop("reception")
    answers = _Answers(monkeypatch)
    _press(window, window.ids.target_class)
    assert answers.priced == [window.ids.target_class]
    assert answers.asked == [] and window.messages == []


def test_a_manager_restores_the_old_enrollment(desktop, monkeypatch) -> None:
    window = desktop("manager")
    answers = _Answers(monkeypatch, "Khôi phục ghi danh cũ")
    widget = _press(window)
    # Session 3 was taught during the absence.
    assert "1 buổi đã dạy" in answers.asked[0] and "(buổi 3)" in answers.asked[0]
    assert _statuses(window) == ["ACTIVE"]
    assert answers.priced == [] and window.messages == []
    assert widget.class_combo.findData(window.ids.class_) == -1


def test_a_manager_makes_a_new_enrollment_on_purpose(desktop, monkeypatch) -> None:
    window = desktop("manager")
    answers = _Answers(monkeypatch, "Tạo ghi danh mới")
    _press(window)
    assert answers.priced == [window.ids.class_] and answers.offered == []
    assert _statuses(window) == ["WITHDRAWN", "ACTIVE"] and window.messages == []


@pytest.mark.parametrize(("choice", "reason"), [("Hủy", "By mistake"), ("Khôi phục ghi danh cũ", None)])
def test_cancelling_saves_nothing(desktop, monkeypatch, choice, reason) -> None:
    window = desktop("manager")
    answers = _Answers(monkeypatch, choice, reason)
    before = window.database.fingerprint()
    _press(window)
    assert len(answers.asked) == 1 and answers.priced == []
    assert window.database.fingerprint() == before and window.messages == []


def test_a_refusal_of_the_server_names_no_permission(desktop, monkeypatch) -> None:
    """The student was withdrawn after the screen had looked."""
    window = desktop("reception")
    answers = _Answers(monkeypatch)
    bands = []
    window.student.feedback_controller.feedback_requested.connect(bands.append)
    monkeypatch.setattr(
        type(window.window._class_service), "get_latest_restorable_enrollment",
        lambda *_args: None, raising=False,
    )
    _press(window)
    (shown,) = bands
    assert shown.title == "Cần quản lý xử lý" and "nhờ quản lý" in shown.message
    assert "enrollment.manage" not in shown.message
    assert answers.priced == [window.ids.class_] and _statuses(window) == ["WITHDRAWN"]


@pytest.mark.parametrize("problem", ["connection", "lost answer"])
def test_the_reason_is_kept_when_the_restore_is_not_confirmed(broken, monkeypatch, problem) -> None:
    answers = _Answers(monkeypatch, "Khôi phục ghi danh cũ", "Moved back")
    first = QInputDialog.getText

    def enter(*args, **kwargs):
        if not answers.offered:
            (broken.lose_connection if problem == "connection" else broken.lose_answers_of_writes)()
        return first(*args, **kwargs)

    monkeypatch.setattr(QInputDialog, "getText", enter)
    widget = _press(broken)
    assert broken.messages == [] and broken.bands == []
    if problem == "lost answer":
        assert broken.unknown == [OUTCOME_UNKNOWN_TEXT] and _statuses(broken) == ["ACTIVE"]
        return
    assert broken.window.connection_banner.isVisible() and _statuses(broken) == ["WITHDRAWN"]
    broken.restore_connection()
    widget.enroll_btn.click()
    QApplication.processEvents()
    assert answers.offered == ["", "Moved back"]
    assert broken.saved == ["ClassService.restore_student"] and _statuses(broken) == ["ACTIVE"]
