
from pathlib import Path

PROFILE = Path("src/centermanager/ui/employee_workspace/employee_list_page.py").read_text(encoding="utf-8")
SCHEDULE = Path("src/centermanager/ui/employee_workspace/employee_schedule_widget.py").read_text(encoding="utf-8")
WORKING = Path("src/centermanager/ui/employee_workspace/employee_working_time_widget.py").read_text(encoding="utf-8")


def test_management_profile_is_tabbed_and_embedded():
    assert 'self.tabs = Tabs(self)' in PROFILE
    assert 'self.tabs.addTab(scroll, "Hồ sơ")' in PROFILE
    assert 'self.tabs.addTab(page, "Lịch làm việc")' in PROFILE
    assert 'self.tabs.addTab(page, "Chấm công")' in PROFILE
    assert 'self.tabs.addTab(page, "Tài liệu")' in PROFILE
    assert 'self.setWindowFlags(Qt.WindowType.Widget)' in PROFILE


def test_profile_has_explicit_in_window_back_navigation():
    assert 'PageHead("Nhân viên", back="Quay lại" if self.embedded else None' in PROFILE
    assert 'self.back_btn = self.head.back_button' in PROFILE
    assert 'self.head.back_clicked.connect(self.back_requested)' in PROFILE


def test_schedule_tables_have_usable_minimum_height():
    # PR A moved these tables into focused tabs and centralized sizing in
    # configure_employee_table(). Keep the regression contract aligned with
    # the actual layout mechanism instead of requiring the retired direct
    # setMinimumHeight() calls.
    assert 'configure_employee_table(self.rules, RULE_COLUMNS, row_height=38, minimum_height=180)' in SCHEDULE
    assert 'minimum_height=180' in SCHEDULE
    assert 'EmployeeTableColumn("stretch", None, LEFT)' in SCHEDULE


def test_working_time_table_has_usable_height_and_self_mode_controls():
    assert 'minimum_height=280' in WORKING
    assert 'if self.management:' in WORKING
    assert 'self.add' in WORKING
    assert 'self.edit' in WORKING
    assert 'self.delete' in WORKING
