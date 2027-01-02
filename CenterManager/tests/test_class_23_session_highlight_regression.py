from pathlib import Path

SERVICE = Path("src/centermanager/services/session_report_service.py").read_text(encoding="utf-8")
GENERATOR = Path("src/centermanager/export/pdf/session_report_generator.py").read_text(encoding="utf-8")


def test_session_report_loads_and_passes_highlights():
    assert "StudentHighlightService" in SERVICE
    assert "get_highlights_for_session(session_id)" in SERVICE
    assert '"highlights": highlights' in SERVICE


def test_session_pdf_renders_student_highlights():
    assert 'data.get("highlights")' in GENERATOR
    assert "ĐIỂM NỔI BẬT HỌC SINH" in GENERATOR
    assert 'getattr(item, "student", None)' in GENERATOR
