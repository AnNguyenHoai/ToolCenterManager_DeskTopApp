"""How long each screen takes to open when the server is 50 ms away.

The times are recorded, not judged: the job summary shows the table. The number
of calls of a Finance, Teacher, Employee or Administration page has a limit.
"""

from __future__ import annotations

import os
import time

from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from desktop_app import DesktopApp
from test_rpc_reads import PASSWORD

ROUND_TRIP = 0.05
MOST_CALLS = 10  # the limit of Issues #65 and #68
LIMITED = ("Tài chính:", "Giáo viên:", "Nhân sự:", "Quản trị:", "Form thêm khoản thu")


def _screens(app: DesktopApp, ids):
    """Name and action; an action returns what it measured itself, if anything."""
    window, students, classes = app.window, app.students, app.classes
    finance = window.finance_workspace
    teachers, employees = window.teacher_workspace, window.employee_workspace

    def tab(name: str) -> None:
        page = students.detail_page
        page.tab_widget.setCurrentWidget(getattr(page, name))

    def session():
        opened = []

        def look(dialog) -> None:
            opened.append((app.attempts, time.perf_counter()))
            dialog.close_btn.click()

        app.answer(SessionDetailDialog, look)
        classes.detail_page.schedule_widget._open_session_detail(ids.session)
        return opened[0]

    def income_form():
        opened = []

        def look(dialog) -> None:
            opened.append((app.attempts, time.perf_counter()))
            dialog.reject()

        finance.navigate_to("income")
        app.start_action()
        app.answer(IncomeFormDialog, look)
        finance.income_page.add_btn.click()
        return opened[0]

    def employee() -> None:
        page = employees.list_page
        page.edit_selected(
            next(n for n, row in enumerate(page.filtered) if row["_id"] == ids.employee))

    def employee_tab(name: str) -> None:
        tabs = employees.profile_page.tabs
        tabs.setCurrentIndex(next(n for n in range(tabs.count()) if tabs.tabText(n) == name))

    return (
        ("Trang chủ", window.home_page.refresh),
        ("Học sinh: tổng quan", lambda: window._on_workspace_selected("student")),
        ("Học sinh: danh sách", lambda: students.navigate_to("students")),
        ("Học sinh: Overview theo tháng", lambda: students.navigate_to("overview")),
        ("Học sinh: phân tích", lambda: students.navigate_to("analytics")),
        ("Hồ sơ một học sinh", lambda: students.show_student(ids.student)),
        ("Hồ sơ: tab ghi danh", lambda: tab("enrollment_tab")),
        ("Hồ sơ: tab tài chính", lambda: tab("finance_scroll_tab")),
        ("Hồ sơ: tab điểm danh", lambda: tab("attendance_widget")),
        ("Lớp: tổng quan", lambda: window._on_workspace_selected("class")),
        ("Lớp: lớp đang học", lambda: classes.navigate_to("overview")),
        ("Lớp: danh sách", lambda: classes.navigate_to("classes")),
        ("Lớp: điểm danh theo tháng", lambda: classes.navigate_to("monthly_attendance")),
        ("Chi tiết một lớp", lambda: classes.show_class(ids.class_)),
        ("Chi tiết một buổi học", session),
        ("Tài chính: tổng quan", lambda: window._on_workspace_selected("finance")),
        ("Tài chính: khoản thu", lambda: finance.navigate_to("income")),
        ("Tài chính: khoản chi", lambda: finance.navigate_to("expense")),
        ("Tài chính: chuyển ví", lambda: finance.navigate_to("wallet_transfer")),
        ("Tài chính: công nợ", lambda: finance.navigate_to("outstanding")),
        ("Tài chính: chốt sổ", lambda: finance.navigate_to("settlement")),
        ("Tài chính: kiểm tra dữ liệu", lambda: finance.navigate_to("diagnostics")),
        ("Tài chính: đổi kỳ", lambda: finance.period_combo.setCurrentIndex(1)),
        ("Form thêm khoản thu", income_form),
        ("Giáo viên: tổng quan", lambda: window._on_workspace_selected("teacher")),
        ("Giáo viên: danh sách", lambda: teachers.navigate_to("teachers")),
        ("Giáo viên: hồ sơ", lambda: teachers._on_teacher_selected(ids.teacher)),
        ("Nhân sự: danh sách", lambda: window._on_workspace_selected("employee")),
        ("Nhân sự: đăng ký lịch", lambda: employees.navigate_to("registrations")),
        ("Nhân sự: về danh sách", lambda: employees.navigate_to("employees")),
        ("Nhân sự: hồ sơ", employee),
        ("Nhân sự: tab lịch làm", lambda: employee_tab("Schedule")),
        ("Nhân sự: tab chấm công", lambda: employee_tab("Attendance")),
    )


def _admin_screens(app: DesktopApp, _ids):
    window = app.window
    return (
        ("Quản trị: tài khoản", lambda: window._on_workspace_selected("admin")),
        *((f"Quản trị: {name}", lambda page=page: window.admin_workspace.navigate_to(page))
          for name, page in (
              ("vai trò", "roles"), ("nhật ký", "audit"), ("cài đặt", "settings"))),
    )


def test_screen_opening_times(server, database, link, capsys) -> None:
    url = link(round_trip=ROUND_TRIP).url
    rows: list[tuple[str, int, float]] = []

    for username, screens in (("manager", _screens), ("admin", _admin_screens)):
        def work(app) -> None:
            for name, open_screen in screens(app, database.ids):
                app.start_action()
                started = time.perf_counter()
                measured = open_screen()
                app.settle()
                calls, finished = measured or (app.attempts, time.perf_counter())
                rows.append((name, calls, (finished - started) * 1000))
                assert not app.banner.isVisible(), name

        app = DesktopApp(url)
        app.run(username, PASSWORD, work)
        assert app.boxes == []

    for name, calls, duration in rows:
        assert calls > 0, name
        if name.startswith(LIMITED):
            assert calls <= MOST_CALLS, f"{name}: {calls} calls"
        assert duration >= calls * ROUND_TRIP * 1000, f"{name}: the delay was not applied"
    table = "\n".join([
        f"### Thời gian mở màn hình, thêm {ROUND_TRIP * 1000:.0f} ms cho mỗi lần gọi server", "",
        "| Màn hình | Số lần gọi server | Thời gian (ms) |", "|---|---:|---:|",
        *(f"| {name} | {calls} | {duration:.0f} |" for name, calls, duration in rows), "",
    ])
    with capsys.disabled():
        print("\n" + table)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write(table + "\n")
