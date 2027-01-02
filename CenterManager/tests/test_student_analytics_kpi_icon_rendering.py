# -*- coding: utf-8 -*-
"""Regression contract for Student Analytics KPI icon rendering."""
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "src" / "centermanager" / "ui"


def _source(relative: str) -> str:
    return (UI / relative).read_text(encoding="utf-8")


def test_student_analytics_uses_semantic_vector_icons_for_kpis():
    source = _source("student_workspace/student_analytics_page.py")

    assert 'MetricCard(\n            "reports", "Điểm trung bình"' in source
    assert 'MetricCard(\n            "student", "Tổng số học sinh"' in source
    assert 'MetricCard(\n            "trend", "Tăng trong tháng"' in source
    assert 'MetricCard("Score", "Điểm trung bình"' not in source
    assert 'MetricCard("Students", "Tổng số học sinh"' not in source
    assert 'MetricCard("Growth", "Tăng trong tháng"' not in source


def test_trend_icon_is_available_in_deterministic_app_icon_set():
    source = _source("app_icon.py")
    assert '"trend":' in source
