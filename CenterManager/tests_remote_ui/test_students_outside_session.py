"""BUG-042 (Issue #139): the sheet names who is missing from it; the terms start without a gap."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QDialogButtonBox

from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.session import Session
from centermanager.ui.session.session_attendance_widget import SessionAttendanceWidget
from centermanager.ui.student_workspace.enrollment_pricing_dialog import EnrollmentPricingDialog


@pytest.fixture
def ran_out(desktop):
    """The last session was taught, but the contract of the student ended one session before."""
    def open_as(username: str, window=None):
        window = window or desktop(username)
        with window.factory.begin() as db:
            contract = db.get(Enrollment, window.ids.enrollment)
            lessons = db.query(Session).filter_by(class_id=window.ids.class_).order_by(
                Session.session_number).all()
            last = lessons[-1]
            for lesson in lessons[-2:]:
                lesson.status = "Completed"
                lesson.scheduled_date = lesson.actual_date = window.ids.lesson_day
            contract.enrolled_until_session = last.session_number - 1
            contract.planned_sessions = (
                contract.enrolled_until_session - contract.enrolled_from_session + 1)
            db.get(Class, window.ids.class_).planned_sessions = last.session_number + 9
            window.last = last.session_number
            window.last_id = last.id
            window.student_name = contract.student.full_name
        return window

    return open_as


def _sheet(window, session_id: int) -> SessionAttendanceWidget:
    shell = window.window
    sheet = SessionAttendanceWidget(
        shell._attendance_service, shell._class_service, write_guard=lambda: True)
    _show(window, sheet, session_id)
    return sheet


def _show(window, sheet, session_id: int) -> None:
    sheet.show_sheet(
        session_id, window.ids.class_,
        window.window._attendance_service.get_session_sheet(session_id))


def test_the_sheet_names_who_is_missing_and_why(ran_out) -> None:
    window = ran_out("teacher")
    sheet = _sheet(window, window.last_id)
    text = sheet.outside_warning.text()
    assert not sheet.outside_warning.isHidden()
    assert f"Hết hợp đồng ở buổi {window.last - 1}: " in text and window.student_name in text
    _show(window, sheet, window.ids.session)
    assert window.student_name not in sheet.outside_warning.text()
    assert window.messages == []


def test_an_empty_sheet_points_to_the_reason(ran_out) -> None:
    window = ran_out("teacher")
    with window.factory.begin() as db:
        for row in db.query(Enrollment).filter(
            Enrollment.class_id == window.ids.class_, Enrollment.id != window.ids.enrollment
        ):
            row.withdrawn_from_session, row.status = row.enrolled_from_session, "WITHDRAWN"
    sheet = _sheet(window, window.last_id)
    assert sheet.table.item(0, 0).text() == (
        "Không có học sinh nào thuộc buổi này. Xem lý do bên dưới.")
    assert not sheet.outside_warning.isHidden() and sheet.outside_note.isHidden()


def test_a_session_before_the_student_joined_is_only_a_note(ran_out) -> None:
    window = ran_out("teacher")
    with window.factory.begin() as db:
        row = db.get(Enrollment, window.ids.enrollment)
        row.enrolled_from_session = row.enrolled_until_session = window.last + 1
    sheet = _sheet(window, window.last_id)
    assert window.student_name not in sheet.outside_warning.text()
    assert f"Vào học từ buổi {window.last + 1}: " in sheet.outside_note.text()
    assert not sheet.outside_note.isHidden()


def test_the_next_contract_starts_after_the_old_one_and_says_what_it_charges(ran_out) -> None:
    window = ran_out("reception")
    service = window.window._enrollment_service
    service.complete(window.ids.enrollment)
    dialog = EnrollmentPricingDialog(
        service, window.ids.class_, student_ids=[window.ids.student])
    assert dialog.start_session.value() == window.last
    assert dialog.start_note.text() == f"1 buổi đã dạy sẽ tính học phí ngay: {window.last}."
    dialog.start_session.setValue(window.last + 1)
    assert dialog.start_note.isHidden()
    assert dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled()

    with_others = EnrollmentPricingDialog(
        service, window.ids.class_, student_ids=[window.ids.student, window.ids.withdrawn])
    assert with_others.start_session.value() == window.last + 1
    assert "Hãy ghi danh riêng" in with_others.start_note.text()
