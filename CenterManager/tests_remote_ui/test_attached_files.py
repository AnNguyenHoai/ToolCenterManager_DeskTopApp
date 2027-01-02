"""TECH-110b: documents, photos and vouchers on the screens of the server mode."""

from __future__ import annotations

import os
import threading
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from PySide6.QtCore import QPoint, QUrl
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMenu
from sqlalchemy import func, select

from centermanager.core.clock import get_clock
from centermanager.core.stored_files import (
    MAX_UPLOAD_BYTES,
    FileTooLargeError,
    StorageFullError,
    StoredFileNotFoundError,
    UploadConflictError,
    UploadRejectedError,
)
from centermanager.models.document import Document
from centermanager.models.employee_document import EmployeeDocument
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.models.income import Income
from centermanager.models.student import Student
from centermanager.models.user import User
from centermanager.ui.edit_access import NOT_PERMITTED_TEXT
from centermanager.ui.employee_workspace.employee_workspace_shell import (
    LazyEmployeeProfileDialog,
)
from centermanager.ui.file_transfer import ONLY_SAVE_TEXT
from centermanager.ui.finance_workspace import expense_list_page, income_list_page
from centermanager.ui.finance_workspace.expense_form_dialog import ExpenseFormDialog
from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.finance_workspace.voucher_attachment_widget import VoucherAttachmentDialog
from centermanager.ui.student_workspace.documents_widget import UploadDocumentDialog
from centermanager.ui.student_workspace.profile_image_dialog import (
    PHOTO_ALREADY_CHANGED_TEXT,
    PHOTO_UNCERTAIN_TEXT,
    ProfileImageDialog,
)
from centermanager.wire import encode_exception
from test_files import JPG, KINDS, PDF
from test_rpc_writes import ALLOWED_ROLES

FILES = "/api/v1/files/"
SCREEN_ROLES = ("admin", "manager", "teacher", "reception")


def _until(condition, seconds: float = 15) -> None:
    for _ in range(int(seconds * 100)):
        if condition():
            return
        QTest.qWait(10)
    raise AssertionError("it did not happen")


@pytest.fixture
def open_as(desktop, monkeypatch, tmp_path):
    """The window of a role; ``on_file`` can act in place of the file endpoint."""

    def open_window(role: str = "admin"):
        opened = desktop(role)
        send = opened.transport.request
        opened.file_calls = []
        opened.on_file = None
        opened.opened_files = []
        opened.unknown = []
        opened.folder = tmp_path

        def request(method, path, **kwargs):
            if not path.startswith(FILES):
                return send(method, path, **kwargs)
            opened.file_calls.append(f"{method} {path.removeprefix(FILES)}")
            if opened.on_file is not None:
                sent = []
                answer = opened.on_file(
                    lambda: sent.append(1) or send(method, path, **kwargs), method)
                if kwargs.get("save_to") and not sent and answer.status_code == 200:
                    kwargs["save_to"].write_bytes(answer.content)  # as the transport does
                return answer
            return send(method, path, **kwargs)

        opened.uploads = lambda: [call for call in opened.file_calls if call.startswith("POST")]
        monkeypatch.setattr(opened.transport, "request", request)
        monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(
            lambda url: opened.opened_files.append(Path(QUrl.toLocalFile(url))) or True))
        monkeypatch.setattr(
            type(opened.window), "show_outcome_unknown",
            lambda _window, text: opened.unknown.append(text),
        )
        return opened

    return open_window


def _choose(monkeypatch, *paths: Path) -> None:
    """What the user picks in the next file dialogs."""
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(
        lambda *_args, **_kwargs: (str(paths[0]), "")))
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(
        lambda *_args, **_kwargs: ([str(path) for path in paths], "")))
    monkeypatch.setattr(QDialog, "exec", lambda _dialog: QDialog.DialogCode.Accepted)


def _write(folder: Path, name: str, content: bytes = PDF) -> Path:
    path = folder / name
    path.write_bytes(content)
    return path


def _photo(folder: Path, name: str, color: str) -> Path:
    image = QImage(200, 200, QImage.Format.Format_RGB32)
    image.fill(color)
    assert image.save(str(folder / name))
    return folder / name


def _count(opened, model) -> int:
    with opened.factory() as db:
        return db.scalar(select(func.count()).select_from(model))


def _lines(opened) -> str:
    return "\n".join(text for _title, text in opened.messages)


# --- The screens that add a file, each with its line and its button --------------------


def _student_documents(opened):
    return opened.open_student(opened.ids.student, "documents_tab").documents_widget


def _teacher_documents(opened):
    return opened.open_teacher(opened.ids.teacher).documents_widget


def _employee_profile(opened):
    return opened.open_employee(opened.ids.employee, "Tài liệu")


