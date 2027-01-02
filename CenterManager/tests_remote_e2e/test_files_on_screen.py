"""TECH-110b: files on the screens of two computers and over a poor connection."""

from __future__ import annotations

import os
import tempfile
import time

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from sqlalchemy import func, select

from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.models.document import Document
from centermanager.models.income import Income
from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.student_workspace.documents_widget import UploadDocumentDialog
from desktop_app import DesktopApp, button
from file_steps import (
    add_employee_document, add_student_document, add_voucher, open_newest_student_document,
    wait_for,
)
from test_rpc_reads import PASSWORD

PDF = b"%PDF-1.4\n"
FIVE_MB = 5 * 1024 * 1024
# The limit of an ordinary call; a slow file must be allowed to take longer.
ORDINARY_SECONDS = 15


@pytest.fixture(autouse=True)
def temporary_folder(tmp_path, monkeypatch):
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def test_what_one_user_adds_the_other_opens_byte_for_byte(
    app, somebody_else, database, tmp_path,
) -> None:
    ids = database.ids
    contents = {
        name: PDF + os.urandom(200_000)
        for name in ("Đơn xin học.pdf", "Phiếu thu.pdf", "Phiếu chi.pdf", "CV Nguyễn.pdf")
    }
    for name, content in contents.items():
        (tmp_path / name).write_bytes(content)
    paths = [tmp_path / name for name in contents]
    arrived = tmp_path / "arrived"
    arrived.mkdir()

    def add(app) -> None:
        app.chosen = [paths[0]]
        add_student_document(app, ids.student)
        app.chosen = [paths[1]]
        add_voucher(app, "income", ids.income)
        app.chosen = [paths[2]]
        add_voucher(app, "expense", ids.expense)
        app.chosen = [paths[3]]
        add_employee_document(app, ids.employee)
        somebody_else.wait()
        somebody_else.edits(f"open files > {arrived}|{ids.expense}|{ids.employee}")

    app.run("admin", PASSWORD, add)
    somebody_else.closes()
    assert app.boxes == []
    assert {path.name: path.read_bytes() for path in arrived.iterdir()} == contents


def test_documents_of_the_other_user_appear_and_vanish_on_the_open_page(
    app, somebody_else, database, tmp_path,
) -> None:
    (tmp_path / "new.pdf").write_bytes(PDF + b"new")
    somebody_else.wait()

    def look(app) -> None:
        widget = app.open_student(database.ids.student, "documents_tab").documents_widget

        def names() -> set[str]:
            return {item.file_name for item in widget._documents}

        assert "new.pdf" not in names()
        somebody_else.edits(f"add document > {tmp_path / 'new.pdf'}")
        wait_for(lambda: "new.pdf" in names(), 10)
        somebody_else.edits("delete document > new.pdf")
        wait_for(lambda: "new.pdf" not in names(), 10)
        # The photo of the page was asked for by the first look only.
        assert app.transport.files == [f"GET student_photo/{database.ids.student}"]

    app.run("teacher", PASSWORD, look)
    somebody_else.closes()


