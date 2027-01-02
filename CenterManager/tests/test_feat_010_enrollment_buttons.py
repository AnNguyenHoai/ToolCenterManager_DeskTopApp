"""Issue #98: in local mode the screens lock what enrollment.manage protects, and say why."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox, QPushButton, QWidget

from centermanager.core.current_user import CurrentUserContext
from centermanager.ui.class_workspace import class_enrollment_dialog
from centermanager.ui.class_workspace.class_detail_page import ClassDetailPage
from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.edit_access import NOT_PERMITTED_TEXT
from centermanager.ui.student_workspace.enrollment_widget import EnrollmentWidget


def _user(*permissions: str):
    return SimpleNamespace(id=1, username="u", role=SimpleNamespace(name="custom"), permissions=set(permissions))


STAFF = _user("student.view", "student.update")
MANAGER = _user("student.view", "student.update", "enrollment.manage")


def _enrollment(paused: bool = False):
    freezes = [SimpleNamespace(is_open=True, start_session=2, end_session=None, reason="Travel")] if paused else []
    return SimpleNamespace(
        id=5, class_id=7, class_name="CLS007", course_name=None, teacher_name=None, level=None, status="ACTIVE",
        start_date=None, end_date=None, freezes=freezes, enrolled_from_session=1, enrolled_until_session=4,
    )


@pytest.mark.parametrize("user, paused, editing, enabled", [
    (MANAGER, False, True, {"Chuyển lớp", "Tạm dừng học phí", "Hoàn thành khóa", "Cho nghỉ"}),
    (MANAGER, True, True, {"Tính lại học phí"}),
    (MANAGER, False, False, set()),
    (STAFF, False, True, {"Hoàn thành khóa", "Cho nghỉ"}),
    (STAFF, True, True, set()),
])
def test_the_student_profile_locks_them(qapplication_session, user, paused, editing, enabled) -> None:
    with CurrentUserContext(user):
        widget = EnrollmentWidget(
            SimpleNamespace(get_student_history=lambda _id: [_enrollment(paused)]),
            SimpleNamespace(list_classes=lambda: []), None, None, None,
        )
        widget.set_write_enabled(editing)
        widget.set_student(1)
        buttons = {button.text(): button for button in widget.findChildren(QPushButton)}
    money = {"Hoàn học phí", "Giảm học phí"}  # follow finance permissions, not this one
    managed = ("Chuyển lớp", "Tạm dừng học phí", "Tính lại học phí")
    shown = {name for name, button in buttons.items()
             if button.isEnabled() and name in {*managed, "Hoàn thành khóa", "Cho nghỉ"} - money}
    assert shown == enabled
    for name in managed:
        assert (buttons[name].toolTip() == NOT_PERMITTED_TEXT) is (user is STAFF), name
    assert buttons["Cho nghỉ"].toolTip() != NOT_PERMITTED_TEXT
    widget.deleteLater()


@pytest.mark.parametrize("user", [MANAGER, STAFF])
def test_the_class_page_locks_the_transfer(qapplication_session, user) -> None:
    with CurrentUserContext(user):
        host = QWidget()
        page = SimpleNamespace(
            _write_enabled=True, _archived_read_only=False, _can_manage_teacher_assignments=lambda: False,
            teacher_container=QWidget(), student_container=host,
            contract_strip=SimpleNamespace(action_button=QPushButton()),
        )
        for text, needs in (("Chuyển lớp", "enrollment.manage"), ("Cho nghỉ", None)):
            button = QPushButton(text, host)
            button.setProperty("rpcMethods", ["X.y"])
            button.setProperty("needs", needs)
        ClassDetailPage._apply_dynamic_write_state(page)
    states = {button.text(): button.isEnabled() for button in host.findChildren(QPushButton)}
    assert states == {"Chuyển lớp": user is MANAGER, "Cho nghỉ": True}


class _Classes:
    """Student 1 left this class before; student 2 never attended it."""

    def __init__(self) -> None:
        self.enrolled: list[int] = []
        self.restored: list[int] = []

    def list_active_students(self):
        return [SimpleNamespace(id=n, full_name=f"Student {n}", student_code=f"HS{n}") for n in (1, 2)]

    def get_class_with_details(self, _class_id):
        return SimpleNamespace(id=7)

    def get_enrolled_students(self, _class_id):
        return []

    def get_latest_restorable_enrollment(self, _class_id, student_id):
        return SimpleNamespace(id=9, student_id=1) if student_id == 1 else None

    def enroll_student(self, _class_id, student_id, **_terms):
        self.enrolled.append(student_id)

    def restore_student(self, _class_id, student_id, _enrollment_id, *, reason):
        self.restored.append(student_id)


@pytest.fixture
def enroll_all(qapplication_session, monkeypatch):
    """Choose both students and press the button as ``user``; what was stored and shown."""
    class Pricing:
        def __init__(self, *_args, **_kwargs) -> None: ...

        def exec(self):
            return class_enrollment_dialog.QDialog.DialogCode.Accepted

        def enrollment_kwargs(self):
            return {}

    monkeypatch.setattr(class_enrollment_dialog, "EnrollmentPricingDialog", Pricing)
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _parent, _title, message: shown.append(message))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[2:])))

    def run(user, answer: str = "cancel"):
        classes = _Classes()
        with CurrentUserContext(user):
            dialog = ClassEnrollmentDialog(
                classes, 7, SimpleNamespace(ensure_write=lambda: True), SimpleNamespace(notify=lambda *_a: None)
            )
            asked: list = []
            monkeypatch.setattr(
                dialog, "_ask_existing_enrollment_action", lambda item: asked.append(item.id) or answer
            )
            assert dialog.enroll_btn.isEnabled()
            dialog.available_list.selectAll()
            dialog.enroll_btn.click()
        left = [dialog.available_list.item(row).text() for row in range(dialog.available_list.count())]
        dialog.deleteLater()
        return classes, asked, left, shown

    return run


def test_a_former_student_is_left_to_the_manager(enroll_all) -> None:
    classes, asked, left, shown = enroll_all(STAFF)
    assert classes.enrolled == [2] and classes.restored == [] and asked == []
    assert left == ["Student 1 (HS1)"]
    (message,) = shown
    assert "• Student 1 (HS1)" in message and "Student 2" not in message
    assert "nhờ quản lý" in message


@pytest.mark.parametrize("answer, enrolled", [("cancel", [2]), ("new", [1, 2])])
def test_a_manager_is_asked_as_before(enroll_all, answer, enrolled) -> None:
    classes, asked, _left, shown = enroll_all(MANAGER, answer)
    assert classes.enrolled == enrolled and asked == [9] and shown == []
