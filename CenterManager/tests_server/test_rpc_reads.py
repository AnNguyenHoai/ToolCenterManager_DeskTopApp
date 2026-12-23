"""TECH-106a: every read RPC equals the direct service call and enforces its policy."""

from __future__ import annotations

import inspect
import os
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

import centermanager.models  # noqa: F401
from centermanager.core.capabilities import Capability
from centermanager.core.current_user import CurrentUserContext
from centermanager.database.base import Base
from centermanager.dto.student_filter_dto import StudentFilter
from centermanager.events.dispatcher import EventDispatcher
from centermanager.models.assessment import Assessment
from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.class_timeline_event import ClassTimelineEvent
from centermanager.models.document import Document
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_freeze import EnrollmentFreeze
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.income import Income
from centermanager.models.note import Note
from centermanager.models.parent import Parent
from centermanager.models.permission import Permission
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.models.session_note import SessionNote
from centermanager.models.student import Student
from centermanager.models.student_highlight import StudentHighlight
from centermanager.models.teacher import Teacher
from centermanager.models.teacher_assignment import TeacherAssignment
from centermanager.models.timeline_event import TimelineEvent
from centermanager.models.user import User
from centermanager.security.password import hash_password
from centermanager.services.assessment_service import AssessmentService
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.class_service import ClassNotFoundError, ClassService
from centermanager.services.class_timeline_service import ClassTimelineService
from centermanager.services.enrollment_service import EnrollmentNotFoundError, EnrollmentService
from centermanager.services.enrollment_transfer_service import (
    EnrollmentTransferService,
    EnrollmentTransferValidationError,
)
from centermanager.services.finance_period_service import FinancePeriodService
from centermanager.services.home_dashboard_service import HomeDashboardService
from centermanager.services.income_service import IncomeService
from centermanager.services.monthly_attendance_exception_service import (
    MonthlyAttendanceExceptionService,
)
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.parent_service import ParentService
from centermanager.services.permission_service import PermissionDeniedError, PermissionService
from centermanager.services.session_note_service import SessionNoteService
from centermanager.services.session_service import SessionNotFoundError, SessionService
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
from centermanager.services.tuition_adjustment_service import (
    TuitionAdjustmentService,
    TuitionAdjustmentValidationError,
)
from centermanager.wire import decode, decode_exception, encode
from centermanager_server.app import create_app
from centermanager_server.rpc.registry import RPC_METHODS, Requires, ServiceEnforced
from centermanager_server.settings import Settings
import staff_cases

PASSWORD = "Correct-Horse-123!"
TODAY = date.today()
# More rows than any default limit in the allowlist (10, 20 or 5).
BULK_STUDENTS = 25
MISSING_ID = 99999999

