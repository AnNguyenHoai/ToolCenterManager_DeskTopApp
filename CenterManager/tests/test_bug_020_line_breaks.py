"""BUG-020: a message breaks its lines instead of showing the characters ``\\n``."""
from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox

from centermanager.ui.class_workspace.class_list_page import ClassListPage

UI = Path(__file__).resolve().parents[1] / "src" / "centermanager" / "ui"


def _literal_line_breaks(source: str) -> list[int]:
    """Lines with a string, f-strings included, that holds a backslash and an n."""
    return [
        node.lineno for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "\\n" in node.value
    ]


def test_the_scan_sees_plain_strings_and_f_strings() -> None:
    assert _literal_line_breaks('a = "x\\\\ny"\nb = f"{a}\\\\n"\nc = "x\\ny"\n') == [1, 2]


def test_no_text_of_the_ui_shows_a_literal_line_break() -> None:
    files = sorted(UI.rglob("*.py"))
    assert len(files) > 100
    found = [
        f"{path.relative_to(UI)}:{line}"
        for path in files for line in _literal_line_breaks(path.read_text(encoding="utf-8"))
    ]
    assert found == []


def _impact(debtors: int) -> dict:
    amounts = dict.fromkeys((
        "owed_before", "owed_after", "credit_before", "credit_after",
        "outstanding_before", "outstanding_after", "outstanding_change",
    ), Decimal(0))
    return {
        **amounts, "active_enrollments": debtors, "teacher_assignments": 1, "sessions": 8,
        "enrollment_finance_changes": [
            {"student_name": f"Học sinh {n:02d}", "enrollment_id": n, "before": Decimal(0),
             "after": Decimal(5), "owed_after": Decimal(5), "credit_after": Decimal(0)}
            for n in range(debtors)
        ],
    }


@pytest.mark.parametrize("course, line", [("Python", "- Robot 1 (Python)"), (None, "- Robot 1")])
@pytest.mark.parametrize("debtors, others", [(0, None), (10, None), (13, 3)])
def test_the_question_before_archiving_one_class_names_it(
    qtbot, monkeypatch, course, line, debtors, others,
) -> None:
    asked = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(
        lambda _parent, _title, text, *_rest: asked.append(text) or QMessageBox.StandardButton.No))
    page = ClassListPage(
        SimpleNamespace(
            get_contract_alerts=lambda _ids: {},
            list_classes=lambda **_kwargs: [SimpleNamespace(
                id=n, name=f"Robot {n}", course=course, teachers=[], student_count=0,
                start_date=None, end_date=None, status="ACTIVE", deleted_at=None,
            ) for n in range(3)],
            preview_archive_class=lambda _class_id: _impact(debtors),
        ), None, None,
        SimpleNamespace(is_initialized=lambda: True, ensure_write=lambda: True),
        SimpleNamespace(notify=lambda *_args: None),
    )
    qtbot.addWidget(page)
    page._archive_class(1)
    lines = asked[0].split("\n")
    assert lines[:3] == ["Lưu trữ lớp này?", line, ""]
    assert "Buổi học: 8" in lines and "\\n" not in asked[0]
    named = [item for item in lines if item.startswith("Học sinh 0") or item.startswith("Học sinh 1")]
    assert len(named) == min(debtors, 10)
    assert [item for item in lines if item.startswith("và ")] == (
        [f"và {others} học sinh khác"] if others else [])
