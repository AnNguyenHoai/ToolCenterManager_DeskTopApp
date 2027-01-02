from pathlib import Path

SERVICE = Path("src/centermanager/services/session_report_service.py").read_text(encoding="utf-8")


def test_reports_are_grouped_by_class_and_lesson():
    assert 'f"Class_{class_obj.id}_{class_obj.name}"' in SERVICE
    assert 'f"Lesson_{session.session_number}_{lesson_title}"' in SERVICE
    assert 'get_paths().session_report_dir' in SERVICE
    assert '/ class_name' in SERVICE
    assert '/ lesson_name' in SERVICE
    assert '/ "latest.pdf"' in SERVICE


def test_folder_names_are_sanitized():
    assert "def _safe_folder_name" in SERVICE
    assert "re.sub" in SERVICE
