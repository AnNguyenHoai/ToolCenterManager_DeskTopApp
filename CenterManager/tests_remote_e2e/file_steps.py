"""What a user does with files, on the real screens."""

from __future__ import annotations

import time

from PySide6.QtTest import QTest

from centermanager.ui.finance_workspace.voucher_attachment_widget import VoucherAttachmentDialog
from centermanager.ui.student_workspace.documents_widget import UploadDocumentDialog
from desktop_app import DesktopApp


def wait_for(condition, seconds: float = 20) -> float:
    """Let the application run until the condition holds; how long that took."""
    started = time.monotonic()
    while not condition():
        assert time.monotonic() - started < seconds, "it did not happen"
        QTest.qWait(20)
    return time.monotonic() - started


def _finished(transfer) -> None:
    wait_for(lambda: not transfer.busy, 60)  # over a slow line
    assert transfer.isHidden(), transfer.text()


def add_student_document(app: DesktopApp, student_id: int) -> None:
    widget = app.open_student(student_id, "documents_tab").documents_widget
    app.answer(UploadDocumentDialog, lambda dialog: dialog.accept())
    widget.upload_btn.click()
    _finished(widget.transfer)


def open_newest_student_document(app: DesktopApp, student_id: int) -> None:
    widget = app.open_student(student_id, "documents_tab").documents_widget
    widget._open_document(max(widget._documents, key=lambda item: item.id))
    _finished(widget.transfer)


def _vouchers(app: DesktopApp, page_id: str, record_id: int, act) -> None:
    def use(dialog) -> None:
        act(dialog.widget)
        _finished(dialog.widget.transfer)
        dialog.accept()

    app.answer(VoucherAttachmentDialog, use)
    app.open_finance(page_id)._show_voucher_dialog(record_id)
    app.settle()


def add_voucher(app: DesktopApp, page_id: str, record_id: int) -> None:
    _vouchers(app, page_id, record_id, lambda widget: widget.add_btn.click())


def open_newest_voucher(app: DesktopApp, page_id: str, record_id: int) -> None:
    def act(widget) -> None:
        widget.list_widget.setCurrentRow(widget.list_widget.count() - 1)
        widget.open_btn.click()

    _vouchers(app, page_id, record_id, act)


def _employee_profile(app: DesktopApp, employee_id: int):
    app.window._on_workspace_selected("employee")
    shell = app.window.employee_workspace
    shell.navigate_to("employees")
    app.settle()
    page = shell.stack.currentWidget()
    page.edit_selected(
        next(n for n, row in enumerate(page.filtered) if row["_id"] == employee_id)
    )
    app.settle()
    tabs = shell.profile_page.tabs
    tabs.setCurrentIndex(
        next(n for n in range(tabs.count()) if tabs.tabText(n) == "Documents")
    )
    app.settle()
    return shell.profile_page


def add_employee_document(app: DesktopApp, employee_id: int) -> None:
    profile = _employee_profile(app, employee_id)
    profile.upload_btn.click()
    _finished(profile.transfer)


def open_newest_employee_document(app: DesktopApp, employee_id: int) -> None:
    profile = _employee_profile(app, employee_id)
    items = [profile.docs.item(row) for row in range(profile.docs.count())]
    profile.docs.setCurrentItem(max(items, key=lambda item: item.data(256).id))  # UserRole
    profile.open_btn.click()
    _finished(profile.transfer)
