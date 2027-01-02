from pathlib import Path

DETAIL = Path("src/centermanager/ui/student_workspace/student_detail_page.py").read_text(encoding="utf-8")
REPORTS = Path("src/centermanager/ui/student_workspace/report_list_widget.py").read_text(encoding="utf-8")


def test_detail_has_single_authoritative_refresh_path():
    assert "def refresh_current_student" in DETAIL
    assert "self.load_student(self._current_student_id)" in DETAIL
    changed = DETAIL[DETAIL.index("def _on_data_changed"):DETAIL.index("def _export_pdf")]
    assert "show_change(self, self.refresh_current_student)" in changed


def test_load_refreshes_all_detail_surfaces():
    load = DETAIL[DETAIL.index("def load_student"):DETAIL.index("def _populate_aside")]
    for call in ("self._populate_aside(student)", "self._populate_enrollment(student)", "self._populate_documents(student)", "self._populate_financial(student.id)",
                 "self._populate_attendance(student.id)"):
        assert call in load


def test_write_mode_covers_parent_mutation_controls():
    assert '(self.add_parent_btn, ("ParentService.create_parent",), None)' in DETAIL
    assert "button.setEnabled(enabled)" in DETAIL


def test_financial_changes_refresh_detail_and_notify_shell():
    assert "self.financial_tab.financial_updated.connect(self._on_data_changed)" in DETAIL


def test_report_write_mode_repaints_existing_rows():
    method = REPORTS[REPORTS.index("def set_write_enabled"):]
    assert "self._update_list()" in method
