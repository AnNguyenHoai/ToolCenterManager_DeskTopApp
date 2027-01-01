"""BUG-042 (Issue #139): the notice, the button and the dialog that renew a contract."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from centermanager.core.capabilities import Capability
from centermanager.models.enrollment import Enrollment
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.ui.class_workspace.class_form_dialog import ClassFormDialog
from centermanager.ui.contract_renewal_dialog import ContractRenewalDialog
from centermanager.ui.unsaved_line import UnsavedLine
from test_students_outside_session import _sheet, ran_out  # noqa: F401

BUTTON = "Gia hạn hợp đồng"


def _button(widget, text: str) -> list:
    return [item for item in widget.findChildren(QPushButton) if item.text() == text]


def _row(dialog, student_id: int) -> int:
    return next(n for n, row in enumerate(dialog._rows) if row["student_id"] == student_id)


def _cell(dialog, student_id: int, column: int) -> str:
    return dialog.table.item(_row(dialog, student_id), column).text()


def _active(window) -> list[tuple]:
    with window.factory() as db:
        return [(row.enrolled_from_session, row.enrolled_until_session)
                for row in db.query(Enrollment).filter_by(
                    student_id=window.ids.student, class_id=window.ids.class_, status="ACTIVE")]


@pytest.fixture
def finished(ran_out):  # noqa: F811
    """Every session of the old contract is completed."""
    def open_as(username: str, window=None):
        window = ran_out(username, window)
        with window.factory.begin() as db:
            for row in db.query(Session).filter_by(class_id=window.ids.class_):
                row.status = "Completed"
                row.actual_date = row.scheduled_date = window.ids.lesson_day
        return window

    return open_as


def test_the_class_page_warns_and_renews(finished, monkeypatch) -> None:
    window = finished("reception")
    page = window.open_class(window.ids.class_)
    assert page.contract_label.text().startswith("1 em đã hết hợp đồng")
    listing = window.class_.list_page
    listing.refresh()
    assert "1 em đã hết hợp đồng" in str(listing.data_table.row_data(
        next(n for n, item in enumerate(listing._filtered) if item.id == window.ids.class_)))
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)

    def renew(dialog) -> int:
        student = window.ids.student
        assert not dialog.renew_btn.isEnabled()  # nobody is chosen for the user
        others = [row for row in dialog._rows if row["problem"]]
        assert others and all(row["problem"].startswith("Còn buổi") for row in others)
        for row in others:
            item = dialog.table.item(_row(dialog, row["student_id"]), 0)
            assert not item.flags() & Qt.ItemFlag.ItemIsUserCheckable
        assert _cell(dialog, student, 7) == "—"  # no balance without finance.view
        assert _cell(dialog, student, 6) == f"1 buổi: {window.last}"
        dialog.table.item(_row(dialog, student), 0).setCheckState(Qt.CheckState.Checked)
        assert dialog.renew_btn.text() == "Gia hạn 1 em"
        dialog.renew_btn.click()
        assert _cell(dialog, student, 8).startswith(f"Đã gia hạn: buổi {window.last}–")
        return 0

    monkeypatch.setattr(ContractRenewalDialog, "exec", renew)
    (button,) = _button(page.student_container, BUTTON)
    button.click()
    QApplication.processEvents()
    assert _active(window) == [(window.last, window.last + 9)]
    assert "đã hết" not in page.contract_label.text()


@pytest.mark.parametrize("allowed", [True, False])
def test_the_sheet_leads_to_the_renewal(server, finished, monkeypatch, allowed) -> None:
    if not allowed:  # every seeded role that marks attendance may also enroll
        with server[1].factory.begin() as db:
            role = db.query(Role).filter_by(name="teacher").one()
            role.permissions = [
                item for item in role.permissions if item.name != Capability.STUDENT_UPDATE.value]
    window = finished("teacher")
    sheet = _sheet(window, window.last_id)
    assert sheet.renew_btn.isHidden() is not allowed
    page = window.open_class(window.ids.class_)
    assert bool(_button(page.student_container, BUTTON)) is allowed
    if not allowed:
        return
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(ContractRenewalDialog, "exec", lambda d: d.renew_btn.click() or 0)
    sheet = window.session_window(window.last_id).attendance_widget  # it reads the sheet again
    sheet.renew_btn.click()
    assert sheet.outside_warning.isHidden() and sheet.renew_btn.isHidden()
    assert window.ids.student in {item.id for item in sheet._students}


def test_the_student_profile_lists_only_that_contract(finished, monkeypatch) -> None:
    window = finished("manager")
    page = window.open_student(window.ids.student)
    page.tab_widget.setCurrentWidget(page.enrollment_tab)
    seen = []
    monkeypatch.setattr(ContractRenewalDialog, "exec", lambda d: seen.append(
        ([row["student_id"] for row in d._rows], _cell(d, window.ids.student, 7))) or 0)
    _button(page.enrollment_widget, "Gia hạn")[0].click()
    ((students, balance),) = seen
    assert students == [window.ids.student] and balance != "—"


def test_a_lost_connection_keeps_the_choice(finished, broken, monkeypatch) -> None:
    """Nothing is renewed, and the same button works once the server is back."""
    window = finished("admin", broken)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    dialog = ContractRenewalDialog(
        window.window._class_service, window.ids.class_, student_ids=[window.ids.student])
    dialog.show()
    line = dialog.findChild(UnsavedLine)
    broken.lose_connection()
    dialog.renew_btn.click()
    QApplication.processEvents()
    assert line.text().startswith("Chưa gia hạn: mất kết nối") and line.isVisible()
    assert _active(window) == [(1, window.last - 1)] and broken.messages == []

    broken.restore_connection()
    assert [row["student_id"] for row in dialog.chosen_rows()] == [window.ids.student]
    dialog.renew_btn.click()
    assert _active(window) == [(window.last, window.last + 9)] and not line.isVisible()


def test_more_sessions_say_that_contracts_do_not_grow(desktop) -> None:
    window = desktop("manager")
    form = ClassFormDialog(window.window._class_service, window.ids.class_)
    form.show()
    assert not form.contracts_note.isVisible()
    form.planned_sessions_spin.setValue(form.planned_sessions_spin.value() + 1)
    assert form.contracts_note.isVisible()
    form.planned_sessions_spin.setValue(form.planned_sessions_spin.value() - 1)
    assert not form.contracts_note.isVisible()
    form.close()
