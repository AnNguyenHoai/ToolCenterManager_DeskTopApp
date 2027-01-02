"""How long each screen takes to open when the server is 150 ms away (Issue #142).

A page may ask the server twice, must be complete soon after, and must not keep the
window from answering meanwhile. The job summary shows the table. The number of calls
of a Finance, Teacher, Employee or Administration page has a limit of its own.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

from PySide6.QtWidgets import QApplication

from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.page_loading import refresh_page
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from desktop_app import DesktopApp
from test_rpc_reads import PASSWORD

ROUND_TRIP = 0.15
MOST_TRIPS = 2
LONGEST_FREEZE = 200  # ms
LONGEST_OPENING = 600  # ms
MOST_CALLS = 10  # the limit of Issues #65 and #68
LIMITED = ("Tài chính:", "Giáo viên:", "Nhân sự:", "Quản trị:", "Form thêm khoản thu")
DIALOGS = ("Chi tiết một buổi học", "Form thêm khoản thu")
# Their own freeze is watched by test_actions.py.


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
            opened.append(time.perf_counter())
            dialog.close_btn.click()

        app.answer(SessionDetailDialog, look)
        classes.detail_page.schedule_widget._open_session_detail(ids.session)
        app.settle()
        return opened[0]

    def income_form():
        opened = []

        def look(dialog) -> None:
            opened.append(time.perf_counter())
            dialog.reject()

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
        ("Trang chủ", window.home_page._on_refresh_clicked),
        ("Học sinh: tổng quan", lambda: window._on_workspace_selected("student")),
        ("Học sinh: danh sách", lambda: students.navigate_to("students")),
        ("Học sinh: Overview theo tháng", lambda: students.navigate_to("overview")),
        ("Học sinh: phân tích", lambda: students.navigate_to("analytics")),
        ("Hồ sơ một học sinh", lambda: students.show_student(ids.student)),
        # The tab "Lớp và hợp đồng" is the first one: it is part of the line above.
        ("Hồ sơ: tab học phí", lambda: tab("finance_scroll_tab")),
        ("Hồ sơ: tab điểm danh", lambda: tab("attendance_widget")),
        ("Hồ sơ: tab đánh giá", lambda: tab("assessment_tab")),
        ("Hồ sơ: tab tài liệu", lambda: tab("documents_tab")),
        ("Lớp: tổng quan", lambda: window._on_workspace_selected("class")),
        ("Lớp: lớp đang học", lambda: classes.navigate_to("overview")),
        ("Lớp: danh sách", lambda: classes.navigate_to("classes")),
        ("Lớp: điểm danh theo tháng", lambda: classes.navigate_to("monthly_attendance")),
        ("Chi tiết một lớp", lambda: classes.show_class(ids.class_)),
        ("Chi tiết một buổi học", session),
        ("Tài chính: tổng quan", lambda: window._on_workspace_selected("finance")),
        ("Tài chính: khoản thu", lambda: finance.navigate_to("income")),
        ("Form thêm khoản thu", income_form),
        ("Tài chính: khoản chi", lambda: finance.navigate_to("expense")),
        ("Tài chính: chuyển ví", lambda: finance.navigate_to("wallet_transfer")),
        ("Tài chính: công nợ", lambda: finance.navigate_to("outstanding")),
        ("Tài chính: chốt sổ", lambda: finance.navigate_to("settlement")),
        ("Tài chính: kiểm tra dữ liệu", lambda: finance.navigate_to("diagnostics")),
        ("Tài chính: đổi kỳ", lambda: finance.period_combo.setCurrentIndex(1)),
        ("Giáo viên: tổng quan", lambda: window._on_workspace_selected("teacher")),
        ("Giáo viên: danh sách", lambda: teachers.navigate_to("teachers")),
        ("Giáo viên: hồ sơ", lambda: teachers._on_teacher_selected(ids.teacher)),
        ("Nhân sự: danh sách", lambda: window._on_workspace_selected("employee")),
        ("Nhân sự: đăng ký lịch", lambda: employees.navigate_to("registrations")),
        ("Nhân sự: về danh sách", lambda: (
            employees.navigate_to("employees"), refresh_page(employees.list_page))),
        ("Nhân sự: hồ sơ", employee),
        ("Nhân sự: tab lịch làm", lambda: employee_tab("Lịch làm việc")),
        ("Nhân sự: tab chấm công", lambda: employee_tab("Chấm công")),
    )


def _admin_screens(app: DesktopApp, _ids):
    window = app.window
    return (
        ("Quản trị: tài khoản", lambda: window._on_workspace_selected("admin")),
        *((f"Quản trị: {name}", lambda page=page: window.admin_workspace.navigate_to(page))
          for name, page in (
              ("vai trò", "roles"), ("nhật ký", "audit"), ("cài đặt", "settings"))),
    )


@dataclass
class _Opening:
    calls: int
    trips: int
    freeze: float  # ms, the longest time in which the window did not answer
    total: float  # ms, until everything is there

    def __post_init__(self) -> None:
        self.quick = self.freeze <= LONGEST_FREEZE and self.total <= LONGEST_OPENING


def _open(app: DesktopApp, open_screen) -> _Opening:
    """Do what the user does, and watch the event loop until the page is there."""
    app.start_action()
    started = step = time.perf_counter()
    measured = open_screen()  # by the screen itself, if it is a dialog
    finished = measured if isinstance(measured, float) else None
    freeze = (finished or time.perf_counter()) - step
    while finished is None:
        step = time.perf_counter()
        QApplication.processEvents()
        now = time.perf_counter()
        freeze = max(freeze, now - step)
        if not app.window.page_loader.is_loading():
            finished = now
        else:
            time.sleep(0.001)
    return _Opening(app.attempts, app.trips, freeze * 1000, (finished - started) * 1000)


def test_screen_opening_times(server, database, link, capsys) -> None:
    url = link(round_trip=ROUND_TRIP).url
    best: dict[str, _Opening] = {}

    def measure() -> None:
        for username, screens in (("manager", _screens), ("admin", _admin_screens)):
            def work(app) -> None:
                for name, open_screen in screens(app, database.ids):
                    opening = _open(app, open_screen)
                    assert not app.banner.isVisible(), name
                    if name not in best or opening.total < best[name].total:
                        best[name] = opening

            app = DesktopApp(url)
            app.run(username, PASSWORD, work)
            assert app.boxes == []

    def slow() -> list[str]:
        return [name for name, opening in best.items()
                if (opening.total > LONGEST_OPENING if name in DIALOGS else not opening.quick)]

    # Something else on this computer can slow down one run, but not the same page thrice.
    for _ in range(3):
        measure()
        if not slow():
            break

    table = "\n".join([
        f"### Thời gian mở màn hình, thêm {ROUND_TRIP * 1000:.0f} ms cho mỗi chuyến tới server",
        "",
        "| Màn hình | Số lượt gọi | Số chuyến | Cửa sổ đứng lâu nhất (ms) | Hiện đủ (ms) |",
        "|---|---:|---:|---:|---:|",
        *(f"| {name} | {item.calls} | {item.trips} | {item.freeze:.0f} | {item.total:.0f} |"
          for name, item in best.items()), "",
    ])
    with capsys.disabled():
        print("\n" + table)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write(table + "\n")

    for name, opening in best.items():
        assert opening.calls > 0, name
        if name.startswith(LIMITED):
            assert opening.calls <= MOST_CALLS, f"{name}: {opening}"
        assert opening.trips <= MOST_TRIPS, f"{name}: {opening}"
        assert opening.total >= opening.trips * ROUND_TRIP * 1000, f"{name}: no delay"
    assert slow() == []
