"""BUG-033 in client-server mode: the profile form asks, then the account is locked."""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

from centermanager.models.employee import Employee
from centermanager.models.user import User


def _stored(window) -> tuple[str, bool]:
    with window.factory() as db:
        employee = db.get(Employee, window.ids.employee)
        return employee.employment_status, db.get(User, employee.user_id).is_active


def test_the_form_asks_before_it_locks_the_account(desktop, monkeypatch) -> None:
    window = desktop("manager")
    profile = window.open_employee(window.ids.employee)
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    asked = []

    def question(_parent, _title, text, *_buttons):
        asked.append(text)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    profile.status.setCurrentText("Đã nghỉ việc")

    profile.save_btn.click()
    assert _stored(window) == ("ACTIVE", True)

    profile.save_btn.click()
    assert _stored(window) == ("TERMINATED", False)
    assert len(asked) == 2
    for part in ("“staff_b”", "phiên đang mở", "quản trị viên kích hoạt lại"):
        assert part in asked[0]

    # Back at work: saved without a question, and the account stays locked.
    profile.status.setCurrentText("Đang làm việc")
    profile.save_btn.click()
    assert _stored(window) == ("ACTIVE", False)
    assert len(asked) == 2


def test_the_form_says_why_the_last_administrator_stays(desktop) -> None:
    window = desktop("manager")
    with window.factory.begin() as db:
        admins = db.query(User).filter(User.role.has(name="admin"))
        role_id = admins.first().role_id
        for user in admins:
            user.is_active = False
        db.get(User, db.get(Employee, window.ids.employee).user_id).role_id = role_id
    profile = window.open_employee(window.ids.employee)
    profile.status.setCurrentText("Đã nghỉ việc")
    window.messages.clear()

    profile.save_btn.click()

    assert _stored(window) == ("ACTIVE", True)
    assert profile.status.currentText() == "Đã nghỉ việc"
    shown = " ".join(text for _title, text in window.messages)
    shown += " ".join(profile.unsaved_line._label.text().split("\n"))
    assert "quản trị viên cuối cùng" in shown
