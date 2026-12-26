"""TECH-107a: seeded rows and one valid call per teacher and employee method.

test_rpc_reads.py and test_rpc_writes.py merge these tables into their own.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from centermanager.core.capabilities import Capability
from centermanager.models.employee import Employee
from centermanager.models.employee_document import EmployeeDocument
from centermanager.models.employee_schedule import (
    EmployeeScheduleAssignment,
    EmployeeScheduleException,
    EmployeeScheduleRule,
    EmployeeScheduleWeek,
)
from centermanager.models.employee_work_registration import (
    EmployeeWorkRegistration,
    EmployeeWorkRegistrationBlock,
)
from centermanager.models.employee_work_registration_period import EmployeeWorkRegistrationPeriod
from centermanager.models.employee_working_time import EmployeeWorkingTimeEntry
from centermanager.models.teacher import Teacher
from centermanager.models.teacher_document import TeacherDocument
from centermanager.models.teacher_timeline_event import TeacherTimelineEvent
from centermanager.models.user import User
from centermanager.services.employee_admin_management_service import EmployeeAdminManagementService
from centermanager.services.employee_document_service import EmployeeDocumentService
from centermanager.services.employee_schedule_service import EmployeeScheduleService
from centermanager.services.employee_service import EmployeeService
from centermanager.services.employee_work_registration_service import (
    EmployeeWorkRegistrationService,
)
from centermanager.services.employee_working_time_service import EmployeeWorkingTimeService
from centermanager.services.permission_service import PermissionService
from centermanager.services.teacher_assignment_service import TeacherAssignmentService
from centermanager.services.teacher_document_service import TeacherDocumentService
from centermanager.services.teacher_service import TeacherService
from centermanager.services.teacher_timeline_service import TeacherTimelineService

# What an ordinary employee may do with the own rows, and nothing else.
SELF_CAPABILITIES = (
    Capability.EMPLOYEE_VIEW_SELF,
    Capability.EMPLOYEE_UPDATE_SELF,
    Capability.SCHEDULE_VIEW_SELF,
    Capability.WORKING_TIME_VIEW_SELF,
    Capability.WORKING_TIME_CREATE_SELF,
    Capability.WORK_REGISTRATION_SELF,
)

EXPECTED_CAPABILITY = {
    Capability.TEACHER_VIEW: {
        "TeacherService.get_teacher",
        "TeacherService.get_teacher_with_details",
        "TeacherService.get_archived_teacher",
        "TeacherService.list_teachers",
        "TeacherService.list_archived_teachers",
        "TeacherTimelineService.get_teacher_timeline",
        "TeacherTimelineService.get_recent_events",
        "TeacherDocumentService.get_documents_for_teacher",
    },
    Capability.CLASS_TEACHER_ASSIGNMENT_MANAGE: {
        "TeacherAssignmentService.list_available_classes",
        "TeacherAssignmentService.get_assigned_classes",
    },
    Capability.SCHEDULE_MANAGE: {
        "EmployeeScheduleService.list_employee_week",
        "EmployeeScheduleService.registered_vs_scheduled",
    },
}

SERVICE_ENFORCED_READS = {
    "EmployeeService.list_visible_employees",
    "EmployeeService.get_employee",
    "EmployeeDocumentService.list_documents",
    "EmployeeWorkingTimeService.list_entries",
    "EmployeeWorkingTimeService.monthly_summary",
    "EmployeeScheduleService.list_rules",
    "EmployeeScheduleService.list_exceptions",
    "EmployeeScheduleService.list_official_employee_week",
    "EmployeeScheduleService.employee_week_state",
    "EmployeeWorkRegistrationService.get_period",
    "EmployeeWorkRegistrationService.list_for_employee",
    "EmployeeWorkRegistrationService.list_all",
}

PARITY_CASES = {
    "TeacherService.get_teacher": lambda i: ((i.teacher,), {}),
    "TeacherService.get_teacher_with_details": lambda i: ((i.teacher,), {}),
    "TeacherService.get_archived_teacher": lambda i: ((i.archived_teacher,), {}),
    "TeacherService.list_teachers": lambda i: ((), {}),
    "TeacherService.list_archived_teachers": lambda i: ((), {}),
    "TeacherTimelineService.get_teacher_timeline": lambda i: ((i.teacher,), {}),
    "TeacherTimelineService.get_recent_events": lambda i: ((), {}),
    "TeacherDocumentService.get_documents_for_teacher": lambda i: ((i.teacher,), {}),
    "TeacherAssignmentService.list_available_classes": lambda i: ((), {}),
    "TeacherAssignmentService.get_assigned_classes": lambda i: ((i.teacher,), {}),
    "EmployeeService.list_visible_employees": lambda i: ((), {}),
    "EmployeeService.get_employee": lambda i: ((i.employee,), {}),
    "EmployeeDocumentService.list_documents": lambda i: ((i.employee,), {}),
    "EmployeeWorkingTimeService.list_entries": lambda i: ((i.employee,), {}),
    "EmployeeWorkingTimeService.monthly_summary": lambda i: (
        (i.employee, i.worked_day.year, i.worked_day.month), {}
    ),
    "EmployeeScheduleService.list_rules": lambda i: ((i.employee,), {}),
    "EmployeeScheduleService.list_exceptions": lambda i: ((i.employee,), {}),
    "EmployeeScheduleService.list_official_employee_week": lambda i: (
        (i.employee, i.past_week), {}
    ),
    "EmployeeScheduleService.employee_week_state": lambda i: ((i.employee, i.past_week), {}),
    "EmployeeScheduleService.list_employee_week": lambda i: ((i.employee, i.next_week), {}),
    "EmployeeScheduleService.registered_vs_scheduled": lambda i: ((i.employee, i.next_week), {}),
    "EmployeeWorkRegistrationService.get_period": lambda i: ((i.next_week,), {}),
    "EmployeeWorkRegistrationService.list_for_employee": lambda i: (
        (i.employee, i.next_week), {}
    ),
    "EmployeeWorkRegistrationService.list_all": lambda i: ((i.next_week,), {}),
}

_ALL_ROLES = {"admin", "manager", "teacher", "reception", "finance"}
_MANAGEMENT = {"admin", "manager"}

# Every case changes another person's rows, except get_current_employee.
ALLOWED_ROLES = {
    "TeacherService.create_teacher": _MANAGEMENT,
    "TeacherService.update_teacher": _MANAGEMENT,
    "TeacherService.delete_teacher": _MANAGEMENT,
    "TeacherService.restore_teacher": _MANAGEMENT,
    "TeacherDocumentService.delete_document": _MANAGEMENT,
    "TeacherAssignmentService.assign_teacher_to_class": _MANAGEMENT,
    "TeacherAssignmentService.unassign_teacher_from_class": _MANAGEMENT,
    "EmployeeService.get_current_employee": _ALL_ROLES - {"admin"},
    "EmployeeService.update_employee": _MANAGEMENT,
    "EmployeeWorkingTimeService.create_booking": _MANAGEMENT,
    "EmployeeWorkingTimeService.check_in": _MANAGEMENT,
    "EmployeeWorkingTimeService.check_out": _MANAGEMENT,
    "EmployeeWorkingTimeService.update_booking": _MANAGEMENT,
    "EmployeeWorkingTimeService.delete_entry": _MANAGEMENT,
    "EmployeeScheduleService.add_rule": _MANAGEMENT,
    "EmployeeScheduleService.update_rule": _MANAGEMENT,
    "EmployeeScheduleService.delete_rule": _MANAGEMENT,
    "EmployeeScheduleService.add_exception": _MANAGEMENT,
    "EmployeeScheduleService.delete_exception": _MANAGEMENT,
    "EmployeeScheduleService.add_week_assignment": _MANAGEMENT,
    "EmployeeScheduleService.delete_week_assignment": _MANAGEMENT,
    "EmployeeScheduleService.seed_week_from_registration": _MANAGEMENT,
    "EmployeeScheduleService.seed_week_from_template": _MANAGEMENT,
    "EmployeeScheduleService.publish_week": _MANAGEMENT,
    "EmployeeScheduleService.freeze_week": _MANAGEMENT,
    "EmployeeScheduleService.reopen_week_for_override": _MANAGEMENT,
    "EmployeeWorkRegistrationService.create": _MANAGEMENT,
    "EmployeeWorkRegistrationService.update": _MANAGEMENT,
    "EmployeeWorkRegistrationService.delete": _MANAGEMENT,
    "EmployeeWorkRegistrationService.submit_week": _MANAGEMENT,
    "EmployeeWorkRegistrationService.accept": _MANAGEMENT,
    "EmployeeWorkRegistrationService.reopen": _MANAGEMENT,
    "EmployeeWorkRegistrationService.close_week": _MANAGEMENT,
    "EmployeeAdminManagementService.reopen_period": {"admin"},
    "EmployeeAdminManagementService.delete_registration": {"admin"},
    "EmployeeAdminManagementService.delete_employee": {"admin"},
}


def _hours(start: int, end: int) -> dict:
    return {"start_time": time(start), "end_time": time(end)}


WRITE_CASES = {
    "TeacherService.create_teacher": lambda i: (
        ("Teacher New",), {"gender": None, "phone": "0933333333", "status": "ACTIVE"}
    ),
    "TeacherService.update_teacher": lambda i: ((i.teacher,), {"phone": "0944444444"}),
    "TeacherService.delete_teacher": lambda i: ((i.teacher,), {}),
    "TeacherService.restore_teacher": lambda i: ((i.archived_teacher,), {}),
    "TeacherDocumentService.delete_document": lambda i: ((i.teacher_document,), {}),
    "TeacherAssignmentService.assign_teacher_to_class": lambda i: (
        (i.teacher, i.target_class), {}
    ),
    "TeacherAssignmentService.unassign_teacher_from_class": lambda i: (
        (i.teacher, i.class_), {}
    ),
    "EmployeeService.get_current_employee": lambda i: ((), {}),
    "EmployeeService.update_employee": lambda i: (
        (i.employee,), {"phone": "0955555555", "employment_status": "TERMINATED"}
    ),
    "EmployeeWorkingTimeService.create_booking": lambda i: (
        (i.employee, i.worked_day, time(13), time(17), "WORK", None), {}
    ),
    "EmployeeWorkingTimeService.check_in": lambda i: ((i.employee,), {}),
    "EmployeeWorkingTimeService.check_out": lambda i: ((i.open_entry,), {}),
    "EmployeeWorkingTimeService.update_booking": lambda i: (
        (i.entry,), {"work_date": i.worked_day, **_hours(9, 12), "work_type": "WORK"}
    ),
    "EmployeeWorkingTimeService.delete_entry": lambda i: ((i.entry,), {}),
    "EmployeeScheduleService.add_rule": lambda i: (
        (i.employee, 4, time(8), time(12), i.past_week), {}
    ),
    "EmployeeScheduleService.update_rule": lambda i: (
        (i.rule,), {"day_of_week": 1, **_hours(9, 12), "effective_from": i.past_week}
    ),
    "EmployeeScheduleService.delete_rule": lambda i: ((i.rule,), {}),
    "EmployeeScheduleService.add_exception": lambda i: (
        (i.employee, i.next_week + timedelta(days=3), "OFF"), {}
    ),
    "EmployeeScheduleService.delete_exception": lambda i: ((i.exception,), {}),
    "EmployeeScheduleService.add_week_assignment": lambda i: (
        (i.employee, i.next_week, time(13), time(15)), {"week_start": i.next_week}
    ),
    "EmployeeScheduleService.delete_week_assignment": lambda i: ((i.assignment,), {}),
    "EmployeeScheduleService.seed_week_from_registration": lambda i: (
        (i.employee, i.next_week), {}
    ),
    "EmployeeScheduleService.seed_week_from_template": lambda i: ((i.employee, i.next_week), {}),
    "EmployeeScheduleService.publish_week": lambda i: ((i.next_week,), {}),
    "EmployeeScheduleService.freeze_week": lambda i: ((i.past_week,), {}),
    "EmployeeScheduleService.reopen_week_for_override": lambda i: ((i.past_week, "Sick"), {}),
    "EmployeeWorkRegistrationService.create": lambda i: (
        (i.free_employee, i.next_week, time(8), time(12), "WORK", None), {}
    ),
    "EmployeeWorkRegistrationService.update": lambda i: (
        (i.draft_block,), {"work_date": i.next_week, **_hours(9, 11), "work_type": "WORK"}
    ),
    "EmployeeWorkRegistrationService.delete": lambda i: ((i.draft_block,), {}),
    "EmployeeWorkRegistrationService.submit_week": lambda i: (
        (i.draft_employee, i.next_week), {}
    ),
    "EmployeeWorkRegistrationService.accept": lambda i: (
        (i.submitted_employee, i.next_week), {}
    ),
    "EmployeeWorkRegistrationService.reopen": lambda i: ((i.employee, i.next_week), {}),
    "EmployeeWorkRegistrationService.close_week": lambda i: ((i.past_week,), {}),
    "EmployeeAdminManagementService.reopen_period": lambda i: (
        (i.closed_week,), {"reason": "Late change"}
    ),
    "EmployeeAdminManagementService.delete_registration": lambda i: (
        (i.closed_registration,), {"reason": "Wrong person"}
    ),
    "EmployeeAdminManagementService.delete_employee": lambda i: (
        (i.free_employee,), {"reason": "Added twice"}
    ),
}

# "Own" or "everyone's" depends on the row, so these services decide themselves.
SERVICE_ENFORCED_WRITES = {name for name in WRITE_CASES if name.startswith("Employee")}
# The employee services publish no events; the desktop app behaves the same.
SILENT_WRITES = SERVICE_ENFORCED_WRITES


def seed_staff(db, ids, add_user, permissions, today: date, bulk: int) -> None:
    """A teacher with history, and employees in every state the write cases need.

    ``staff_a`` and ``staff_b`` are ordinary employees with rows of their own;
    ``ids.employee`` is the profile of ``staff_b``.
    """
    for username in ("staff_a", "staff_b"):
        add_user(username, [permissions[item.value] for item in SELF_CAPABILITIES])
    db.flush()
    users = {row.username: row.id for row in db.query(User)}
    monday = today - timedelta(days=today.weekday())
    ids.next_week, ids.past_week = monday + timedelta(days=7), monday - timedelta(days=7)
    ids.closed_week = monday - timedelta(days=14)
    ids.worked_day = today - timedelta(days=1)

    ids.teacher = db.query(Teacher.id).filter(Teacher.teacher_code == "TCH001").scalar()
    archived = Teacher(
        teacher_code="TCH002", full_name="Teacher Archived", status="ACTIVE",
        deleted_at=datetime(2026, 1, 2),
    )
    degree = TeacherDocument(
        teacher_id=ids.teacher, file_name="degree.pdf", file_path="teachers/TCH001/degree.pdf"
    )
    db.add_all([archived, degree])
    db.add_all([
        TeacherTimelineEvent(
            teacher_id=ids.teacher, event_type="TeacherUpdated", title=f"Teacher event {number}",
            created_at=datetime(2026, 1, 1, 8) + timedelta(minutes=number),
        )
        for number in range(bulk)
    ])

    def employee(number: int, name: str, username: str | None = None) -> int:
        row = Employee(
            employee_code=f"EMP-{number:05d}", full_name=name, phone=f"09000000{number:02d}",
            employment_status="ACTIVE", user_id=users[username] if username else None,
        )
        db.add(row)
        db.flush()
        return row.id

    ids.employee = employee(1, "Employee B", "staff_b")
    ids.own_employee = employee(2, "Employee A", "staff_a")
    ids.submitted_employee = employee(3, "Employee Submitted")
    ids.draft_employee = employee(4, "Employee Draft")
    ids.free_employee = employee(5, "Employee Free")

    periods = {}
    for week, status in (
        (ids.next_week, "OPEN"), (ids.past_week, "OPEN"), (ids.closed_week, "CLOSED"),
    ):
        periods[week] = EmployeeWorkRegistrationPeriod(week_start=week, status=status)
    weeks = {
        ids.next_week: EmployeeScheduleWeek(week_start=ids.next_week, status="DRAFT"),
        ids.past_week: EmployeeScheduleWeek(
            week_start=ids.past_week, status="PUBLISHED", published_at=datetime(2026, 1, 1)
        ),
    }
    db.add_all([*periods.values(), *weeks.values()])
    db.flush()

    def register(employee_id: int, week: date, status: str, *days: int):
        row = EmployeeWorkRegistration(
            employee_id=employee_id, period_id=periods[week].id, status=status,
            accepted_by_user_id=users["all_reads"] if status == "ACCEPTED" else None,
        )
        db.add(row)
        db.flush()
        blocks = [
            EmployeeWorkRegistrationBlock(
                registration_id=row.id, work_date=week + timedelta(days=day), **_hours(8, 17)
            )
            for day in days
        ]
        db.add_all(blocks)
        db.flush()
        return row.id, blocks[0].id

    register(ids.employee, ids.next_week, "ACCEPTED", 0, 1)
    register(ids.submitted_employee, ids.next_week, "SUBMITTED", 0)
    _, ids.draft_block = register(ids.draft_employee, ids.next_week, "DRAFT", 0)
    _, ids.own_block = register(ids.own_employee, ids.next_week, "DRAFT", 0)
    register(ids.employee, ids.past_week, "ACCEPTED", 0)
    ids.closed_registration, _ = register(ids.employee, ids.closed_week, "ACCEPTED", 0)

    def add(row) -> int:
        db.add(row)
        db.flush()
        return row.id

    for employee_id in (ids.employee, ids.own_employee):
        own = employee_id == ids.own_employee
        rule = add(EmployeeScheduleRule(
            employee_id=employee_id, day_of_week=1, effective_from=ids.closed_week, **_hours(9, 11)
        ))
        exception = add(EmployeeScheduleException(
            employee_id=employee_id, schedule_date=ids.next_week + timedelta(days=2),
            exception_type="OFF",
        ))
        assignment = add(EmployeeScheduleAssignment(
            schedule_week_id=weeks[ids.past_week].id, employee_id=employee_id,
            work_date=ids.past_week, **_hours(8, 12),
        ))
        entry = add(EmployeeWorkingTimeEntry(
            employee_id=employee_id, work_date=ids.worked_day, status="BOOKED", **_hours(8, 12)
        ))
        add(EmployeeDocument(
            employee_id=employee_id, original_filename="id-card.pdf",
            relative_path=f"Employees/{employee_id}/id-card.pdf",
            uploaded_at=datetime(2026, 1, 1),
        ))
        if own:
            ids.own_entry = entry
        else:
            ids.rule, ids.exception, ids.entry = rule, exception, entry
    ids.assignment = add(EmployeeScheduleAssignment(
        schedule_week_id=weeks[ids.next_week].id, employee_id=ids.employee,
        work_date=ids.next_week, **_hours(8, 12),
    ))
    ids.open_entry = add(EmployeeWorkingTimeEntry(
        employee_id=ids.submitted_employee, work_date=today, start_time=time(0),
        source="CHECK_IN", status="OPEN",
    ))
    ids.archived_teacher, ids.teacher_document = archived.id, degree.id


def desktop_staff_services(factory, bus, attachments_root) -> dict[str, object]:
    """The services as app.py composes them, independent of the server composition."""
    timeline = TeacherTimelineService(factory)
    schedules = EmployeeScheduleService(factory)
    return {
        "TeacherTimelineService": timeline,
        "TeacherService": TeacherService(factory, timeline_service=timeline, event_bus=bus),
        "TeacherAssignmentService": TeacherAssignmentService(factory, timeline, bus),
        "TeacherDocumentService": TeacherDocumentService(
            factory, timeline, bus, attachments_root=attachments_root
        ),
        "EmployeeService": EmployeeService(
            factory, permission_service=PermissionService(factory)
        ),
        "EmployeeDocumentService": EmployeeDocumentService(factory, attachments_root),
        "EmployeeScheduleService": schedules,
        "EmployeeWorkingTimeService": EmployeeWorkingTimeService(factory, schedules),
        "EmployeeWorkRegistrationService": EmployeeWorkRegistrationService(factory),
        "EmployeeAdminManagementService": EmployeeAdminManagementService(factory),
    }