# The approved capability of every read method (Issue #42), kept apart from the
# registry so that changing a policy there fails here.
EXPECTED_CAPABILITY = {
    Capability.STUDENT_VIEW: {
        "StudentService.get_student",
        "StudentService.get_student_by_code",
        "StudentService.list_students",
        "StudentService.list_active_non_archived_students",
        "StudentService.search_students",
        "StudentService.search_students_page",
        "StudentService.get_student_with_relations",
        "ParentService.get_parents_for_student",
        "StudentSummaryService.get_summary",
        "AssessmentService.get_assessment",
        "AssessmentService.get_assessments_for_student",
        "AssessmentService.get_latest_assessment",
        "AssessmentService.get_all_assessments_with_student",
        "AssessmentService.get_assessments_for_student_with_student",
        "StudentNoteService.get_notes_for_student",
        "StudentNoteService.get_note_by_id",
        "TimelineService.get_student_timeline",
        "StudentDashboardService.get_stats",
        "StudentDashboardService.get_recent_activities",
        "StudentDashboardService.get_students_requiring_attention",
        "StudentDashboardService.get_upcoming_events",
        "StudentDashboardService.get_quick_insights",
        "StudentDashboardService.get_today_summary",
        "StudentFilterService.filter_students",
        "StudentAnalyticsService.get_dashboard_analytics",
        "StudentAnalyticsService.get_recent_students",
        "StudentDocumentService.get_documents_for_student",
        "StudentOverviewService.list_rows",
        "EnrollmentService.get_student_history",
        "EnrollmentService.preview_enrollment_pricing",
        "EnrollmentTransferService.preview",
    },
    Capability.CLASS_VIEW: {
        "ClassService.get_class",
        "ClassService.get_class_with_details",
        "ClassService.get_archived_class_with_details",
        "ClassService.get_historical_enrolled_students",
        "ClassService.get_enrolled_students",
        "ClassService.get_assigned_teachers",
        "ClassService.list_classes",
        "ClassService.list_archived_classes",
        "ClassService.get_active_class_overview",
        "ClassService.search_classes",
        "ClassService.list_active_teachers",
        "ClassService.list_active_students",
        "ClassService.get_active_enrollment",
        "ClassService.get_student_enrollments",
        "ClassService.get_latest_restorable_enrollment",
        "ClassService.find_legacy_enrollment_duplicates",
        "ClassService.preview_enrollment_pricing",
        "ClassTimelineService.get_class_timeline",
        "ClassTimelineService.get_timelines_for_classes",
        "EnrollmentService.get_active_students",
        "EnrollmentService.get_latest_restorable",
        "EnrollmentService.list_freezes",
    },
    Capability.LESSON_VIEW: {
        "SessionService.get_session",
        "SessionService.get_sessions_for_class",
        "SessionService.get_sessions_for_classes",
        "SessionNoteService.get_note",
        "SessionNoteService.get_notes_for_sessions",
        "StudentHighlightService.get_highlights_for_session",
        "StudentHighlightService.get_highlights_for_sessions",
        "StudentHighlightService.get_highlights_for_student",
    },
    Capability.ATTENDANCE_VIEW: {
        "AttendanceService.get_roster_for_session",
        "AttendanceService.can_edit_session_attendance",
        "AttendanceService.get_attendance_for_session",
        "AttendanceService.get_attendance_for_student",
        "AttendanceService.get_summary_for_session",
        "AttendanceService.get_session_attendance_overview",
        "AttendanceService.get_attendance_rate_for_student",
        "MonthlyAttendanceExceptionService.list_rows",
    },
    Capability.FINANCE_VIEW: {
        "OutstandingService.get_student_summary",
        "IncomeService.list_incomes",
        "FinancePeriodService.get_active_period",
        "TuitionAdjustmentService.preview",
    },
    **staff_cases.EXPECTED_CAPABILITY,
}
# Reads that need every capability listed (D-016).
EXPECTED_SEVERAL = {
    "ClassService.preview_archive_class": (Capability.CLASS_DELETE, Capability.FINANCE_VIEW),
}
SERVICE_ENFORCED = {
    "HomeDashboardService.get_workspace_summaries", *staff_cases.SERVICE_ENFORCED_READS
}

READ_METHODS = {
    f"{service}.{method}"
    for service, policies in RPC_METHODS.items()
    for method, policy in policies.items()
    if not policy.writes
}