def _vouchers(entity: str):
    def open_dialog(opened):
        dialog = VoucherAttachmentDialog(
            opened.window._attachment_service, entity, getattr(opened.ids, entity.lower()),
            parent=opened.window,
        )
        dialog.show()
        return dialog.widget
    return open_dialog


def _photo_dialog(opened):
    page = opened.open_student(opened.ids.student)
    dialog = ProfileImageDialog(
        opened.window._student_service,
        opened.window._student_service.get_student(opened.ids.student), parent=page,
    )
    dialog.photo_changed.connect(page._on_photo_changed)
    dialog.show()
    return dialog


ADDING = {
    "student_document": (_student_documents, "upload_btn"),
    "teacher_document": (_teacher_documents, "upload_btn"),
    "employee_document": (_employee_profile, "upload_btn"),
    "income_voucher": (_vouchers("INCOME"), "add_btn"),
    "expense_voucher": (_vouchers("EXPENSE"), "add_btn"),
    "student_photo": (_photo_dialog, "upload_btn"),
}


def _good_file(opened, kind: str) -> Path:
    if kind == "student_photo":
        return _photo(opened.folder, "good.png", "green")
    return _write(opened.folder, "good.pdf", PDF + kind.encode())


# --- Buttons by permission --------------------------------------------------------------


@pytest.mark.parametrize("role", SCREEN_ROLES)
def test_the_buttons_of_students_and_teachers_follow_the_approved_table(open_as, role) -> None:
    opened = open_as(role)
    page = opened.open_student(opened.ids.student, "documents_tab")
    documents = page.documents_widget
    card = documents.container_layout.itemAt(0).widget()
    photo = _photo_dialog(opened)
    teacher = opened.open_teacher(opened.ids.teacher).documents_widget
    teacher_card = teacher.container_layout.itemAt(0).widget()
    found = {
        "document add": (documents.upload_btn, KINDS["student_document"].add),
        "document delete": (
            card.delete_btn, ALLOWED_ROLES["StudentDocumentService.delete_document"]),
        "photo": (page.profile_widget.photo_btn, KINDS["student_photo"].add),
        "photo remove": (
            photo.remove_btn, ALLOWED_ROLES["StudentService.remove_profile_image"]),
        "teacher add": (teacher.upload_btn, KINDS["teacher_document"].add),
        "teacher delete": (
            teacher_card.delete_btn, ALLOWED_ROLES["TeacherDocumentService.delete_document"]),
    }
    assert {name: control.isEnabled() for name, (control, _roles) in found.items()} == {
        name: role in roles for name, (_control, roles) in found.items()
    }
    for name, (control, _roles) in found.items():
        assert (control.toolTip() == NOT_PERMITTED_TEXT) is (not control.isEnabled()), name
    # Whoever sees a record may read its files.
    assert card.save_as_btn.isEnabled() and teacher_card.save_as_btn.isEnabled()


@pytest.mark.parametrize("role", SCREEN_ROLES)
def test_everybody_adds_files_to_the_own_profile_and_managers_to_all(
    open_as, monkeypatch, role,
) -> None:
    opened = open_as(role)
    if role in KINDS["employee_document"].add:
        profile = _employee_profile(opened)
        assert profile.docs.count() == 1 and "id-card.pdf" in profile.docs.item(0).text()
        assert profile.upload_btn.isEnabled()
        assert not profile.open_btn.isEnabled(), "nothing is selected"
        profile.docs.setCurrentRow(0)
        assert profile.open_btn.isEnabled() and profile.save_as_btn.isEnabled()
        return  # they have no page of their own
    seen = []

    def look(dialog) -> int:
        seen.append(dialog.upload_btn.isEnabled())
        dialog.show()
        _choose(monkeypatch, _write(opened.folder, "CV.pdf"))
        dialog.upload_cv()
        _until(lambda: dialog.docs.count() == 1)
        assert "CV.pdf" in dialog.docs.item(0).text()
        return 0

    monkeypatch.setattr(LazyEmployeeProfileDialog, "exec", look)
    opened.open_page("employee", "profile")
    opened.window.employee_workspace.self_page.edit_btn.click()
    assert seen == [True] and opened.messages == []


def test_a_role_that_only_reads_students_adds_nothing(open_as, server) -> None:
    """No role of the center is like this, but an administrator can make one."""
    _client, database = server
    with database.factory.begin() as db:
        role = db.scalar(select(User).where(User.username == "reception")).role
        role.permissions = [item for item in role.permissions if item.name != "student.update"]
    opened = open_as("reception")
    page = opened.open_student(opened.ids.student)
    for button in (page.documents_widget.upload_btn, page.profile_widget.photo_btn):
        assert not button.isEnabled() and button.toolTip() == NOT_PERMITTED_TEXT


