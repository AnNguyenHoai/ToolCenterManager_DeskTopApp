"""The application of a second user, in a process of its own, who edits on request.

Usage: somebody_else.py SERVER_URL USERNAME PASSWORD STUDENT_ID INCOME_ID

Prints ``READY`` and waits for ``student``, ``income`` or ``close``.
"""

from __future__ import annotations

import sys

from desktop_app import DesktopApp
from open_forms import edit_income, edit_student, save

server_url, username, password, student_id, income_id = sys.argv[1:6]


def rename(dialog) -> None:
    dialog.full_name_edit.setText("Renamed by somebody else")
    save(dialog)
    assert not dialog.isVisible()


def correct_the_amount(dialog) -> None:
    dialog.amount_spin.setValue(111_000)
    save(dialog)
    assert not dialog.isVisible()


def use(app: DesktopApp) -> None:
    while True:
        print("READY", flush=True)
        request = sys.stdin.readline().strip()
        if request == "student":
            edit_student(app, int(student_id), rename)
        elif request == "income":
            edit_income(app, int(income_id), correct_the_amount)
        else:
            return


DesktopApp(server_url).run(username, password, use)