# name -> (ids -> (args, kwargs)). Every read method needs at least one case.
PARITY_CASES = {
    "StudentService.get_student": lambda i: ((i.student,), {}),
    "StudentService.get_student_by_code": lambda i: (("HS-MAIN",), {}),
    "StudentService.list_students": lambda i: ((), {}),
    "StudentService.list_active_non_archived_students": lambda i: ((), {}),
    "StudentService.search_students": lambda i: (("Parent Main",), {}),
    "StudentService.search_students_page": lambda i: (
        (), {"enrollment_status": "enrolled", "assessment_status": "has_assessment"}
    ),
    "StudentService.get_student_with_relations": lambda i: ((i.student,), {}),
    "ParentService.get_parents_for_student": lambda i: ((i.student,), {}),
    "StudentSummaryService.get_summary": lambda i: ((i.student,), {}),
    "AssessmentService.get_assessment": lambda i: ((i.assessment,), {}),
    "AssessmentService.get_assessments_for_student": lambda i: ((i.student,), {}),
    "AssessmentService.get_latest_assessment": lambda i: ((i.student,), {}),
    "AssessmentService.get_all_assessments_with_student": lambda i: ((), {}),
    "AssessmentService.get_assessments_for_student_with_student": lambda i: ((i.student,), {}),
    "StudentNoteService.get_notes_for_student": lambda i: ((i.student,), {}),
    "StudentNoteService.get_note_by_id": lambda i: ((i.note,), {}),
    "TimelineService.get_student_timeline": lambda i: ((i.student,), {}),
    "StudentDashboardService.get_stats": lambda i: ((), {}),
    "StudentDashboardService.get_recent_activities": lambda i: ((), {}),
    "StudentDashboardService.get_students_requiring_attention": lambda i: ((), {}),
    "StudentDashboardService.get_upcoming_events": lambda i: ((), {}),
    "StudentDashboardService.get_quick_insights": lambda i: ((), {}),
    "StudentDashboardService.get_today_summary": lambda i: ((), {}),
    "StudentFilterService.filter_students": lambda i: (
        (StudentFilter(status="ACTIVE", assessment_status="has_assessment", age_min=5),), {}
    ),
    "StudentAnalyticsService.get_dashboard_analytics": lambda i: ((), {}),
    "StudentAnalyticsService.get_recent_students": lambda i: ((), {}),
    "StudentDocumentService.get_documents_for_student": lambda i: ((i.student,), {}),
    "StudentOverviewService.list_rows": lambda i: (
        (), {"year": i.lesson_day.year, "month": i.lesson_day.month, "as_of_date": TODAY}
    ),
    "ClassService.get_class": lambda i: ((i.class_,), {}),
    "ClassService.get_class_with_details": lambda i: ((i.class_,), {}),
    "ClassService.get_archived_class_with_details": lambda i: ((i.archived_class,), {}),
    "ClassService.get_historical_enrolled_students": lambda i: ((i.archived_class,), {}),
    "ClassService.get_enrolled_students": lambda i: ((i.class_,), {}),
    "ClassService.get_assigned_teachers": lambda i: ((i.class_,), {}),
    "ClassService.list_classes": lambda i: ((), {"include_archived": True}),
    "ClassService.list_archived_classes": lambda i: ((), {}),
    "ClassService.get_active_class_overview": lambda i: ((), {}),
    "ClassService.search_classes": lambda i: (("Python",), {}),
    "ClassService.list_active_teachers": lambda i: ((), {}),
    "ClassService.list_active_students": lambda i: ((), {}),
    "ClassService.get_active_enrollment": lambda i: ((i.class_, i.student), {}),
    "ClassService.get_student_enrollments": lambda i: ((i.student,), {}),
    "ClassService.get_latest_restorable_enrollment": lambda i: ((i.class_, i.withdrawn), {}),
    "ClassService.find_legacy_enrollment_duplicates": lambda i: ((i.class_,), {}),
    "ClassService.preview_enrollment_pricing": lambda i: (
        (i.class_,), {"discount_amount": Decimal("50000")}
    ),
    "ClassService.preview_archive_class": lambda i: ((i.class_,), {}),
    "ClassTimelineService.get_class_timeline": lambda i: ((i.class_,), {}),
    "ClassTimelineService.get_timelines_for_classes": lambda i: (
        ([i.class_, i.target_class, MISSING_ID],), {"limit": 5}
    ),
    "EnrollmentService.get_student_history": lambda i: ((i.student,), {}),
    "EnrollmentService.preview_enrollment_pricing": lambda i: (
        (i.target_class,), {"enrolled_from_session": 2}
    ),
    "EnrollmentService.get_active_students": lambda i: ((i.class_,), {}),
    "EnrollmentService.get_latest_restorable": lambda i: ((i.withdrawn, i.class_), {}),
    "EnrollmentService.list_freezes": lambda i: ((i.enrollment,), {}),
    "EnrollmentTransferService.preview": lambda i: ((i.enrollment, i.target_class), {}),
    "SessionService.get_session": lambda i: ((i.session,), {}),
    "SessionService.get_sessions_for_class": lambda i: ((i.class_,), {}),
    "SessionService.get_sessions_for_classes": lambda i: (
        ([i.class_, i.target_class, MISSING_ID],), {}
    ),
    "SessionNoteService.get_note": lambda i: ((i.session,), {}),
    "SessionNoteService.get_notes_for_sessions": lambda i: (([i.session, MISSING_ID],), {}),
    "StudentHighlightService.get_highlights_for_session": lambda i: ((i.session,), {}),
    "StudentHighlightService.get_highlights_for_sessions": lambda i: (
        ([i.session, MISSING_ID],), {}
    ),
    "StudentHighlightService.get_highlights_for_student": lambda i: ((i.student,), {}),
    "AttendanceService.get_roster_for_session": lambda i: ((i.session,), {}),
    "AttendanceService.can_edit_session_attendance": lambda i: ((i.session,), {}),
    "AttendanceService.get_attendance_for_session": lambda i: ((i.session,), {}),
    "AttendanceService.get_attendance_for_student": lambda i: ((i.student,), {}),
    "AttendanceService.get_summary_for_session": lambda i: ((i.session,), {}),
    "AttendanceService.get_session_attendance_overview": lambda i: ((i.session,), {}),
    "AttendanceService.get_attendance_rate_for_student": lambda i: ((i.student,), {}),
    "MonthlyAttendanceExceptionService.list_rows": lambda i: (
        (),
        {"year": i.lesson_day.year, "month": i.lesson_day.month, "include_all": True},
    ),
    "OutstandingService.get_student_summary": lambda i: ((i.student,), {}),
    "IncomeService.list_incomes": lambda i: ((), {"student_id": i.student}),
    "FinancePeriodService.get_active_period": lambda i: ((), {}),
    "TuitionAdjustmentService.preview": lambda i: (
        (i.enrollment,), {"origin_income_id": i.income}
    ),
    "HomeDashboardService.get_workspace_summaries": lambda i: ((), {}),
    **staff_cases.PARITY_CASES,
}