@pytest.mark.parametrize("role", ["admin", "manager", "finance"])
def test_the_finance_staff_opens_vouchers_from_both_lists(open_as, monkeypatch, role) -> None:
    opened = open_as(role)
    service = opened.window._income_service
    service.create_income(
        Decimal("250000"), "Tuition", "CASH", opened.ids.lesson_day, student_id=opened.ids.student,
        class_id=opened.ids.class_, enrollment_id=opened.ids.enrollment,
        invoice_status="INVOICED",
    )
    seen = []

    class Menu(QMenu):
        def exec(self, *_args):
            next(item for item in self.actions() if item.text() == "Chứng từ…").trigger()

    def look(dialog) -> int:
        widget = dialog.widget
        dialog.show()
        widget.add_files([str(_write(opened.folder, f"{len(seen)}.pdf", PDF + b"%d" % len(seen)))])
        _until(lambda: widget.list_widget.count() == 1 and not widget.transfer.busy)
        widget.list_widget.setCurrentRow(0)
        seen.append([
            button.isEnabled()
            for button in (widget.add_btn, widget.open_btn, widget.save_as_btn, widget.remove_btn)
        ])
        widget.remove_btn.click()
        assert widget.list_widget.count() == 0
        dialog.close()
        return 0

    monkeypatch.setattr(VoucherAttachmentDialog, "exec", look)
    for page_id, module in (("income", income_list_page), ("expense", expense_list_page)):
        monkeypatch.setattr(module, "QMenu", Menu)
        opened.open_finance(page_id, opened.ids.lesson_day)._on_context_menu(QPoint(), 0)
    assert seen == [[True] * 4] * 2


def test_files_of_an_archived_teacher_can_only_be_read(open_as) -> None:
    opened = open_as()
    documents = _teacher_documents(opened)
    page = opened.window.teacher_workspace.detail_page
    page._current_teacher.deleted_at = page._current_teacher.updated_at
    page.set_write_enabled(True)
    assert not documents.upload_btn.isEnabled()
    assert documents.container_layout.itemAt(0).widget().save_as_btn.isEnabled()


# --- Adding ---------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(ADDING))
def test_the_window_works_during_an_upload_and_the_buttons_wait(
    open_as, monkeypatch, kind
) -> None:
    opened = open_as()
    opening, button_name = ADDING[kind]
    screen = opening(opened)
    button = getattr(screen, button_name)
    _until(lambda: opened.file_calls or kind != "student_photo")
    go_on = threading.Event()

    def slow(send, method):
        if method == "POST":
            assert go_on.wait(20)
        return send()

    opened.on_file = slow
    _choose(monkeypatch, _good_file(opened, kind))
    button.click()  # returns although the server has not answered
    _until(lambda: opened.uploads())
    assert screen.transfer.busy and screen.transfer.isVisible()
    assert screen.transfer.text().startswith("Đang tải lên")
    assert screen.transfer._progress.isVisible() and not button.isEnabled()
    button.click()
    go_on.set()
    _until(lambda: not screen.transfer.busy)
    assert button.isEnabled() and screen.transfer.isHidden()
    assert len(opened.uploads()) == 1
    assert [text for text in opened.messages if text != ("Ảnh học sinh", "Đã đổi ảnh.")] == []


BAD_FILES = {
    "larger than 5 MB": ("big.pdf", PDF.ljust(MAX_UPLOAD_BYTES + 1, b"x"), "tối đa 5 MB"),
    "a program": ("setup.exe", b"MZ\x90\0", "PDF"),
    "a program named pdf": ("setup.pdf", b"MZ\x90\0", "Nội dung file"),
    "empty": ("empty.pdf", b"", "rỗng"),
}


@pytest.mark.parametrize("bad", sorted(BAD_FILES))
@pytest.mark.parametrize("kind", sorted(set(ADDING) - {"student_photo"}))
def test_a_file_that_the_server_would_refuse_is_not_sent(open_as, monkeypatch, kind, bad) -> None:
    opened = open_as()
    opening, button_name = ADDING[kind]
    screen = opening(opened)
    name, content, reason = BAD_FILES[bad]
    _choose(monkeypatch, _write(opened.folder, name, content))
    getattr(screen, button_name).click()
    _until(lambda: not screen.transfer.busy)
    said = _lines(opened) if "voucher" in kind else screen.transfer.text()
    assert name in said and reason in said
    assert screen.transfer.retry_button.isVisible() is False
    assert opened.uploads() == []


def test_a_photo_of_another_type_is_not_sent(open_as, monkeypatch) -> None:
    opened = open_as()
    dialog = _photo_dialog(opened)
    source = _photo(opened.folder, "me.bmp", "red").rename(opened.folder / "me.png")
    _choose(monkeypatch, source)
    dialog.upload_btn.click()
    _until(lambda: not dialog.transfer.busy)
    assert "Nội dung file" in dialog.transfer.text() and opened.uploads() == []


