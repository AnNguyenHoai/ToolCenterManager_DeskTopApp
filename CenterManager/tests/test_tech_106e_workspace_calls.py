"""TECH-106e: opening the Class and Student workspaces takes few, constant service calls.

Every service is replaced by a proxy that sends arguments and results through
the wire codec, as a remote client does, and counts the calls.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel, QTableWidget
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import centermanager.models  # noqa: F401
from centermanager.core.current_user import CurrentUserContext
from centermanager.database.base import Base
from centermanager.database.seed import seed_roles_and_permissions
from centermanager.events.dispatcher import EventDispatcher
from centermanager.models.assessment import Assessment
from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.class_timeline_event import ClassTimelineEvent
from centermanager.models.enrollment import Enrollment
from centermanager.models.income import Income
from centermanager.models.parent import Parent
from centermanager.models.session import Session
from centermanager.models.session_note import SessionNote
from centermanager.models.student import Student
from centermanager.models.student_highlight import StudentHighlight
from centermanager.services.assessment_service import AssessmentService
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.class_service import ClassService
from centermanager.services.class_timeline_service import ClassTimelineService
from centermanager.services.enrollment_service import EnrollmentService
from centermanager.services.enrollment_transfer_service import EnrollmentTransferService
from centermanager.services.finance_period_service import FinancePeriodService
from centermanager.services.income_service import IncomeService
from centermanager.services.monthly_attendance_exception_service import (
    MonthlyAttendanceExceptionService,
)
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.parent_service import ParentService
from centermanager.services.permission_service import PermissionService
from centermanager.services.session_note_service import SessionNoteService
from centermanager.services.session_service import SessionService
from centermanager.services.student_analytics_service import StudentAnalyticsService
from centermanager.services.student_dashboard_service import StudentDashboardService
from centermanager.services.student_document_service import StudentDocumentService
from centermanager.services.student_filter_service import StudentFilterService
from centermanager.services.student_highlight_service import StudentHighlightService
from centermanager.services.student_note_service import StudentNoteService
from centermanager.services.student_overview_service import StudentOverviewService
from centermanager.services.student_service import StudentService
from centermanager.services.student_summary_service import StudentSummaryService
from centermanager.services.timeline_service import TimelineService
from centermanager.services.tuition_adjustment_service import TuitionAdjustmentService
from centermanager.ui.class_workspace.class_workspace_shell import ClassWorkspaceShell
from centermanager.ui.student_workspace.student_workspace_shell import StudentWorkspaceShell
from centermanager.wire import decode, encode
from centermanager_server.rpc.registry import RPC_METHODS

TODAY = date.today()
# Answered on the client: permissions of the loaded user (TECH-106c), local reports (TECH-107).
LOCAL_METHODS = {"PermissionService.has_permission", "ReportService.get_student_reports"}


class _Remote:
    """A service reached only through encoded arguments and results."""

    def __init__(self, service, calls: list[str]) -> None:
        self._service, self._calls = service, calls

    def __getattr__(self, method: str):
        name = f"{type(self._service).__name__}.{method}"

        def invoke(*args, **kwargs):
            if name not in LOCAL_METHODS:
                service, _, _ = name.partition(".")
                assert method in RPC_METHODS[service], f"{name} is not callable remotely"
                self._calls.append(name)
            args, kwargs = decode(encode(args)), decode(encode(kwargs))
            return decode(encode(getattr(self._service, method)(*args, **kwargs)))

        return invoke


class ReportService:
    def get_student_reports(self, _student_id):
        return []


def _seed(factory, *, sessions: int, classes: int) -> SimpleNamespace:
    with factory() as db:
        seed_roles_and_permissions(db)
    with factory.begin() as db:
        rows = [
            Class(name=f"CLS{n:03d}", course="Python", status="ACTIVE", capacity=20,
                  course_fee=1_000_000, planned_sessions=max(sessions, 1), sessions_per_week=2,
                  duration_months=6, start_date=TODAY - timedelta(days=100))
            for n in range(classes)
        ]
        students = [
            Student(student_code=f"HS{n:03d}", full_name=f"Student {n:03d}", status="ACTIVE")
            for n in range(30)
        ]
        db.add_all([*rows, *students])
        db.flush()
        main, student = rows[0], students[0]
        for item in students[:5]:
            db.add(Enrollment(
                student_id=item.id, class_id=main.id, class_name=main.name, course_name="Python",
                status="ACTIVE", start_date=TODAY - timedelta(days=100),
                agreed_course_fee=Decimal("1000000"), planned_sessions=max(sessions, 1),
                unit_fee=Decimal("20000"), enrolled_from_session=1,
                enrolled_until_session=max(sessions, 1),
            ))
        lessons = [
            Session(class_id=main.id, session_number=n + 1, title=f"Lesson {n + 1}",
                    scheduled_date=TODAY - timedelta(days=sessions - n), status="Completed")
            for n in range(sessions)
        ]
        upcoming = [
            Session(class_id=row.id, session_number=900, title="Next",
                    scheduled_date=TODAY + timedelta(days=2), status="Scheduled")
            for row in rows
        ]
        db.add_all([*lessons, *upcoming])
        db.flush()
        # Every combination of the Assessment column: both, note, highlight, neither.
        for index, lesson in enumerate(lessons):
            if index % 4 in (0, 1):
                db.add(SessionNote(session_id=lesson.id, teaching_progress="COMPLETED",
                                   class_atmosphere="GOOD"))
            if index % 4 in (0, 2):
                db.add_all([
                    StudentHighlight(session_id=lesson.id, student_id=item.id, type="POSITIVE",
                                     title=f"Highlight {item.id}")
                    for item in students[:2]
                ])
            db.add(Attendance(session_id=lesson.id, student_id=student.id, status="Present"))
        base = datetime(2026, 1, 1, 8)
        for number, row in enumerate(rows):
            db.add_all([
                ClassTimelineEvent(class_id=row.id, event_type="ClassUpdated",
                                   title=f"{row.name} event {step}",
                                   created_at=base + timedelta(minutes=number + 7 * step))
                for step in range(8)
            ])
        db.add_all([
            Parent(student_id=student.id, name="Parent A", relation_type="Mother",
                   phone="0900000000", is_primary_contact=True),
            Assessment(student_id=student.id, assessment_date=TODAY, assessment_type="Monthly",
                       overall_score=4, strengths="Logic", improvements="Typing", next_goal="Loops"),
            *[Income(student_id=student.id, class_id=main.id, amount=Decimal("1000"),
                     income_type="Tuition", payment_method="CASH", payment_date=TODAY,
                     status="ACTIVE") for _ in range(3)],
        ])
        return SimpleNamespace(class_=main.id, student=student.id, other_student=students[1].id)


class _App:
    def __init__(self, factory, ids) -> None:
        self.factory, self.ids = factory, ids
        self.calls: list[str] = []
        self.bus = bus = EventDispatcher()
        self.permissions = permissions = PermissionService(factory)
        timeline, class_timeline = TimelineService(factory), ClassTimelineService(factory)
        students = StudentService(
            factory, timeline, event_bus=bus, attachments_root=Path("unused")
        )
        parents = ParentService(factory, timeline, bus)
        assessments = AssessmentService(factory, timeline, event_bus=bus)
        sessions = SessionService(factory, event_bus=bus)
        classes = ClassService(factory, timeline_service=class_timeline, event_bus=bus)
        outstanding = OutstandingService(factory)
        self.local = SimpleNamespace(
            sessions=sessions, notes=SessionNoteService(factory, sessions),
            highlights=StudentHighlightService(factory, sessions, bus),
            class_timeline=class_timeline, classes=classes, students=students,
        )
        self._shared = {
            "student_service": students,
            "session_service": sessions,
            "note_service": self.local.notes,
            "highlight_service": self.local.highlights,
            "class_service": classes,
            "attendance_service": AttendanceService(factory, timeline, permissions, event_bus=bus),
            "enrollment_transfer_service": EnrollmentTransferService.from_class_service(classes),
        }
        self._student_only = {
            "parent_service": parents,
            "timeline_service": timeline,
            "assessment_service": assessments,
            "summary_service": StudentSummaryService(
                students, parents, assessments, timeline, factory
            ),
            "dashboard_service": StudentDashboardService(factory),
            "student_note_service": StudentNoteService(factory, timeline),
            "document_service": StudentDocumentService(
                factory, timeline, attachments_root=Path("unused")
            ),
            "analytics_service": StudentAnalyticsService(factory),
            "filter_service": StudentFilterService(factory),
            "income_service": IncomeService(
                factory, students, classes, timeline, permissions, event_bus=bus
            ),
            "enrollment_service": EnrollmentService(factory, event_bus=bus),
            "permission_service": permissions,
            "outstanding_service": outstanding,
            "report_service": ReportService(),
            "finance_period_service": FinancePeriodService(factory),
            "tuition_adjustment_service": TuitionAdjustmentService(factory, event_bus=bus),
            "student_overview_service": StudentOverviewService(factory, outstanding),
        }
        self._class_only = {
            "timeline_service": class_timeline,
            "monthly_attendance_exception_service": MonthlyAttendanceExceptionService(factory),
        }
        self._platform = {
            "platform_context": SimpleNamespace(),
            "collaboration_manager": SimpleNamespace(
                _event_bus=bus, is_initialized=lambda: False, ensure_write=lambda: False
            ),
            "notification_service": SimpleNamespace(notify=lambda *_args: None),
        }

    def _remote(self, services: dict) -> dict:
        return {key: _Remote(service, self.calls) for key, service in services.items()}

    def class_workspace(self) -> ClassWorkspaceShell:
        return ClassWorkspaceShell(
            **self._remote(self._shared), **self._remote(self._class_only), **self._platform,
            assignment_service=None, session_report_service=None, event_bus=self.bus,
        )

    def student_workspace(self) -> StudentWorkspaceShell:
        return StudentWorkspaceShell(
            **self._remote(self._shared), **self._remote(self._student_only), **self._platform,
            export_service=None, import_service=None,
        )

    def counted(self, action) -> Counter:
        self.calls.clear()
        action()
        return Counter(self.calls)


@pytest.fixture
def make_app(tmp_path, qapp):
    engines, contexts = [], []

    def make(*, sessions: int = 24, classes: int = 10) -> _App:
        engine = create_engine(f"sqlite:///{tmp_path / f'app{len(engines)}.db'}")
        engines.append(engine)
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        app = _App(factory, _seed(factory, sessions=sessions, classes=classes))
        admin = app.permissions.get_user(app.permissions.get_user_by_username("admin").id)
        context = CurrentUserContext(admin)
        context.__enter__()
        contexts.append(context)
        return app

    yield make
    for context in reversed(contexts):
        context.__exit__(None, None, None)
    for engine in engines:
        engine.dispose()


def _table(table: QTableWidget) -> list[list[str]]:
    return [
        [table.item(row, column).text() if table.item(row, column) else ""
         for column in range(table.columnCount())]
        for row in range(table.rowCount())
    ]


def _texts(widget) -> list[str]:
    return [label.text() for label in widget.findChildren(QLabel)]


@contextmanager
def _count_queries(app: _App):
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_rest):
        statements.append(statement)

    engine = app.factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _batch_results(app: _App) -> dict[str, tuple[object, object]]:
    """Each batch read next to the single-item reads it replaces."""
    local = app.local
    class_ids = [row.id for row in local.classes.list_classes()]
    session_ids = [row.id for row in local.sessions.get_sessions_for_class(app.ids.class_)]

    def ids(rows):
        return [row.id for row in rows]

    notes = local.notes.get_notes_for_sessions(session_ids)
    single_notes = {key: local.notes.get_note(key) for key in session_ids}
    return {
        "sessions": (
            {k: ids(v) for k, v in local.sessions.get_sessions_for_classes(class_ids).items()},
            {k: ids(local.sessions.get_sessions_for_class(k)) for k in class_ids},
        ),
        "notes": (
            {key: note.id for key, note in notes.items()},
            {key: note.id for key, note in single_notes.items() if note is not None},
        ),
        "highlights": (
            {
                key: sorted((row.id, row.student.full_name) for row in rows)
                for key, rows in local.highlights.get_highlights_for_sessions(session_ids).items()
            },
            {
                key: sorted(
                    (row.id, row.student.full_name)
                    for row in local.highlights.get_highlights_for_session(key)
                )
                for key in session_ids
            },
        ),
        **{
            f"timeline limit={limit}": (
                {
                    k: ids(v)
                    for k, v in local.class_timeline.get_timelines_for_classes(
                        class_ids, limit=limit
                    ).items()
                },
                {k: ids(local.class_timeline.get_class_timeline(k, limit)) for k in class_ids},
            )
            for limit in (None, 5)
        },
    }


def test_batch_reads_equal_the_single_item_reads(make_app) -> None:
    for name, (batch, single) in _batch_results(make_app()).items():
        assert batch == single, name
        assert any(single.values()), name


def test_batch_reads_of_nothing_run_no_query(make_app) -> None:
    app = make_app(sessions=1, classes=1)
    with _count_queries(app) as statements:
        assert app.local.sessions.get_sessions_for_classes([]) == {}
        assert app.local.notes.get_notes_for_sessions([]) == {}
        assert app.local.highlights.get_highlights_for_sessions([]) == {}
        assert app.local.class_timeline.get_timelines_for_classes([], limit=5) == {}
    assert statements == []


def test_each_batch_read_runs_one_query_for_any_size(make_app) -> None:
    app = make_app(sessions=50, classes=30)
    class_ids = [row.id for row in app.local.classes.list_classes()]
    session_ids = [row.id for row in app.local.sessions.get_sessions_for_class(app.ids.class_)]
    for read in (
        lambda: app.local.sessions.get_sessions_for_classes(class_ids),
        lambda: app.local.notes.get_notes_for_sessions(session_ids),
        lambda: app.local.highlights.get_highlights_for_sessions(session_ids),
        lambda: app.local.class_timeline.get_timelines_for_classes(class_ids, limit=5),
    ):
        with _count_queries(app) as statements:
            read()
        assert len(statements) == 1, statements


def test_opening_the_class_workspace(make_app) -> None:
    app = make_app()
    calls = app.counted(app.class_workspace)
    assert sum(calls.values()) <= 8, calls


def test_opening_a_class(make_app) -> None:
    app = make_app()
    shell = app.class_workspace()
    calls = app.counted(lambda: shell.show_class(app.ids.class_))
    assert sum(calls.values()) <= 8, calls


def test_opening_a_student(make_app) -> None:
    app = make_app()
    shell = app.student_workspace()
    calls = app.counted(lambda: shell.show_student(app.ids.student))
    assert sum(calls.values()) <= 10, calls
    assert max(calls.values()) == 1, calls


def test_every_student_tab_loads_once_when_opened(make_app) -> None:
    app = make_app()
    shell = app.student_workspace()
    shell.show_student(app.ids.student)
    tabs = shell.detail_page.tab_widget
    for index in range(1, tabs.count()):
        calls = app.counted(lambda: tabs.setCurrentIndex(index))
        assert sum(calls.values()) <= 10, calls
        assert calls["EnrollmentService.get_student_history"] <= 1
    # Nothing changed, so going back to loaded tabs needs no call.
    assert not app.counted(lambda: [tabs.setCurrentIndex(i) for i in range(tabs.count())])


def test_entering_the_student_list(make_app) -> None:
    app = make_app()
    shell = app.student_workspace()
    shell.start()
    calls = app.counted(lambda: shell.navigate_to("students"))
    assert sum(calls.values()) <= 7, calls
    assert calls["StudentService.search_students_page"] == 1


def test_student_dashboard_refreshes_once(make_app) -> None:
    app = make_app()
    shell = app.student_workspace()
    calls = app.counted(lambda: shell.navigate_to("dashboard"))
    assert max(calls.values()) == 1, calls
    # A list change while the dashboard is visible, such as an import, updates it once.
    calls = app.counted(shell.list_page.refresh)
    assert calls["StudentDashboardService.get_stats"] == 1


def test_calls_do_not_grow_with_the_data(make_app) -> None:
    def measure(*, sessions: int, classes: int) -> list[Counter]:
        app = make_app(sessions=sessions, classes=classes)
        opened = []
        results = [app.counted(lambda: opened.append(app.class_workspace()))]
        results.append(app.counted(lambda: opened[0].show_class(app.ids.class_)))
        opened.append(app.student_workspace())
        results.append(app.counted(lambda: opened[1].show_student(app.ids.student)))
        results.append(app.counted(lambda: opened[1].navigate_to("students")))
        return results

    small = measure(sessions=10, classes=5)
    assert small == measure(sessions=50, classes=5)
    assert small == measure(sessions=10, classes=30)


def test_schedule_table_shows_each_assessment_state(make_app) -> None:
    app = make_app()
    shell = app.class_workspace()
    shell.show_class(app.ids.class_)
    expected = []
    missing = app._shared["attendance_service"].get_missing_attendance_counts(app.ids.class_)
    for lesson in app.local.sessions.get_sessions_for_class(app.ids.class_):
        note = app.local.notes.get_note(lesson.id)
        highlights = app.local.highlights.get_highlights_for_session(lesson.id)
        expected.append([
            f"#{lesson.session_number}", lesson.scheduled_date.strftime("%d/%m/%Y"), "",
            lesson.title,
            {(True, True): "✅ Complete", (True, False): "📝 Note only",
             (False, True): "⭐ Highlights only", (False, False): "❌ No assessment"}[
                 bool(note), bool(highlights)],
            f"{lesson.status} · Thiếu điểm danh: {missing[lesson.id]}" if lesson.id in missing
            else lesson.status, "",
        ])
    assert missing
    assert len({row[4] for row in expected}) == 4
    assert _table(shell.detail_page.schedule_widget.table) == expected


def test_class_dashboard_shows_the_newest_events_of_all_classes(make_app) -> None:
    app = make_app()
    page = app.class_workspace().dashboard_page
    events = [
        (item.created_at, item.title, row.name)
        for row in app.local.classes.list_classes()
        for item in app.local.class_timeline.get_class_timeline(row.id, limit=5)
    ]
    newest = sorted(events, key=lambda row: row[0], reverse=True)[:10]
    shown = [
        _texts(page.recent_list.itemWidget(page.recent_list.item(index)))
        for index in range(page.recent_list.count())
    ]
    assert len(shown) == 10
    for texts, (_time, title, class_name) in zip(shown, newest, strict=True):
        assert title in texts and f"Class: {class_name}" in texts
    # One session of each class falls in the next seven days.
    assert page.upcoming_label.text() == "10 sessions scheduled in the next 7 days."


def test_an_opened_tab_never_shows_the_previous_student(make_app) -> None:
    app = make_app()
    shell = app.student_workspace()
    page = shell.detail_page
    enrollment = page.tab_widget.indexOf(page.enrollment_tab)
    shell.show_student(app.ids.student)
    page.tab_widget.setCurrentIndex(enrollment)
    page.tab_widget.setCurrentIndex(0)
    shell.show_student(app.ids.other_student)
    page.tab_widget.setCurrentIndex(enrollment)
    assert page.enrollment_widget._student_id == app.ids.other_student


def test_a_failed_tab_shows_the_error_and_loads_on_retry(make_app, monkeypatch) -> None:
    app = make_app()
    shell = app.student_workspace()
    page = shell.detail_page
    shell.show_student(app.ids.student)

    def fail(_student_id):
        raise RuntimeError("server unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(page.attendance_widget, "set_student", fail)
        page.tab_widget.setCurrentWidget(page.attendance_widget)
        assert page.content_state_stack.currentWidget() is page._error_state
    calls = app.counted(page.refresh_current_student)
    assert page.content_state_stack.currentWidget() is page.tab_widget
    assert any(name.startswith("AttendanceService.") for name in calls)
