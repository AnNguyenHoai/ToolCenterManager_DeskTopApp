# -*- coding: utf-8 -*-
"""What the user is asked before a student enters a class that they left before.

Shared by the class page and the student profile (D-024): whoever may restore
chooses between the old Enrollment and a new one, everybody else is referred to
a manager. EnrollmentService checks the permission again.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Optional

from PySide6.QtWidgets import QInputDialog, QMessageBox, QWidget

from centermanager.client.read_ahead import Read
from centermanager.core.capabilities import Capability
from centermanager.services.enrollment_service import EnrollmentError
from centermanager.ui.edit_access import holds

FOR_MANAGER_TITLE = "Cần quản lý xử lý"
FOR_MANAGER_TEXT = (
    "Tài khoản của bạn không có quyền khôi phục ghi danh. Hãy nhờ quản lý "
    "khôi phục ghi danh cũ hoặc tạo ghi danh mới."
)


def may_enroll_former_student() -> bool:
    """A new Enrollment in place of a restore would change the tuition (D-024)."""
    return holds(Capability.ENROLLMENT_MANAGE.value)


def _restore_note(class_service, enrollment) -> tuple[str, bool]:
    """What restoring would do, and whether it is possible at all."""
    try:
        preview = class_service.preview_restore_student(
            enrollment.class_id, enrollment.student_id, enrollment.id
        )
    except EnrollmentError as exc:
        return f"Không thể khôi phục: {exc}", False
    waived = preview["waived_sessions"]
    if not waived:
        return "Khôi phục: không có buổi nào đã dạy trong thời gian nghỉ.", True
    return (
        f"Khôi phục: {len(waived)} buổi đã dạy trong thời gian nghỉ được miễn học phí "
        f"(buổi {', '.join(map(str, waived))}).",
        True,
    )


def reads_before_asking(class_service, enrollment) -> Iterator[list[Read]]:
    """What ``ask_existing_enrollment_action`` reads."""
    yield [Read(
        class_service, "preview_restore_student",
        enrollment.class_id, enrollment.student_id, enrollment.id,
    )]


def ask_existing_enrollment_action(parent: QWidget, class_service, enrollment) -> str:
    """"restore", "new" or "cancel" for a withdrawn Enrollment of the same class."""
    note, can_restore = _restore_note(class_service, enrollment)
    box = QMessageBox(parent)
    box.setWindowTitle("Existing Enrollment History")
    box.setIcon(QMessageBox.Icon.Question)
    box.setText(
        "This student has a withdrawn Enrollment in this class.\n\n"
        f"Enrollment #{enrollment.id}\n"
        f"Session range: {enrollment.enrolled_from_session or '-'}"
        f"–{enrollment.enrolled_until_session or '-'}\n"
        f"Withdrawn on: {enrollment.end_date or '-'}\n\n"
        "Restore the existing contract if the withdrawal was a mistake. "
        "Create a new Enrollment only for a genuine re-enrollment.\n\n"
        f"{note}"
    )
    restore_btn = box.addButton("Restore existing", QMessageBox.ButtonRole.AcceptRole)
    restore_btn.setEnabled(can_restore)
    new_btn = box.addButton("Create new Enrollment", QMessageBox.ButtonRole.ActionRole)
    box.addButton(QMessageBox.StandardButton.Cancel)
    box.exec()
    clicked = box.clickedButton()
    if clicked is restore_btn:
        return "restore"
    if clicked is new_btn:
        return "new"
    return "cancel"


def ask_restore_reason(parent: QWidget, entered: str = "") -> Optional[str]:
    """The reason, starting from ``entered``; None if the user gave none."""
    reason, accepted = QInputDialog.getText(
        parent,
        "Restore Enrollment",
        "Reason for restoring this withdrawn Enrollment:",
        text=entered,
    )
    if not accepted:
        return None
    reason = reason.strip()
    if not reason:
        QMessageBox.warning(parent, "Restore Enrollment", "A restore reason is required.")
        return None
    return reason


__all__ = [
    "FOR_MANAGER_TEXT", "FOR_MANAGER_TITLE", "ask_existing_enrollment_action", "reads_before_asking",
    "ask_restore_reason", "may_enroll_former_student",
]