@pytest.mark.parametrize("error", [
    StoredFileNotFoundError(), UploadConflictError(), FileTooLargeError(),
    UploadRejectedError("Loại tài liệu dài nhất 50 ký tự."), StorageFullError(),
])
@pytest.mark.parametrize("kind", ["student_document", "income_voucher", "student_photo"])
def test_a_refusal_is_told_once_on_the_screen_itself(open_as, monkeypatch, kind, error) -> None:
    opened = open_as()
    opening, button_name = ADDING[kind]
    screen = opening(opened)
    status = {"StoredFileNotFoundError": 404, "UploadConflictError": 409, "FileTooLargeError": 413,
              "UploadRejectedError": 422, "StorageFullError": 507}[type(error).__name__]
    opened.on_file = lambda send, method: send() if method == "GET" else httpx.Response(
        status, json={"error": encode_exception(error), "request_id": "1"})
    _choose(monkeypatch, _good_file(opened, kind))
    getattr(screen, button_name).click()
    _until(lambda: not screen.transfer.busy)
    QTest.qWait(20)
    assert screen.transfer.isVisible() and str(error) in screen.transfer.text()
    assert screen.transfer.retry_button.isVisible() is (status == 507)
    assert opened.messages == [] and opened.unknown == []
    assert opened.window.connection_banner.isHidden()


@pytest.mark.parametrize(("kind", "model"), [
    ("student_document", Document), ("employee_document", EmployeeDocument),
    ("expense_voucher", FinanceAttachment),
])
def test_an_uncertain_upload_can_be_repeated_without_a_second_file(
    open_as, monkeypatch, kind, model
) -> None:
    opened = open_as()
    opening, button_name = ADDING[kind]
    screen = opening(opened)
    before = _count(opened, model)

    def lose(send, _method):
        send()
        raise httpx.ReadTimeout("no answer")

    opened.on_file = lose
    _choose(monkeypatch, _good_file(opened, kind))
    getattr(screen, button_name).click()
    _until(lambda: not screen.transfer.busy)
    QTest.qWait(20)
    assert screen.transfer.text().startswith("Chưa chắc đã lưu “good.pdf”")
    assert "không bị lưu hai lần" in screen.transfer.text()
    # The general warning of the main window would contradict this one.
    assert opened.unknown == [] and opened.messages == []
    assert _count(opened, model) == before + 1

    opened.on_file = None
    screen.transfer.retry_button.click()
    _until(lambda: not screen.transfer.busy)
    assert screen.transfer.isHidden() and _count(opened, model) == before + 1


def test_a_lost_connection_is_on_the_banner_and_the_file_on_its_line(open_as, monkeypatch) -> None:
    opened = open_as()
    screen = _student_documents(opened)

    def refuse(_send, _method):
        raise httpx.ConnectError("refused")

    opened.on_file = refuse
    _choose(monkeypatch, _good_file(opened, "student_document"))
    screen.upload_btn.click()
    _until(lambda: not screen.transfer.busy)
    _until(opened.window.connection_banner.isVisible)
    assert screen.transfer.text() == (
        f"Chưa tải lên được “good.pdf” của {screen._student_code}: mất kết nối tới máy chủ. "
        "Hãy kiểm tra mạng rồi thử lại."
    )
    assert opened.messages == []
    opened.on_file = None
    screen.transfer.retry_button.click()
    _until(lambda: not screen.transfer.busy)
    assert screen.transfer.isHidden() and "good.pdf" in {
        document.file_name for document in screen._documents}
    _until(opened.window.connection_banner.isHidden)


def test_another_student_opened_during_an_upload_does_not_get_the_file(
    open_as, monkeypatch
) -> None:
    opened = open_as()
    screen = _student_documents(opened)
    code, go_on = screen._student_code, threading.Event()

    def refuse_late(send, method):
        if method == "POST":
            assert go_on.wait(20)
            return httpx.Response(500, json={"error": {"type": "INTERNAL_ERROR"}})
        return send()

    opened.on_file = refuse_late
    _choose(monkeypatch, _good_file(opened, "student_document"))
    screen.upload_btn.click()
    opened.open_student(opened.ids.withdrawn, "documents_tab")
    assert screen.transfer.isVisible() and not screen.upload_btn.isEnabled()
    go_on.set()
    _until(lambda: not screen.transfer.busy)
    opened.student.detail_page.refresh_current_student()
    assert screen.transfer.isVisible(), "a refresh leaves the line"
    assert f"“good.pdf” của {code}" in screen.transfer.text()
    opened.on_file = None
    screen.transfer.retry_button.click()
    _until(lambda: not screen.transfer.busy)
    assert screen._documents == []
    opened.open_student(opened.ids.student, "documents_tab")
    assert "good.pdf" in {document.file_name for document in screen._documents}


# --- Closing in the middle -----------------------------------------------------------------