def test_a_connection_lost_at_the_second_of_three_vouchers(
    server, link, database, tmp_path,
) -> None:
    network = link()
    app = DesktopApp(network.url)
    app.chosen = [tmp_path / f"{number}.pdf" for number in (1, 2, 3)]
    for path in app.chosen:
        path.write_bytes(PDF + path.name.encode())

    def count(model) -> int:
        with database.factory() as db:
            return db.scalar(select(func.count()).select_from(model))

    def fill(form) -> None:
        form.source_combo.setCurrentIndex(1)
        form.other_source_edit.setText("Donation")
        form.amount_spin.setValue(120_000)
        form.invoice_combo.setCurrentIndex(1)
        form.voucher_widget.add_btn.click()
        network.lose_answer_to("2.pdf")
        form.save_btn.click()
        transfer = form.voucher_widget.transfer
        wait_for(lambda: not transfer.busy)
        assert form.isVisible() and network.lost_answers == 1
        assert "“2.pdf”" in transfer.text() and "Chưa gửi: “3.pdf”" in transfer.text()
        assert "1.pdf" not in transfer.text()
        form.save_btn.click()
        wait_for(lambda: not form.isVisible())

    def add(app) -> None:
        page = app.open_finance("income")
        app.answer(IncomeFormDialog, fill)
        page._show_add_dialog()
        app.settle()

    incomes, vouchers = count(Income), count(FinanceAttachment)
    app.run("admin", PASSWORD, add)
    assert app.boxes == []
    assert count(Income) == incomes + 1 and count(FinanceAttachment) == vouchers + 3
    assert [call.split("/")[0] for call in app.transport.files] == ["POST income_voucher"] * 4
    with database.factory() as db:
        saved = db.scalars(select(FinanceAttachment.original_filename).order_by(
            FinanceAttachment.id.desc()).limit(3)).all()
    assert saved == ["3.pdf", "2.pdf", "1.pdf"]


def test_a_slow_line_is_waited_for_while_the_window_goes_on(
    server, link, database, tmp_path, temporary_folder,
) -> None:
    network = link()
    app = DesktopApp(network.url)
    content = PDF + os.urandom(FIVE_MB - len(PDF))
    app.chosen = [tmp_path / "large.pdf"]
    app.chosen[0].write_bytes(content)
    beats: list[float] = []

    def timed(step) -> tuple[float, float]:
        """How long the step took, and the longest pause of the event loop in it."""
        beats[:] = [time.monotonic()]
        step(app, database.ids.student)
        now = time.monotonic()
        moments = [*beats, now]
        return now - moments[0], max(b - a for a, b in zip(moments, moments[1:]))

    def use(app) -> None:
        app.open_student(database.ids.student)
        beat = QTimer()
        beat.timeout.connect(lambda: beats.append(time.monotonic()))
        beat.start(20)
        network.bytes_per_second = FIVE_MB // 18
        for step in (add_student_document, open_newest_student_document):
            took, pause = timed(step)
            assert took > ORDINARY_SECONDS, step.__name__
            assert pause < 2, f"{step.__name__}: the window stood still"
        assert app.opened[0].read_bytes() == content
        assert temporary_folder in app.opened[0].parents

    app.run("teacher", PASSWORD, use)
    assert app.boxes == []
    # The app has exited.
    assert not [path for path in temporary_folder.rglob("*") if path.is_file()]


def test_closing_during_an_upload_asks_and_then_exits_at_once(
    server, link, database, tmp_path,
) -> None:
    network = link()
    app = DesktopApp(network.url)
    app.chosen = [tmp_path / "large.pdf"]
    app.chosen[0].write_bytes(PDF + os.urandom(FIVE_MB - len(PDF)))
    asked: list[str] = []
    chosen_at: list[float] = []

    def press(text: str):
        def act(question) -> None:
            asked.append(question.text())
            button(question, text).click()
            chosen_at.append(time.monotonic())
        return act

    def use(app) -> None:
        widget = app.open_student(database.ids.student, "documents_tab").documents_widget
        network.bytes_per_second = FIVE_MB // 18
        app.answer(UploadDocumentDialog, lambda dialog: dialog.accept())
        widget.upload_btn.click()
        app.answer(QMessageBox, press("Ở lại"))
        assert app.window.close() is False
        assert app.window.isVisible() and widget.transfer.busy
        # The run closes the window after this, and then signs out.
        app.answer(QMessageBox, press("Vẫn đóng"))

    app.run("teacher", PASSWORD, use)
    assert time.monotonic() - chosen_at[-1] < 5
    assert len(asked) == 2 and all("“large.pdf”" in text for text in asked)
    with database.factory() as db:
        assert db.scalar(
            select(func.count()).select_from(Document).where(Document.file_name == "large.pdf")
        ) == 0
