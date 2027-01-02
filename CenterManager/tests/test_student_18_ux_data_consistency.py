from centermanager.ui.student_workspace import student_list_page
from pathlib import Path

SOURCE = Path("src/centermanager/ui/student_workspace/student_list_page.py").read_text(encoding="utf-8")

def test_status_filter_covers_active_and_archived():
    assert set(student_list_page._STATUS.values()) == {"ACTIVE", "ARCHIVED"}

def test_search_and_every_filter_go_to_the_server_together():
    start = SOURCE.index("def _page_request")
    end = SOURCE.index("def page_reads", start)
    section = SOURCE[start:end]
    for name in ("search_text", "status", "class_id", "tuition", "enrollment_status", "assessment_status"):
        assert name in section

def test_search_matches_parent_name_and_phone_without_per_row_service_queries():
    repository = Path("src/centermanager/repositories/student_repository.py").read_text(encoding="utf-8")

    assert "self._overview_service.list_student_page(" in SOURCE
    assert "get_parents_for_student" not in SOURCE
    assert "Student.parents.any(" in repository
    assert "Parent.phone.ilike" in repository
    assert "Parent.name.ilike" in repository

def test_refresh_clears_stale_selection():
    start = SOURCE.index("def refresh")
    end = SOURCE.index("def show_add_dialog", start)
    section = SOURCE[start:end]
    assert "self._selected_ids = []" in section
    assert "self._update_bulk_bar()" in section

def test_context_menu_disables_mutations_in_read_only_mode():
    start = SOURCE.index("def _on_context_menu")
    end = SOURCE.index("def _archive_student", start)
    section = SOURCE[start:end]
    assert "can_write = self._write_enabled or self.can_write()" in section
    assert section.count("action.setEnabled(can_write)") == 1
    assert section.count("offer(") >= 4  # its definition and three actions

def test_filter_dialog_preserves_base_for_search_and_sort():
    start = SOURCE.index("def show_filter_dialog")
    end = SOURCE.index("def _id_of_row", start)
    section = SOURCE[start:end]
    assert "self._set_more_filters(dialog.get_filter())" in section
    assert "self._show_first_page()" in section