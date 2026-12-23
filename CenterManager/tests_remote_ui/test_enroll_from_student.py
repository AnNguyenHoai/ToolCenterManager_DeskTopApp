"""BUG-010: a class chosen on the student profile can be enrolled into at once."""

from __future__ import annotations

from PySide6.QtWidgets import QDialogButtonBox

from centermanager.core.capabilities import Capability
from centermanager.models.role import Role
from centermanager.ui.edit_access import NOT_PERMITTED_TEXT
from centermanager.ui.student_workspace.enrollment_pricing_dialog import EnrollmentPricingDialog


def _enrollment_tab(window):
    page = window.open_student(window.ids.student)
    page.tab_widget.setCurrentWidget(page.enrollment_tab)
    return page.enrollment_widget


def test_enroll_button_follows_the_chosen_class(desktop) -> None:
    window = desktop("reception")
    widget = _enrollment_tab(window)
    combo = widget.class_combo
    assert not widget.enroll_btn.isEnabled()
    combo.setCurrentIndex(combo.findData(window.ids.target_class))
    assert widget.enroll_btn.isEnabled()
    combo.setCurrentIndex(combo.findText("Select class"))
    assert not widget.enroll_btn.isEnabled()


def test_enroll_into_the_chosen_class(desktop, monkeypatch) -> None:
    window = desktop("reception")
    widget = _enrollment_tab(window)
    opened: list[int] = []

    def confirm(dialog) -> int:
        opened.append(dialog._class_id)
        dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        return dialog.result()

    monkeypatch.setattr(EnrollmentPricingDialog, "exec", confirm)
    combo = widget.class_combo
    combo.setCurrentIndex(combo.findData(window.ids.target_class))
    widget.enroll_btn.click()

    assert opened == [window.ids.target_class]
    history = window.window._enrollment_service.get_student_history(window.ids.student)
    assert window.ids.target_class in {
        item.class_id for item in history if item.status == "ACTIVE"
    }
    # The new class left the list, so nothing is chosen any more.
    assert combo.findData(window.ids.target_class) == -1
    assert not widget.enroll_btn.isEnabled()
    assert window.messages == []


def test_enroll_button_stays_locked_without_permission(desktop, server) -> None:
    # Every seeded role that opens this screen may enroll, so take that away.
    _client, database = server
    with database.factory.begin() as db:
        role = db.query(Role).filter_by(name="teacher").one()
        role.permissions = [
            item for item in role.permissions if item.name != Capability.STUDENT_UPDATE.value
        ]
    window = desktop("teacher")
    widget = _enrollment_tab(window)
    combo = widget.class_combo
    combo.setCurrentIndex(combo.findData(window.ids.target_class))
    assert combo.currentData() == window.ids.target_class
    assert not widget.enroll_btn.isEnabled()
    assert widget.enroll_btn.toolTip() == NOT_PERMITTED_TEXT