@pytest.mark.parametrize("deleted", [False, True])
@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("kind", ["income_voucher", "student_photo"])
def test_a_form_closed_during_an_upload(open_as, monkeypatch, kind, fails, deleted) -> None:
    opened = open_as()
    opening, button_name = ADDING[kind]
    screen = opening(opened)
    errors = []
    monkeypatch.setattr("sys.excepthook", lambda _type, error, _trace: errors.append(error))
    go_on, answered = threading.Event(), threading.Event()

    def late(send, method):
        if method == "GET":
            return send()
        assert go_on.wait(20)
        try:
            return httpx.Response(507, text="") if fails else send()
        finally:
            answered.set()

    opened.on_file = late
    _choose(monkeypatch, _good_file(opened, kind))
    getattr(screen, button_name).click()
    _until(lambda: opened.uploads())
    window = screen.window()
    window.close()
    if deleted:
        window.deleteLater()
        QApplication.sendPostedEvents(None, 52)  # DeferredDelete
    go_on.set()
    _until(answered.is_set)
    _until(lambda: opened.messages or not fails)
    QTest.qWait(100)
    assert errors == []
    if fails:
        assert len(opened.messages) == 1 and "hết dung lượng" in opened.messages[0][1]
        assert ("good.pdf" if kind == "income_voucher" else "ảnh của") in opened.messages[0][1]
    else:
        assert opened.messages == []
        assert _count(opened, FinanceAttachment) >= 1


@pytest.mark.parametrize("fails", [False, True])
def test_a_download_that_ends_after_the_window_was_closed_shows_nothing(open_as, fails) -> None:
    opened = open_as()
    screen = _student_documents(opened)
    document = _add_document(opened, "late.pdf", PDF)
    go_on = threading.Event()

    def late(send, _method):
        assert go_on.wait(20)
        return httpx.Response(500, json={"error": {"type": "INTERNAL_ERROR"}}) if fails else send()

    opened.on_file = late
    screen._open_document(document)
    _until(lambda: any("student_document" in call for call in opened.file_calls))
    opened.window.hide()
    go_on.set()
    _until(lambda: not screen.transfer.busy)
    QTest.qWait(20)
    assert opened.opened_files == [] and opened.messages == [] and screen.transfer.isHidden()


# --- Vouchers of a new record ------------------------------------------------------------------


def _new_income(opened) -> IncomeFormDialog:
    window = opened.window
    form = IncomeFormDialog(
        window._income_service, window._student_service, window._class_service,
        parent=window, attachment_service=window._attachment_service,
    )
    form.source_combo.setCurrentIndex(1)
    form.other_source_edit.setText("Quyên góp")
    form.amount_spin.setValue(120_000)
    form.invoice_combo.setCurrentIndex(1)
    return form


def _new_expense(opened) -> ExpenseFormDialog:
    window = opened.window
    form = ExpenseFormDialog(
        window._expense_service, parent=window, attachment_service=window._attachment_service
    )
    form.amount_spin.setValue(120_000)
    form.desc_edit.setPlainText("Văn phòng phẩm")
    form.method_combo.setCurrentIndex(form.method_combo.findData("CASH"))
    return form


@pytest.mark.parametrize("answer_lost", [False, True])
@pytest.mark.parametrize("new_form", [_new_income, _new_expense])
def test_a_connection_lost_at_the_second_voucher(open_as, new_form, answer_lost) -> None:
    opened = open_as()
    form = new_form(opened)
    model = Income if new_form is _new_income else type(
        opened.window._expense_service.get_expense(opened.ids.expense))
    records, vouchers = _count(opened, model), _count(opened, FinanceAttachment)
    names = ["1.pdf", "2.pdf", "3.pdf"]
    form.show()
    assert form.voucher_widget.add_files(
        [str(_write(opened.folder, name, PDF + name.encode())) for name in names]) == []
    assert opened.file_calls == []

    def lose_second(send, _method):
        if len(opened.uploads()) < 2:
            return send()
        if answer_lost:
            send()
            raise httpx.ReadError("cut")
        raise httpx.ConnectError("refused")

    opened.on_file = lose_second
    form.save_btn.click()
    assert not form.save_btn.isEnabled()
    _until(lambda: not form.voucher_widget.transfer.busy)
    assert form.isVisible() and form.save_btn.isEnabled()
    text = form.voucher_widget.transfer.text()
    assert text.startswith("Khoản ") and "đã được lưu" in text and "Bấm Lưu" in text
    assert "“2.pdf”" in text and "Chưa gửi: “3.pdf”." in text and "1.pdf" not in text
    assert ("Chưa chắc đã lưu" in text) is answer_lost
    assert [name for _path, name in form.voucher_widget._pending] == names[1:]
    assert _count(opened, model) == records + 1
    assert len(opened.uploads()) == 2, "the third would only wait for the same outage"

    opened.on_file = None
    form.save_btn.click()
    _until(lambda: not form.isVisible())
    assert form.result() == QDialog.DialogCode.Accepted
    assert len(opened.uploads()) == 4
    assert _count(opened, model) == records + 1
    with opened.factory() as db:
        saved = db.scalars(select(FinanceAttachment.original_filename)
                           .order_by(FinanceAttachment.id)).all()
    assert saved[vouchers:] == names and opened.messages == []


