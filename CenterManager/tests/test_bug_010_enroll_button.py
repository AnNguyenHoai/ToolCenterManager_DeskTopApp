"""BUG-010: the "Enroll in class" button follows the chosen class in local mode."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from centermanager.ui.student_workspace.enrollment_widget import EnrollmentWidget


@pytest.fixture
def widget(qapplication_session):
    classes = [SimpleNamespace(id=7, name="CLS007", course="Python", status="ACTIVE")]
    view = EnrollmentWidget(
        SimpleNamespace(get_student_history=lambda _student_id: []),
        SimpleNamespace(list_classes=lambda: classes),
        None, None, None,
    )
    yield view
    view.deleteLater()


def test_choosing_a_class_while_editing_opens_the_button(widget) -> None:
    widget.set_write_enabled(True)
    widget.set_student(1)
    assert not widget.enroll_btn.isEnabled()
    widget.class_combo.setCurrentIndex(widget.class_combo.findData(7))
    assert widget.enroll_btn.isEnabled()
    widget.class_combo.setCurrentIndex(0)
    assert not widget.enroll_btn.isEnabled()


def test_read_only_keeps_the_button_locked(widget) -> None:
    widget.set_write_enabled(False)
    widget.set_student(1)
    widget.class_combo.setCurrentIndex(widget.class_combo.findData(7))
    assert not widget.class_combo.isEnabled()
    assert not widget.enroll_btn.isEnabled()
    assert widget.edit_state_banner.state == "readonly"

    widget.set_write_enabled(True)
    assert widget.enroll_btn.isEnabled()
    widget.set_write_enabled(False)
    assert not widget.enroll_btn.isEnabled()