def _seed(factory, existing_permissions: bool = False) -> SimpleNamespace:
    """One student with every relation, each Enrollment status, and bulk rows."""
    ids = SimpleNamespace()
    # Previous month, so the lessons are past and share one reporting month.
    lesson_day = (TODAY.replace(day=1) - timedelta(days=1)).replace(day=10)
    ids.lesson_day = lesson_day
    with factory.begin() as db:
        permissions = {
            capability.value: Permission(
                name=capability.value, description=capability.value, category="test"
            )
            for capability in Capability
        }
        if existing_permissions:
            permissions = {row.name: row for row in db.query(Permission)}
        views = {
            capability: permissions[capability.value]
            for capability in [*EXPECTED_CAPABILITY, Capability.CLASS_DELETE]
        }
        db.add_all(permissions.values())
        password_hash = hash_password(PASSWORD)

        def add_user(username: str, granted: list[Permission]) -> None:
            role = Role(name=username, display_name=username)
            role.permissions.extend(granted)
            db.add(role)
            db.flush()
            db.add(User(
                username=username, password_hash=password_hash, full_name=username,
                role_id=role.id, is_active=True, force_password_change=False,
                login_attempts=0,
            ))

        add_user("all_reads", list(permissions.values()))
        add_user("no_reads", [])
        for capability, permission in views.items():
            add_user(f"only_{capability.name.lower()}", [permission])
            add_user(
                f"without_{capability.name.lower()}",
                [item for item in permissions.values() if item is not permission],
            )
        add_user("only_archive_preview", [
            permissions[item.value]
            for item in EXPECTED_SEVERAL["ClassService.preview_archive_class"]
        ])

        teacher = Teacher(teacher_code="TCH001", full_name="Teacher Main", status="ACTIVE")
        class_ = Class(
            name="CLS001", course="Python", capacity=20, status="ACTIVE",
            course_fee=1_000_000, planned_sessions=10, sessions_per_week=2,
            duration_months=2, start_date=lesson_day,
        )
        target = Class(
            name="CLS002", course="Scratch", capacity=20, status="ACTIVE",
            course_fee=800_000, planned_sessions=8, sessions_per_week=1,
            duration_months=2, start_date=lesson_day,
        )
        archived = Class(
            name="CLS003", course="Robotics", status="ACTIVE", course_fee=500_000,
            planned_sessions=5, deleted_at=datetime(2026, 1, 2, 3, 4, 5),
        )
        birthday = TODAY + timedelta(days=3)
        main = Student(
            student_code="HS-MAIN", full_name="Student Main", status="ACTIVE",
            current_level="L1",
            date_of_birth=date(TODAY.year - 12, birthday.month, min(birthday.day, 28)),
        )
        withdrawn = Student(student_code="HS-WD", full_name="Student Withdrawn", status="ACTIVE")
        completed = Student(student_code="HS-DONE", full_name="Student Completed", status="ARCHIVED")
        rejoined = Student(student_code="HS-DUP", full_name="Student Rejoined", status="ACTIVE")
        bulk = [
            Student(student_code=f"HS-BULK-{n:02d}", full_name=f"Bulk {n:02d}", status="ACTIVE")
            for n in range(BULK_STUDENTS)
        ]
        db.add_all([teacher, class_, target, archived, main, withdrawn, completed, rejoined, *bulk])
        db.flush()
        db.add(TeacherAssignment(teacher_id=teacher.id, class_id=class_.id))

        def enroll(student, enrolled_class, status, start=1, end=None, **extra):
            end = end or enrolled_class.planned_sessions
            unit_fee = Decimal(enrolled_class.course_fee) / enrolled_class.planned_sessions
            item = Enrollment(
                student_id=student.id, class_id=enrolled_class.id,
                class_name=enrolled_class.name, course_name=enrolled_class.course,
                status=status, start_date=lesson_day - timedelta(days=30),
                agreed_course_fee=unit_fee * (end - start + 1), unit_fee=unit_fee,
                planned_sessions=enrolled_class.planned_sessions,
                enrolled_from_session=start, enrolled_until_session=end, **extra,
            )
            db.add(item)
            db.flush()
            return item

        active = enroll(main, class_, "ACTIVE")
        enroll(main, archived, "WITHDRAWN", withdrawn_from_session=3)
        enroll(withdrawn, class_, "WITHDRAWN", withdrawn_from_session=3)
        enroll(completed, class_, "COMPLETED", end=2)
        # A legacy remove/add duplicate: withdrawn contract inside the active one.
        enroll(rejoined, class_, "WITHDRAWN", withdrawn_from_session=3)
        enroll(rejoined, class_, "ACTIVE")
        db.add(EnrollmentFreeze(
            enrollment_id=active.id, start_session=6, end_session=7, reason="Travel"
        ))

        lessons = [
            Session(
                class_id=class_.id, session_number=number, title=f"Lesson {number}",
                scheduled_date=lesson_day + timedelta(days=number),
                actual_date=lesson_day + timedelta(days=number),
                start_time=time(18, 0), end_time=time(19, 30), status="Completed",
            )
            for number in (1, 2, 3)
        ]
        upcoming = Session(
            class_id=class_.id, session_number=4, title="Upcoming lesson",
            scheduled_date=TODAY + timedelta(days=1), status="Scheduled",
        )
        db.add_all([*lessons, upcoming])
        db.flush()
        db.add_all([
            Attendance(session_id=lessons[0].id, student_id=main.id, status="Present",
                       arrival_time=time(18, 5), teacher_note="On time"),
            Attendance(session_id=lessons[1].id, student_id=main.id, status="Absent"),
            Attendance(session_id=lessons[0].id, student_id=rejoined.id, status="Late"),
            SessionNote(session_id=lessons[0].id, teaching_progress="COMPLETED",
                        class_atmosphere="GOOD", homework="Exercise 1"),
            StudentHighlight(session_id=lessons[0].id, student_id=main.id,
                             type="POSITIVE", title="Great question"),
        ])
        assessment = Assessment(
            student_id=main.id, assessment_date=lesson_day, assessment_type="Monthly",
            overall_score=4, strengths="Logic", improvements="Typing", next_goal="Loops",
        )
        note = Note(student_id=main.id, note_type="General", content="Needs a front seat")
        income = Income(
            student_id=main.id, class_id=class_.id, enrollment_id=active.id,
            amount=Decimal("123456.7800"), income_type="Tuition", payment_method="CASH",
            payment_date=lesson_day, received_by="Cashier", status="ACTIVE",
        )
        db.add_all([
            assessment, note, income,
            Assessment(student_id=main.id, assessment_date=lesson_day - timedelta(days=60),
                       assessment_type="Final", overall_score=3),
            Parent(student_id=main.id, name="Parent Main", relation_type="Mother",
                   phone="0900000000", is_primary_contact=True),
            Parent(student_id=main.id, name="Parent Second", relation_type="Father"),
            Document(student_id=main.id, file_name="form.pdf", file_path="documents/form.pdf"),
            FinancePeriod(duration_months=1, status="ACTIVE", effective_from=date(2020, 1, 1)),
        ])
        # Distinct timestamps: ties would make both sides' order arbitrary.
        base = datetime(2026, 1, 1, 8, 0, 0)
        for number in range(BULK_STUDENTS):
            created_at = base + timedelta(minutes=number)
            db.add_all([
                TimelineEvent(student_id=main.id, event_type="System",
                              title=f"Student event {number}", created_at=created_at),
                ClassTimelineEvent(class_id=class_.id, event_type="ClassUpdated",
                                   title=f"Class event {number}", created_at=created_at),
                Income(student_id=bulk[0].id, amount=Decimal("1000"), income_type="Other",
                       payment_method="CASH", payment_date=lesson_day, status="ACTIVE",
                       created_at=created_at),
            ])
        db.flush()
        ids.student, ids.withdrawn, ids.bulk_payer = main.id, withdrawn.id, bulk[0].id
        ids.class_, ids.target_class, ids.archived_class = class_.id, target.id, archived.id
        ids.session, ids.enrollment, ids.income = lessons[0].id, active.id, income.id
        ids.assessment, ids.note = assessment.id, note.id
        staff_cases.seed_staff(db, ids, add_user, permissions, TODAY, BULK_STUDENTS)
    return ids


