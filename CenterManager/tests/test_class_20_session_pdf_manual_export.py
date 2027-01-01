from pathlib import Path

SERVICE = Path("src/centermanager/services/session_report_service.py").read_text(encoding="utf-8")
GENERATOR = Path("src/centermanager/export/pdf/session_report_generator.py").read_text(encoding="utf-8")


def test_latest_only_output_path():
    assert 'get_paths().session_report_dir' in SERVICE
    assert 'Class_{class_obj.id}_{class_obj.name}' in SERVICE
    assert 'Lesson_{session.session_number}_{lesson_title}' in SERVICE
    assert '/ "latest.pdf"' in SERVICE


def test_generation_uses_temp_then_atomic_replace():
    assert 'with_suffix(".tmp.pdf")' in SERVICE
    assert "os.replace(temp_path, output_path)" in SERVICE


def test_pdf_contains_parent_group_session_sections():
    for text in ("BÁO CÁO BUỔI HỌC", "NỘI DUNG BUỔI HỌC", "BÀI TẬP VỀ NHÀ", "CHUYÊN CẦN"):
        assert text in GENERATOR


def test_pdf_includes_selected_session_highlights():
    assert "ĐIỂM NỔI BẬT HỌC SINH" in GENERATOR
    assert 'data.get("highlights")' in GENERATOR