@pytest.mark.parametrize("during_upload", [False, True])
@pytest.mark.parametrize("page_id", ["income", "expense"])
def test_a_saved_record_is_in_the_list_although_its_form_was_closed(
    open_as, monkeypatch, page_id, during_upload
) -> None:
    opened = open_as()
    page = opened.open_finance(page_id, get_clock().today())
    rows = page.data_table.total_rows
    source = _write(opened.folder, "1.pdf")
    go_on = threading.Event()

    def fail(_send, _method):
        assert not during_upload or go_on.wait(20)
        return httpx.Response(507, text="")

    def use(form) -> int:
        if page_id == "income":
            form.source_combo.setCurrentIndex(1)
            form.other_source_edit.setText("Quyên góp")
            form.invoice_combo.setCurrentIndex(1)
        else:
            form.desc_edit.setPlainText("Văn phòng phẩm")
            form.method_combo.setCurrentIndex(form.method_combo.findData("CASH"))
        form.amount_spin.setValue(120_000)
        form.show()
        form.voucher_widget.add_files([str(source)])
        form.save_btn.click()
        if not during_upload:
            _until(lambda: not form.voucher_widget.transfer.busy)
        form.close()
        go_on.set()
        return form.result()

    opened.on_file = fail
    monkeypatch.setattr(IncomeFormDialog if page_id == "income" else ExpenseFormDialog, "exec", use)
    page._show_add_dialog()
    assert page.data_table.total_rows == rows + 1
    if during_upload:
        _until(lambda: opened.messages)
        assert "đã được lưu" in _lines(opened) and "“1.pdf”" in _lines(opened)
    else:
        assert opened.messages == []


def test_a_refused_voucher_does_not_hold_up_the_others(open_as) -> None:
    opened = open_as()
    form = _new_income(opened)
    form.show()
    form.voucher_widget.add_files(
        [str(_write(opened.folder, name, PDF + name.encode())) for name in ("1.pdf", "2.pdf")])
    opened.on_file = lambda send, _method: send() if len(opened.uploads()) > 1 else httpx.Response(
        422, json={"error": encode_exception(UploadRejectedError("File hỏng."))})
    form.save_btn.click()
    _until(lambda: not form.voucher_widget.transfer.busy)
    assert "“1.pdf”: File hỏng." in form.voucher_widget.transfer.text()
    assert [name for _path, name in form.voucher_widget._pending] == ["1.pdf"]
    # The user gives this file up and closes the form with its save button.
    widget = form.voucher_widget
    widget.list_widget.setCurrentRow(widget.list_widget.count() - 1)
    widget.remove_btn.click()
    form.save_btn.click()
    assert form.result() == QDialog.DialogCode.Accepted and len(opened.uploads()) == 2


# --- Photos ---------------------------------------------------------------------------------------


def _shown_color(opened) -> str:
    pixmap = opened.student.detail_page.profile_widget.image_label.pixmap()
    return "" if pixmap.isNull() else pixmap.toImage().pixelColor(5, 5).name()


def _set_photo(opened, color: str) -> Student:
    """By another window of the same user."""
    path = _photo(opened.folder, f"{color}.png", color)
    return opened.backend.files.upload("student_photo", opened.ids.student, path, path.name)


def _fetched(opened) -> int:
    return opened.file_calls.count(f"GET student_photo/{opened.ids.student}")


def test_a_photo_is_fetched_again_only_when_it_has_changed(open_as) -> None:
    opened = open_as("teacher")
    _set_photo(opened, "red")
    page = opened.open_student(opened.ids.student)
    _until(lambda: _shown_color(opened) == "#ff0000")
    for _ in range(3):
        page.refresh_current_student()
        assert _shown_color(opened) == "#ff0000", "no flicker during a refresh"
    opened.open_student(opened.ids.withdrawn)
    assert _shown_color(opened) == ""
    opened.open_student(opened.ids.student)
    _until(lambda: _shown_color(opened) == "#ff0000")
    assert _fetched(opened) == 1
    _set_photo(opened, "blue")
    page.refresh_current_student()
    _until(lambda: _shown_color(opened) == "#0000ff")
    assert _fetched(opened) == 2


