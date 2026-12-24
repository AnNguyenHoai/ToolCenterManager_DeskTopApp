"""TECH-109b: two users have the same student and the same income open (D-017)."""

from __future__ import annotations

import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from centermanager.models.income import Income
from centermanager.models.student import Student
from centermanager.ui.unsaved_line import RELOAD_LABEL, RELOAD_QUESTION
from open_forms import edit_income, edit_student, save
from test_rpc_reads import PASSWORD

HERE = Path(__file__).resolve().parent
CONFLICT = "Chưa lưu: dữ liệu đã được người khác thay đổi."


class _SomebodyElse:
    def __init__(self, server_url: str, ids, log: Path) -> None:
        self._log = log
        with log.open("w") as stderr:
            self.process = subprocess.Popen(
                [sys.executable, str(HERE / "somebody_else.py"), server_url, "manager", PASSWORD,
                 str(ids.student), str(ids.income)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, text=True,
                env={**os.environ, "PYTHONPATH": str(HERE.parent / "src"),
                     "QT_QPA_PLATFORM": "offscreen"},
            )

    def _tell(self, request: str) -> None:
        self.process.stdin.write(f"{request}\n")
        self.process.stdin.flush()

    def wait(self) -> None:
        line = self.process.stdout.readline().strip()
        assert line == "READY", self._log.read_text(errors="replace")[-4000:]

    def edits(self, what: str) -> None:
        self._tell(what)
        self.wait()

    def closes(self) -> None:
        self._tell("close")
        assert self.process.wait(30) == 0, self._log.read_text(errors="replace")[-4000:]


@pytest.fixture
def somebody_else(server, database, tmp_path):
    other = _SomebodyElse(server.url, database.ids, tmp_path / "somebody_else.log")
    yield other
    if other.process.poll() is None:
        other.process.kill()
    other.process.communicate()


def _assert_conflict(app, dialog) -> None:
    assert dialog.isVisible()
    assert dialog.unsaved_line.isVisible() and dialog.unsaved_line.text() == CONFLICT
    assert dialog.unsaved_line.reload_button.isVisible()
    assert app.boxes == [], "the line in the form is the only message"


def _load_the_new_version(app, dialog) -> None:
    dialog.unsaved_line.reload_button.click()
    assert app.boxes == [(RELOAD_LABEL, RELOAD_QUESTION)]
    assert not dialog.unsaved_line.isVisible()
    app.boxes.clear()


def test_the_second_save_is_refused_and_loses_nothing(
    app, server, database, somebody_else
) -> None:
    ids = database.ids

    def stored(model, row_id: int):
        with database.factory() as db:
            return db.get(model, row_id)

    somebody_else.wait()

    def student_form(dialog) -> None:
        dialog.notes_edit.setPlainText("Written by me")
        dialog.full_name_edit.setText("Renamed by me")
        somebody_else.edits("student")
        save(dialog)
        _assert_conflict(app, dialog)
        assert dialog.full_name_edit.text() == "Renamed by me"
        assert dialog.notes_edit.toPlainText() == "Written by me"
        assert stored(Student, ids.student).full_name == "Renamed by somebody else"

        _load_the_new_version(app, dialog)
        assert dialog.full_name_edit.text() == "Renamed by somebody else"
        dialog.notes_edit.setPlainText("Written by me")
        save(dialog)
        assert not dialog.isVisible()

    def income_form(dialog) -> None:
        dialog.amount_spin.setValue(222_000)
        somebody_else.edits("income")
        save(dialog)
        _assert_conflict(app, dialog)
        assert dialog.amount_spin.value() == 222_000
        assert stored(Income, ids.income).amount == Decimal("111000")

        _load_the_new_version(app, dialog)
        assert dialog.amount_spin.value() == 111_000
        dialog.amount_spin.setValue(222_000)
        save(dialog)
        assert not dialog.isVisible()

    def use(app) -> None:
        edit_student(app, ids.student, student_form)
        edit_income(app, ids.income, income_form)

    app.run("admin", PASSWORD, use)
    somebody_else.closes()

    student = stored(Student, ids.student)
    assert (student.full_name, student.notes) == ("Renamed by somebody else", "Written by me")
    assert stored(Income, ids.income).amount == Decimal("222000")