def _desktop_services(factory) -> dict[str, object]:
    """The services as app.py composes them, independent of the server composition."""
    bus = EventDispatcher()
    timeline = TimelineService(factory)
    students = StudentService(factory, timeline, event_bus=bus)
    parents = ParentService(factory, timeline, bus)
    assessments = AssessmentService(factory, timeline, event_bus=bus)
    sessions = SessionService(factory, event_bus=bus)
    class_timeline = ClassTimelineService(factory)
    classes = ClassService(factory, timeline_service=class_timeline, event_bus=bus)
    permissions = PermissionService(factory)
    outstanding = OutstandingService(factory)
    return {
        "TimelineService": timeline,
        "StudentService": students,
        "ParentService": parents,
        "AssessmentService": assessments,
        "SessionService": sessions,
        "SessionNoteService": SessionNoteService(factory, sessions),
        "StudentNoteService": StudentNoteService(factory, timeline),
        "StudentDocumentService": StudentDocumentService(factory, timeline),
        "StudentSummaryService": StudentSummaryService(
            students, parents, assessments, timeline, factory
        ),
        "StudentHighlightService": StudentHighlightService(factory, sessions, bus),
        "StudentDashboardService": StudentDashboardService(factory),
        "StudentFilterService": StudentFilterService(factory),
        "StudentAnalyticsService": StudentAnalyticsService(factory),
        "StudentOverviewService": StudentOverviewService(factory, outstanding),
        "ClassTimelineService": class_timeline,
        "ClassService": classes,
        "EnrollmentService": EnrollmentService(factory, event_bus=bus),
        "EnrollmentTransferService": EnrollmentTransferService.from_class_service(classes),
        "AttendanceService": AttendanceService(factory, timeline, permissions, event_bus=bus),
        "MonthlyAttendanceExceptionService": MonthlyAttendanceExceptionService(factory),
        "OutstandingService": outstanding,
        "IncomeService": IncomeService(
            factory, students, classes, timeline, permissions, event_bus=bus
        ),
        "FinancePeriodService": FinancePeriodService(factory),
        "TuitionAdjustmentService": TuitionAdjustmentService(factory, event_bus=bus),
        "HomeDashboardService": HomeDashboardService(factory, event_bus=bus),
        **staff_cases.desktop_staff_services(factory, bus),
    }