def test_a_missing_photo_is_asked_for_once_and_after_an_error_again(open_as) -> None:
    opened = open_as("teacher")

    opened.on_file = lambda _send, _method: httpx.Response(
        500, json={"error": {"type": "INTERNAL_ERROR"}})
    page = opened.open_student(opened.ids.student)
    widget = page.profile_widget
    _until(lambda: _fetched(opened) and widget._photo_of is None)
    opened.on_file = None
    before = _fetched(opened)
    for _ in range(4):  # the seeded photo has no file
        page.refresh_current_student()
        _until(lambda: _fetched(opened) == before + 1)
        QTest.qWait(50)
    assert widget.image_label.text() and _shown_color(opened) == ""
    assert opened.messages == []


def test_the_photo_button_opens_one_dialog_and_the_page_shows_the_new_photo(
    open_as, monkeypatch
) -> None:
    opened = open_as("reception")
    page = opened.open_student(opened.ids.student)
    dialogs = []

    def use(dialog) -> int:
        dialogs.append(dialog)
        dialog.show()
        dialog.upload_btn.click()
        _until(lambda: not dialog.transfer.busy)
        dialog.close_btn.click()
        return dialog.result()

    _choose(monkeypatch, _photo(opened.folder, "me.png", "red"))
    monkeypatch.setattr(ProfileImageDialog, "exec", use)
    page.profile_widget.photo_btn.click()
    assert len(dialogs) == 1 and opened.messages == [("Ảnh học sinh", "Đã đổi ảnh.")]
    _until(lambda: _shown_color(opened) == "#ff0000")


@pytest.mark.parametrize("saved_first", [False, True])
@pytest.mark.parametrize("by_somebody_else", [False, True])
def test_an_uncertain_photo_never_replaces_a_newer_one(
    open_as, monkeypatch, saved_first, by_somebody_else
) -> None:
    opened = open_as()
    _set_photo(opened, "green")
    dialog = _photo_dialog(opened)

    def lose(send, method):
        if method == "GET":
            return send()
        if saved_first:
            send()
        raise httpx.ReadTimeout("no answer")

    opened.on_file = lose
    _choose(monkeypatch, _photo(opened.folder, "mine.png", "red"))
    dialog.upload_btn.click()
    _until(lambda: not dialog.transfer.busy)
    assert dialog.transfer.text() == PHOTO_UNCERTAIN_TEXT
    # The next try does not even reach the server, and is as uncertain as the first.
    opened.on_file = lambda _send, _method: (_ for _ in ()).throw(httpx.ConnectError("refused"))
    if not saved_first:
        dialog.transfer.retry_button.click()
        _until(lambda: not dialog.transfer.busy)
        assert dialog.transfer.text() == PHOTO_UNCERTAIN_TEXT
    opened.on_file = None
    if by_somebody_else:
        _set_photo(opened, "blue")
    sent = len(opened.uploads())
    dialog.transfer.retry_button.click()
    _until(lambda: not dialog.transfer.busy)
    repeated = not saved_first and not by_somebody_else
    assert len(opened.uploads()) == sent + repeated
    color = "#0000ff" if by_somebody_else else "#ff0000"
    _until(lambda: _shown_color(opened) == color)
    if not repeated:
        assert dialog.transfer.text() == PHOTO_ALREADY_CHANGED_TEXT
        assert dialog.transfer.retry_button.isHidden()


def test_a_large_photo_is_made_smaller_before_it_is_sent(open_as, monkeypatch) -> None:
    opened = open_as()
    image = QImage(2400, 1200, QImage.Format.Format_RGB32)
    for x in range(0, 2400, 7):  # enough detail for a large file
        image.setPixelColor(x, x % 1200, "red")
    source = opened.folder / "phone.jpg"
    assert image.save(str(source), "JPG", 100)
    dialog = _photo_dialog(opened)
    _choose(monkeypatch, source)
    dialog.upload_btn.click()
    _until(lambda: not dialog.transfer.busy)
    service = opened.window._student_service
    stored = service.open_photo_of(service.get_student(opened.ids.student))
    assert QImage(str(stored.path)).width() == 1600


# --- Opening and saving ---------------------------------------------------------------------------


def _add_document(opened, name: str, content: bytes) -> Document:
    """As an old local version stored it: any type under any name."""
    root = Path(os.environ["CM_SERVER_FILES_DIR"]) / "Attachment" / "HS-OLD"
    root.mkdir(parents=True, exist_ok=True)
    stored = f"{abs(hash(name))}.bin"
    (root / stored).write_bytes(content)
    with opened.factory() as db:
        document = Document(
            student_id=opened.ids.student, file_name=name, file_path=f"HS-OLD/{stored}")
        db.add(document)
        db.commit()
        db.refresh(document)
        db.expunge(document)
    return document


def test_an_allowed_type_is_opened_with_its_name_as_a_read_only_copy(open_as) -> None:
    opened = open_as("teacher")
    document = _add_document(opened, "Đơn: xin học?.pdf", PDF + b"content")
    screen = _student_documents(opened)
    screen._open_document(document)
    _until(lambda: opened.opened_files)
    path = opened.opened_files[0]
    assert path.name == "Đơn_ xin học_.pdf" and path.read_bytes() == PDF + b"content"
    assert not path.stat().st_mode & 0o222
    assert screen.transfer.isHidden() and opened.messages == []