class _Env:
    def __init__(self, client: TestClient, factory, ids: SimpleNamespace) -> None:
        self.client = client
        self.factory = factory
        self.ids = ids
        self.desktop = _desktop_services(factory)
        self._tokens: dict[str, str] = {}

    def token(self, username: str) -> str:
        if username not in self._tokens:
            # The per-IP login limit is not under test here.
            self.client.app.state.login_rate_limiter._by_ip.clear()
            response = self.client.post("/api/v1/auth/login", json={
                "username": username, "password": PASSWORD, "client_version": "1.2.0",
            })
            assert response.status_code == 200, response.text
            self._tokens[username] = response.json()["access_token"]
        return self._tokens[username]

    def rpc(self, username: str, name: str, *args, **kwargs):
        service, method = name.split(".")
        return self.client.post(
            "/api/v1/rpc",
            headers={"Authorization": f"Bearer {self.token(username)}"},
            json={"service": service, "method": method,
                  "args": encode(args), "kwargs": encode(kwargs)},
        )

    def result(self, username: str, name: str, *args, **kwargs):
        response = self.rpc(username, name, *args, **kwargs)
        assert response.status_code == 200, response.text
        return decode(response.json()["result"])

    def direct(self, username: str, name: str, *args, **kwargs):
        service, method = name.split(".")
        permissions = PermissionService(self.factory)
        user = permissions.get_user(permissions.get_user_by_username(username).id)
        with CurrentUserContext(user):
            return getattr(self.desktop[service], method)(*args, **kwargs)


@pytest.fixture(scope="module")
def env():
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for RPC read tests.")
    schema = "cm_rpc_reads_" + uuid.uuid4().hex[:12]
    admin_engine = create_engine(configured_url)
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped_url = make_url(configured_url).update_query_dict(
        {"options": f"-csearch_path={schema}"}
    ).render_as_string(hide_password=False)
    engine = create_engine(scoped_url)
    try:
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        ids = _seed(factory)
        app = create_app(Settings(
            _env_file=None, database_url=scoped_url,
            jwt_secret="test-only-secret-with-at-least-32-characters",
            min_client_version="1.2.0",
        ))
        with TestClient(app) as client:
            yield _Env(client, factory, ids)
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


# --- Parity -----------------------------------------------------------------


def test_every_read_method_has_a_parity_case() -> None:
    assert set(PARITY_CASES) == READ_METHODS


@pytest.mark.parametrize("name", sorted(READ_METHODS))
def test_read_over_http_equals_direct_service_call(env, name: str) -> None:
    args, kwargs = PARITY_CASES[name](env.ids)
    expected = env.direct("all_reads", name, *args, **kwargs)
    assert expected not in (None, [], {}, ([], 0), 0), "fixture gives this method no data"

    response = env.rpc("all_reads", name, *args, **kwargs)

    assert response.status_code == 200, response.text
    payload = response.json()["result"]
    assert payload == encode(expected)
    # The client rebuilds the same value, with the same loaded relationships.
    decoded = decode(payload)
    # isinstance, because a relationship list is SQLAlchemy's list subclass.
    assert isinstance(expected, type(decoded))
    assert encode(decoded) == payload


# --- Policy -----------------------------------------------------------------