@pytest.mark.parametrize("name", ["setup.exe", "macro.xlsm", "page.html", "run.bat", "no suffix"])
def test_another_type_is_only_saved(open_as, monkeypatch, name) -> None:
    opened = open_as("teacher")
    document = _add_document(opened, name, b"MZ")
    screen = _student_documents(opened)
    screen._open_document(document)
    assert screen.transfer.text() == ONLY_SAVE_TEXT and opened.opened_files == []
    assert not [call for call in opened.file_calls if "student_document" in call]

    target, asked = opened.folder / "saved", []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
        lambda _parent, _title, proposed, _filter: asked.append(proposed) or (str(target), "")))
    screen._save_document_as(document)
    _until(lambda: not screen.transfer.busy)
    assert target.read_bytes() == b"MZ" and asked == [name]
    assert target.stat().st_mode & 0o200, "the copy belongs to the user"
    assert "Đã lưu" in screen.transfer.text() and opened.opened_files == []


def test_the_answer_of_the_server_decides_what_is_opened(open_as) -> None:
    """The list said PDF, but the file that came is called something else."""
    opened = open_as()
    screen = _student_documents(opened)
    opened.on_file = lambda _send, _method: httpx.Response(
        200, content=b"MZ", headers={"content-disposition": "attachment; filename*=utf-8''a.exe"})
    screen._open_document(SimpleNamespace(id=1, file_name="a.pdf"))
    _until(lambda: not screen.transfer.busy)
    assert opened.opened_files == [] and ONLY_SAVE_TEXT in screen.transfer.text()


def test_names_that_windows_refuses_are_changed_in_the_save_dialog(open_as, monkeypatch) -> None:
    opened = open_as()
    screen = _student_documents(opened)
    asked = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
        lambda _parent, _title, proposed, _filter: asked.append((proposed, _filter)) or ("", "")))
    for name in ("CON.pdf", "a?b.docx. ", "Hồ sơ.pdf"):
        screen._save_document_as(SimpleNamespace(id=1, file_name=name))
    assert asked == [("_CON.pdf", "Tệp (*.pdf)"), ("a_b.docx", "Tệp (*.docx)"),
                     ("Hồ sơ.pdf", "Tệp (*.pdf)")]
    assert opened.file_calls == [] or all("student_photo" in call for call in opened.file_calls)


def test_a_missing_file_and_a_target_that_cannot_be_written_are_explained(
    open_as, monkeypatch
) -> None:
    opened = open_as()
    screen = _student_documents(opened)
    seeded = screen._documents[0]  # its file is not there
    screen._open_document(seeded)
    _until(lambda: not screen.transfer.busy)
    assert screen.transfer.text().startswith(f"Chưa mở được “{seeded.file_name}”: Không tìm thấy")
    assert opened.window.connection_banner.isHidden() and opened.messages == []

    document = _add_document(opened, "a.pdf", PDF)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
        lambda *_args: (str(opened.folder / "gone" / "a.pdf"), "")))
    screen._save_document_as(document)
    _until(lambda: not screen.transfer.busy)
    assert "không ghi được" in screen.transfer.text()


def test_vouchers_and_employee_files_open_the_same_way(open_as, monkeypatch) -> None:
    opened = open_as()
    for kind in ("expense_voucher", "employee_document"):
        opening, button_name = ADDING[kind]
        screen = opening(opened)
        _choose(monkeypatch, _write(opened.folder, "scan.jpg", JPG + kind.encode()))
        getattr(screen, button_name).click()
        _until(lambda: not screen.transfer.busy)
        items = getattr(screen, "list_widget", None) or screen.docs
        row = next(n for n in range(items.count()) if "scan.jpg" in items.item(n).text())
        items.setCurrentRow(row)
        opened.opened_files.clear()
        screen.open_btn.click()
        _until(lambda: opened.opened_files)
        assert opened.opened_files[0].read_bytes() == JPG + kind.encode()
        assert not screen.transfer.busy


def test_the_type_and_description_of_the_dialog_arrive(open_as, monkeypatch) -> None:
    opened = open_as("reception")
    screen = _student_documents(opened)
    _choose(monkeypatch, _good_file(opened, "student_document"))
    monkeypatch.setattr(UploadDocumentDialog, "get_data", lambda _dialog: ("Đơn", "Bản gốc"))
    screen.upload_btn.click()
    _until(lambda: not screen.transfer.busy)
    document = next(item for item in screen._documents if item.file_name == "good.pdf")
    assert (document.document_type, document.description) == ("Đơn", "Bản gốc")