def test_allowlist_matches_the_approved_capability_table() -> None:
    declared = {
        f"{service}.{method}": policy
        for service, policies in RPC_METHODS.items()
        for method, policy in policies.items()
        if not policy.writes
    }
    expected = {
        name: Requires(capability)
        for capability, names in EXPECTED_CAPABILITY.items()
        for name in names
    } | {
        name: Requires(first, also=tuple(others))
        for name, (first, *others) in EXPECTED_SEVERAL.items()
    }
    enforced = {name for name, policy in declared.items() if isinstance(policy, ServiceEnforced)}
    assert enforced == SERVICE_ENFORCED
    assert {k: v for k, v in declared.items() if k not in enforced} == expected


@pytest.mark.parametrize(
    ("capability", "name"),
    sorted(
        ((capability, name) for capability, names in EXPECTED_CAPABILITY.items() for name in names),
        key=lambda item: item[1],
    ),
)
def test_read_needs_exactly_its_capability(env, capability: Capability, name: str) -> None:
    args, kwargs = PARITY_CASES[name](env.ids)
    # Holding every other capability is not enough.
    denied = env.rpc(f"without_{capability.name.lower()}", name, *args, **kwargs)
    assert denied.status_code == 403
    assert isinstance(decode_exception(denied.json()["error"]), PermissionDeniedError)
    # Holding only this one is.
    allowed = env.rpc(f"only_{capability.name.lower()}", name, *args, **kwargs)
    assert allowed.status_code == 200, allowed.text


def test_archive_preview_needs_both_of_its_capabilities(env) -> None:
    name = "ClassService.preview_archive_class"
    for username in ("without_class_delete", "without_finance_view", "only_class_view"):
        assert env.rpc(username, name, env.ids.class_).status_code == 403
        manifest = env.client.get(
            "/api/v1/rpc/manifest", headers={"Authorization": f"Bearer {env.token(username)}"}
        ).json()
        assert name not in manifest["methods"]
    assert env.rpc("only_archive_preview", name, env.ids.class_).status_code == 200


@pytest.mark.parametrize("name", [
    "FinancePeriodService.get_period_bounds",
    "MonthlyAttendanceExceptionService.to_csv",
    "StudentService.get_student_including_deleted",
    "StudentDocumentService.upload_document",
    "IncomeService.export_incomes_csv",
    "IncomeService.export_incomes_zip",
    "SessionService.delete_session",
    "StudentService.set_profile_image",
    "StudentDocumentService.delete_document",
    "IncomeService.create_income",
])
def test_local_export_file_and_unopened_write_methods_stay_outside_the_allowlist(env, name: str) -> None:
    response = env.rpc("all_reads", name)
    assert response.status_code == 403
    assert response.json()["error"] == {"type": "RPC_NOT_ALLOWED"}


# --- Financial figures by capability ------------------------------------------


def test_student_overview_withholds_debt_without_finance_view(env) -> None:
    args, kwargs = PARITY_CASES["StudentOverviewService.list_rows"](env.ids)
    full = env.result("all_reads", "StudentOverviewService.list_rows", *args, **kwargs)
    limited = env.result("without_finance_view", "StudentOverviewService.list_rows", *args, **kwargs)

    assert any(row["debt"] > 0 for row in full)
    assert limited == [{**row, "debt": None} for row in full]


def test_home_summaries_are_scoped_to_each_caller(env) -> None:
    name = "HomeDashboardService.get_workspace_summaries"

    def cards(username: str) -> dict[str, str]:
        return {card.workspace_id: card.summary_text for card in env.result(username, name)}

    # The most privileged user asks first, so a shared cache would leak below.
    everything = cards("all_reads")
    assert "Tuition paid" in everything["finance"]
    assert {"student", "teacher", "class", "finance", "employee", "admin"} == set(everything)
    assert set(cards("no_reads")) == {"student"}
    assert set(cards("only_class_view")) == {"student", "class"}
    assert cards("only_finance_view") == {
        key: everything[key] for key in ("student", "finance")
    }
    assert "finance" not in cards("without_finance_view")
    assert cards("all_reads") == everything


def test_home_summaries_are_recomputed_after_data_changes(env) -> None:
    name = "HomeDashboardService.get_workspace_summaries"
    before = env.result("only_class_view", name)[1].summary_text
    with env.factory.begin() as db:
        extra = Class(name="CLS-TEMP", status="ACTIVE")
        db.add(extra)
    try:
        after = env.result("only_class_view", name)[1].summary_text
    finally:
        with env.factory.begin() as db:
            db.delete(db.get(Class, extra.id))
    assert (before, after) == ("3 classes", "4 classes")


# --- No silent truncation -----------------------------------------------------


def _all_pages(env, name: str, per_page: int, **filters):
    rows, page = [], 1
    while True:
        items, total = env.result("all_reads", name, page=page, per_page=per_page, **filters)
        rows.extend(items)
        if not items or len(rows) >= total:
            return rows, total
        page += 1


def _check_student_page(env) -> None:
    name = "StudentService.search_students_page"
    items, total = env.result("all_reads", name, search_text="HS-BULK")
    assert (len(items), total) == (20, BULK_STUDENTS)
    rows, _ = _all_pages(env, name, 20, search_text="HS-BULK")
    assert len({row.id for row in rows}) == BULK_STUDENTS


def _check_incomes(env) -> None:
    name = "IncomeService.list_incomes"
    items, total = env.result("all_reads", name, student_id=env.ids.bulk_payer)
    assert (len(items), total) == (20, BULK_STUDENTS)
    rows, _ = _all_pages(env, name, 20, student_id=env.ids.bulk_payer)
    assert len({row.id for row in rows}) == BULK_STUDENTS


def _check_unlimited_timeline(name: str, owner: str):
    def check(env) -> None:
        owner_id = getattr(env.ids, owner)
        assert len(env.result("all_reads", name, owner_id)) == BULK_STUDENTS
        assert len(env.result("all_reads", name, owner_id, limit=7)) == 7
    return check


def _check_batch_timeline(env) -> None:
    name = "ClassTimelineService.get_timelines_for_classes"
    class_ids = [env.ids.class_, env.ids.target_class]
    everything = env.result("all_reads", name, class_ids)
    assert len(everything[env.ids.class_]) == BULK_STUDENTS
    limited = env.result("all_reads", name, class_ids, limit=7)
    assert len(limited[env.ids.class_]) == 7


def _check_top_n(name: str, default: int):
    """Dashboard widgets show a documented top N; a larger limit must be honoured."""
    def check(env) -> None:
        assert len(env.result("all_reads", name)) == default
        assert len(env.result("all_reads", name, limit=500)) >= BULK_STUDENTS
    return check


LIMIT_CHECKS = {
    "StudentService.search_students_page": _check_student_page,
    "IncomeService.list_incomes": _check_incomes,
    "TimelineService.get_student_timeline": _check_unlimited_timeline(
        "TimelineService.get_student_timeline", "student"
    ),
    "ClassTimelineService.get_class_timeline": _check_unlimited_timeline(
        "ClassTimelineService.get_class_timeline", "class_"
    ),
    "ClassTimelineService.get_timelines_for_classes": _check_batch_timeline,
    "StudentDashboardService.get_recent_activities": _check_top_n(
        "StudentDashboardService.get_recent_activities", 10
    ),
    "StudentDashboardService.get_students_requiring_attention": _check_top_n(
        "StudentDashboardService.get_students_requiring_attention", 10
    ),
    "StudentAnalyticsService.get_recent_students": _check_top_n(
        "StudentAnalyticsService.get_recent_students", 5
    ),
    "TeacherTimelineService.get_teacher_timeline": _check_unlimited_timeline(
        "TeacherTimelineService.get_teacher_timeline", "teacher"
    ),
    "TeacherTimelineService.get_recent_events": _check_top_n(
        "TeacherTimelineService.get_recent_events", 10
    ),
}


def test_every_limited_method_has_an_over_threshold_check(env) -> None:
    limited = set()
    for name in READ_METHODS:
        service, method = name.split(".")
        parameters = inspect.signature(getattr(env.desktop[service], method)).parameters
        if {"limit", "per_page"} & set(parameters):
            limited.add(name)
    assert limited == set(LIMIT_CHECKS)


@pytest.mark.parametrize("name", sorted(LIMIT_CHECKS))
def test_limited_list_is_not_silently_truncated(env, name: str) -> None:
    LIMIT_CHECKS[name](env)


def test_unpaged_student_lists_return_every_row(env) -> None:
    for name in ("StudentService.list_students", "ClassService.list_active_students"):
        rows = env.result("all_reads", name)
        assert len([row for row in rows if row.student_code.startswith("HS-BULK")]) == BULK_STUDENTS


# --- Domain errors --------------------------------------------------------------


@pytest.mark.parametrize(("name", "status", "error"), [
    ("ClassService.get_class", 404, ClassNotFoundError),
    ("SessionService.get_session", 404, SessionNotFoundError),
    ("EnrollmentService.list_freezes", 404, EnrollmentNotFoundError),
    ("TuitionAdjustmentService.preview", 422, TuitionAdjustmentValidationError),
])
def test_missing_record_keeps_its_exception_class(env, name, status, error) -> None:
    response = env.rpc("all_reads", name, MISSING_ID)
    assert response.status_code == status
    assert type(decode_exception(response.json()["error"])) is error


def test_transfer_preview_error_keeps_its_exception_class(env) -> None:
    response = env.rpc("all_reads", "EnrollmentTransferService.preview", MISSING_ID, MISSING_ID)
    assert response.status_code == 422
    assert type(decode_exception(response.json()["error"])) is EnrollmentTransferValidationError
