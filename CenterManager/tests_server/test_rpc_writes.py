"""TECH-106b: remote writes, their permissions, their events and their errors."""

from __future__ import annotations

import logging
import os
import re
import threading
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import DateTime, create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

import centermanager.models  # noqa: F401
from centermanager.core.clock import get_clock, set_clock, zoned_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.database.base import Base
from centermanager.database.seed import seed_roles_and_permissions
from centermanager.events.handlers import HighlightTimelineHandler
from centermanager.events.highlight_events import StudentHighlightCreated
from centermanager.events.student_events import StudentUpdated
from centermanager.models.audit_log import AuditLog
from centermanager.models.class_ import Class
from centermanager.models.employee_work_registration import EmployeeWorkRegistration
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_freeze import EnrollmentFreeze
from centermanager.models.expense import Expense
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.income import Income
from centermanager.models.parent import Parent
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.models.student_highlight import StudentHighlight
from centermanager.models.timeline_event import TimelineEvent
from centermanager.models.user import User
from centermanager.security.password import hash_password
from centermanager.services.class_service import (
    ClassAlreadyDeletedError,
    ClassArchivedError,
    ClassFullError,
    ClassNotDeletedError,
    ClassNotFoundError,
    ClassValidationError,
    StudentAlreadyEnrolledError,
)
from centermanager.services.enrollment_reconciliation_service import (
    EnrollmentReconciliationValidationError,
)
from centermanager.services.enrollment_service import (
    EnrollmentAlreadyActiveError,
    EnrollmentValidationError,
    InvalidEnrollmentTransitionError,
)
from centermanager.services.enrollment_transfer_service import EnrollmentTransferValidationError
from centermanager.services.exceptions import (
    StudentAlreadyDeletedError,
    StudentNotDeletedError,
    StudentNotFoundError,
    StudentValidationError,
)
from centermanager.services.expense_service import ExpenseNotFoundError, ExpenseValidationError
from centermanager.services.income_service import IncomeNotFoundError, IncomeValidationError
from centermanager.services.permission_service import PermissionDeniedError, PermissionService
from centermanager.services.session_note_service import (
    SessionNoteNotFoundError,
    SessionNoteValidationError,
)
from centermanager.services.session_service import SessionValidationError
from centermanager.services.tuition_adjustment_service import RefundExceedsAvailableError
from centermanager.services.wallet_transfer_service import (
    WalletTransferNotFoundError,
    WalletTransferValidationError,
)
from centermanager.wire import decode, decode_exception, encode
from centermanager_server.app import create_app
from centermanager_server.db import create_session_factory
from centermanager_server.rpc.registry import RPC_METHODS, ServiceEnforced
from centermanager_server.settings import Settings
import admin_cases
import staff_cases
from test_rpc_reads import (
    CLOSED_MONTH,
    IMPORT_ROWS,
    MISSING_ID,
    PASSWORD,
    TODAY,
    _desktop_services,
    _Env,
    _seed,
)

ROLES = ("admin", "manager", "teacher", "reception", "finance")
STUDENT_STAFF = {"admin", "manager", "teacher", "reception"}
TEACHING_STAFF = {"admin", "manager", "teacher"}
MANAGEMENT = {"admin", "manager"}
FINANCE_STAFF = {"admin", "manager", "finance"}

NEXT_YEAR = date(TODAY.year + 1, 1, 1)

# The approved table (Issues #43 and #64, D-015) as role names, kept apart from the
# registry: changing a policy or a seeded role must fail here.
ALLOWED_ROLES = {
    "StudentService.create_student": STUDENT_STAFF,
    "StudentService.update_student": STUDENT_STAFF,
    "StudentService.archive_student": MANAGEMENT,
    "StudentService.activate_student": MANAGEMENT,
    "StudentService.restore_student": MANAGEMENT,
    "StudentService.delete_student": MANAGEMENT,
    "StudentService.remove_profile_image": STUDENT_STAFF,
    "StudentDocumentService.delete_document": MANAGEMENT,
    "StudentImportService.import_rows": MANAGEMENT,
    "ParentService.create_parent": STUDENT_STAFF,
    "ParentService.update_parent": STUDENT_STAFF,
    "ParentService.delete_parent": STUDENT_STAFF,
    "AssessmentService.create_assessment": STUDENT_STAFF,
    "AssessmentService.update_assessment": STUDENT_STAFF,
    "AssessmentService.delete_assessment": STUDENT_STAFF,
    "StudentNoteService.create_note": STUDENT_STAFF,
    "StudentNoteService.update_note": STUDENT_STAFF,
    "StudentNoteService.delete_note": STUDENT_STAFF,
    "ClassService.create_class": TEACHING_STAFF,
    "ClassService.update_class": TEACHING_STAFF,
    "ClassService.archive_class": MANAGEMENT,
    "ClassService.restore_class": MANAGEMENT,
    "ClassService.assign_teacher": MANAGEMENT,
    "ClassService.remove_teacher": MANAGEMENT,
    "ClassService.enroll_student": STUDENT_STAFF,
    "ClassService.withdraw_student": STUDENT_STAFF,
    "ClassService.renew_student": STUDENT_STAFF,
    # Whatever changes an existing contract stays with the management (D-024).
    "ClassService.restore_student": MANAGEMENT,
    # The service itself requires the admin-only tuition.enrollment.override.
    "ClassService.reconcile_legacy_enrollment_duplicate": {"admin"},
    "ClassService.mark_legacy_enrollment_legitimate": {"admin"},
    "EnrollmentService.enroll": STUDENT_STAFF,
    "EnrollmentService.withdraw": STUDENT_STAFF,
    "EnrollmentService.complete": STUDENT_STAFF,
    "EnrollmentService.freeze": MANAGEMENT,
    "EnrollmentService.resume": MANAGEMENT,
    "EnrollmentService.restore": MANAGEMENT,
    "EnrollmentTransferService.transfer": MANAGEMENT,
    "SessionService.create_session": TEACHING_STAFF,
    "SessionService.complete_scheduled_session": TEACHING_STAFF,
    "SessionService.update_session": TEACHING_STAFF,
    "SessionService.cancel_session": TEACHING_STAFF,
    "SessionNoteService.create_note": TEACHING_STAFF,
    "SessionNoteService.update_note": TEACHING_STAFF,
    "SessionNoteService.delete_note": TEACHING_STAFF,
    "StudentHighlightService.create_highlight": TEACHING_STAFF,
    "StudentHighlightService.update_highlight": TEACHING_STAFF,
    "StudentHighlightService.delete_highlight": TEACHING_STAFF,
    "AttendanceService.save_session_attendance": TEACHING_STAFF,
    "AttendanceService.batch_update_attendance": TEACHING_STAFF,
    "TuitionAdjustmentService.refund": FINANCE_STAFF,
    "TuitionAdjustmentService.credit_adjustment": FINANCE_STAFF,
    "IncomeService.create_income": FINANCE_STAFF,
    "IncomeService.create_tuition_credit_only": FINANCE_STAFF,
    "IncomeService.create_tuition_payment_with_credit": FINANCE_STAFF,
    "IncomeService.update_income": FINANCE_STAFF,
    "IncomeService.void_income": FINANCE_STAFF,
    "IncomeService.delete_income": FINANCE_STAFF,
    "ExpenseService.create_expense": FINANCE_STAFF,
    "ExpenseService.update_expense": FINANCE_STAFF,
    "ExpenseService.reimburse_expense": FINANCE_STAFF,
    "ExpenseService.delete_expense": FINANCE_STAFF,
    "WalletTransferService.create_transfer": FINANCE_STAFF,
    "WalletTransferService.void_transfer": FINANCE_STAFF,
    "FinanceAttachmentService.remove_attachment": FINANCE_STAFF,
    "FinancialSettlementService.save_draft": FINANCE_STAFF,
    # Closing the books and changing their periods stay with the administrator.
    "FinancialSettlementService.confirm": {"admin"},
    "FinancialSettlementService.reopen": {"admin"},
    "FinancePeriodService.configure": {"admin"},
    "FinancePeriodService.deactivate": {"admin"},
    **staff_cases.ALLOWED_ROLES,
    **admin_cases.ALLOWED_ROLES,
}

# name -> (ids -> (args, kwargs)): one valid call on the seeded data.
WRITE_CASES = {
    "StudentService.create_student": lambda i: (
        (), {"full_name": "New Student", "date_of_birth": date(2015, 2, 3), "status": "ACTIVE"}
    ),
    "StudentService.update_student": lambda i: (
        (), {"student_id": i.student, "full_name": "Renamed", "preferred_name": None}
    ),
    "StudentService.archive_student": lambda i: ((i.student,), {}),
    "StudentService.activate_student": lambda i: ((i.archived_student,), {}),
    "StudentService.restore_student": lambda i: ((i.deleted_student,), {}),
    "StudentService.delete_student": lambda i: ((i.student,), {}),
    "StudentService.remove_profile_image": lambda i: ((i.student,), {}),
    "StudentDocumentService.delete_document": lambda i: ((i.document,), {}),
    "StudentImportService.import_rows": lambda i: ((IMPORT_ROWS,), {}),
    "ParentService.create_parent": lambda i: (
        (i.student, "Parent New"), {"relationship": "Father", "phone": "0911111111"}
    ),
    "ParentService.update_parent": lambda i: ((i.parent,), {"phone": "0922222222"}),
    "ParentService.delete_parent": lambda i: ((i.parent,), {}),
    "AssessmentService.create_assessment": lambda i: (
        (i.student, TODAY, "Monthly", "Logic", "Typing", "Loops"), {"overall_score": 5}
    ),
    "AssessmentService.update_assessment": lambda i: ((i.assessment,), {"overall_score": 2}),
    "AssessmentService.delete_assessment": lambda i: ((i.assessment,), {}),
    "StudentNoteService.create_note": lambda i: ((i.student, "General", "New note"), {}),
    "StudentNoteService.update_note": lambda i: ((i.note,), {"content": "Edited"}),
    "StudentNoteService.delete_note": lambda i: ((i.note,), {}),
    "ClassService.create_class": lambda i: (
        ("CLS-NEW",),
        {"course": "Python", "start_date": TODAY, "course_fee": 900000, "duration_months": 3,
         "planned_sessions": 12, "sessions_per_week": 1},
    ),
    "ClassService.update_class": lambda i: ((), {"class_id": i.class_, "course_fee": 1200000}),
    "ClassService.archive_class": lambda i: ((i.class_,), {}),
    "ClassService.restore_class": lambda i: ((i.archived_class,), {}),
    "ClassService.assign_teacher": lambda i: ((i.target_class, i.teacher), {}),
    "ClassService.remove_teacher": lambda i: ((i.class_, i.teacher), {}),
    "ClassService.enroll_student": lambda i: (
        (i.target_class, i.student), {"enrolled_from_session": 2}
    ),
    "ClassService.withdraw_student": lambda i: ((i.class_, i.student), {"reason": "Moved"}),
    "ClassService.renew_student": lambda i: ((i.ran_out_class, i.ran_out_enrollment), {}),
    "ClassService.restore_student": lambda i: (
        (i.class_, i.withdrawn, i.withdrawn_enrollment), {"reason": "By mistake"}
    ),
    "ClassService.reconcile_legacy_enrollment_duplicate": lambda i: (
        (i.class_, i.duplicate_enrollment, i.canonical_enrollment), {"reason": "Duplicate"}
    ),
    "ClassService.mark_legacy_enrollment_legitimate": lambda i: (
        (i.class_, i.duplicate_enrollment), {"reason": "Two contracts"}
    ),
    "EnrollmentService.enroll": lambda i: ((i.student, i.target_class), {}),
    "EnrollmentService.withdraw": lambda i: ((i.enrollment,), {"reason": "Moved"}),
    "EnrollmentService.complete": lambda i: ((i.enrollment,), {}),
    "EnrollmentService.freeze": lambda i: ((i.enrollment, 8, "Holiday"), {}),
    "EnrollmentService.resume": lambda i: ((i.frozen_enrollment, 4, "Back"), {}),
    "EnrollmentService.restore": lambda i: (
        (i.withdrawn_enrollment,), {"reason": "By mistake"}
    ),
    "EnrollmentTransferService.transfer": lambda i: (
        (i.enrollment, i.target_class), {"transfer_all_credit": True, "reason": "Level"}
    ),
    "SessionService.create_session": lambda i: (
        (i.class_, "Lesson new", TODAY),
        # Saved as cancelled it also moves the range of the enrollments.
        {"start_time": time(18), "end_time": time(19, 30), "status": "Cancelled"},
    ),
    "SessionService.complete_scheduled_session": lambda i: ((i.due_session,), {}),
    "SessionService.update_session": lambda i: (
        (i.due_session,), {"title": "Renamed lesson", "status": "Cancelled"}
    ),
    "SessionService.cancel_session": lambda i: ((i.due_session,), {}),
    "SessionNoteService.create_note": lambda i: (
        (i.second_session, "COMPLETED", "GOOD"), {"homework": "Exercise 2"}
    ),
    "SessionNoteService.update_note": lambda i: ((i.session,), {"homework": "Exercise 3"}),
    "SessionNoteService.delete_note": lambda i: ((i.session,), {}),
    "StudentHighlightService.create_highlight": lambda i: (
        (i.session, i.student, "POSITIVE", "Helped a friend"), {"description": "Twice"}
    ),
    "StudentHighlightService.update_highlight": lambda i: ((i.highlight,), {"title": "Edited"}),
    "StudentHighlightService.delete_highlight": lambda i: ((i.highlight,), {}),
    "AttendanceService.save_session_attendance": lambda i: (
        (),
        {"session_id": i.second_session, "attendance_rows": {
            student: {"status": "Late", "arrival_time": "18:10", "teacher_note": None}
            for student in i.second_roster
        }},
    ),
    "AttendanceService.batch_update_attendance": lambda i: (
        (i.second_session, {i.student: "Present"}), {}
    ),
    "TuitionAdjustmentService.refund": lambda i: (
        (i.frozen_enrollment, Decimal("1000.50"), "CASH", TODAY),
        {"reason": "Overpaid", "idempotency_key": "refund-1",
         "origin_income_id": i.prepaid_income},
    ),
    "TuitionAdjustmentService.credit_adjustment": lambda i: (
        (i.enrollment, Decimal("2000"), TODAY),
        {"reason": "Makeup", "idempotency_key": "credit-1"},
    ),
    "IncomeService.create_income": lambda i: (
        (Decimal("250000.50"), "Tuition", "CASH", TODAY),
        {"student_id": i.student, "class_id": i.class_, "enrollment_id": i.enrollment,
         "note": "First part", "idempotency_key": "income-1", "invoice_status": "INVOICED"},
    ),
    "IncomeService.create_tuition_credit_only": lambda i: (
        (),
        {"student_id": i.student, "class_id": i.class_, "enrollment_id": i.enrollment,
         "credit_amount": Decimal("3000"), "credit_reason": "Makeup",
         "adjustment_date": TODAY, "idempotency_key": "credit-only-1"},
    ),
    "IncomeService.create_tuition_payment_with_credit": lambda i: (
        (),
        {"student_id": i.student, "class_id": i.class_, "enrollment_id": i.enrollment,
         "amount": Decimal("200000"), "payment_method": "BANK", "payment_date": TODAY,
         "credit_amount": Decimal("4000"), "credit_reason": "Discount",
         "idempotency_key": "income-2", "invoice_status": "NOT_INVOICED"},
    ),
    "IncomeService.update_income": lambda i: (
        (i.income,),
        {"amount": Decimal("654321.25"), "payment_date": TODAY, "invoice_status": "INVOICED"},
    ),
    "IncomeService.void_income": lambda i: ((i.income, "Entered twice"), {}),
    "IncomeService.delete_income": lambda i: ((i.income,), {}),
    "ExpenseService.create_expense": lambda i: (
        ("Office Rent", "December rent", Decimal("1500000.50"), "BANK", TODAY),
        {"idempotency_key": "expense-1"},
    ),
    "ExpenseService.update_expense": lambda i: (
        (i.expense,), {"amount": Decimal("2400000"), "payment_date": TODAY}
    ),
    "ExpenseService.reimburse_expense": lambda i: ((i.advance, "CASH", TODAY), {}),
    "ExpenseService.delete_expense": lambda i: ((i.expense,), {}),
    "WalletTransferService.create_transfer": lambda i: (
        (TODAY, "CASH", "BANK", Decimal("1500000.50")),
        {"note": "Slip 13", "idempotency_key": "wallet-transfer-1"},
    ),
    "WalletTransferService.void_transfer": lambda i: ((i.wallet_transfer, "Entered twice"), {}),
    "FinanceAttachmentService.remove_attachment": lambda i: ((i.voucher,), {}),
    "FinancialSettlementService.save_draft": lambda i: (
        (), {"target_date": i.lesson_day, "opening_cash": Decimal("1000")}
    ),
    "FinancialSettlementService.confirm": lambda i: (
        (),
        {"target_date": i.lesson_day, "actual_closing_cash": Decimal("0"),
         "actual_closing_bank": Decimal("0"), "comment": "Counted"},
    ),
    "FinancialSettlementService.reopen": lambda i: (
        (), {"target_date": CLOSED_MONTH, "reason": "Late invoice"}
    ),
    "FinancePeriodService.configure": lambda i: ((3, NEXT_YEAR), {}),
    "FinancePeriodService.deactivate": lambda i: ((i.period, TODAY), {}),
    **staff_cases.WRITE_CASES,
    **admin_cases.WRITE_CASES,
}

# Writes that publish nothing in the services; the desktop app behaves the same.
SILENT_WRITES = {
    "StudentDocumentService.delete_document",
    "ClassService.mark_legacy_enrollment_legitimate",
    "StudentService.create_student",
    "StudentImportService.import_rows",
    "StudentService.restore_student",
    "StudentNoteService.create_note",
    "StudentNoteService.update_note",
    "StudentNoteService.delete_note",
    "SessionNoteService.create_note",
    "SessionNoteService.update_note",
    "SessionNoteService.delete_note",
    "StudentHighlightService.update_highlight",
    "StudentHighlightService.delete_highlight",
    "EnrollmentTransferService.transfer",
    *staff_cases.SILENT_WRITES,
    *admin_cases.SILENT_WRITES,
    "FinancialSettlementService.save_draft",
    "FinancialSettlementService.confirm",
    "FinancialSettlementService.reopen",
    "FinancePeriodService.configure",
    "FinancePeriodService.deactivate",
}


def _seed_writes(factory):
    """The read fixture plus one user per seeded role and the rows writes need."""
    with factory() as db:
        seed_roles_and_permissions(db)
    # The read fixture brings its own permissions, so reuse the seeded ones.
    ids = _seed(factory, existing_permissions=True)
    password_hash = hash_password(PASSWORD)
    with factory.begin() as db:
        custom = Role(name="custom", display_name="Custom")
        db.add(custom)
        db.flush()
        # The seeder's own admin user must change its password first.
        db.query(User).filter(User.username == "admin").delete()
        roles = dict(db.execute(select(Role.name, Role.id)).all())
        for username, role in [*((name, name) for name in ROLES), ("target", "reception")]:
            db.add(User(
                username=username, password_hash=password_hash, full_name=f"User {username}",
                role_id=roles[role], is_active=True, force_password_change=False,
                login_attempts=0,
            ))
        students = {row.student_code: row for row in db.scalars(select(Student))}
        students["HS-BULK-02"].deleted_at = datetime(2026, 1, 1)
        lessons = {
            row.session_number: row.id
            for row in db.scalars(select(Session).where(Session.class_id == ids.class_))
        }
        due = Session(
            class_id=ids.class_, session_number=5, title="Due lesson",
            # Not in the past: an open past session would refuse the seeded restore (BUG-037).
            scheduled_date=TODAY, status="Scheduled",
        )
        frozen = Enrollment(
            student_id=students["HS-BULK-01"].id, class_id=ids.target_class,
            class_name="CLS002", course_name="Scratch", status="ACTIVE",
            start_date=ids.lesson_day, agreed_course_fee=Decimal("800000"),
            unit_fee=Decimal("100000"), planned_sessions=8,
            enrolled_from_session=1, enrolled_until_session=8,
        )
        advance = Expense(
            category="Equipment", description="Bought by a teacher", amount=Decimal("60000.20"),
            payment_method="PERSONAL", funding_source=Expense.FUNDING_PERSONAL, status="Pending",
            payment_date=ids.lesson_day, paid_by="Teacher Main",
        )
        db.add_all([due, frozen, advance])
        db.flush()
        # Paid ahead: only tuition that has not been learned can be refunded (D-021).
        prepaid = Income(
            student_id=frozen.student_id, class_id=frozen.class_id, enrollment_id=frozen.id,
            amount=Decimal("800000"), income_type="Tuition", payment_method="CASH",
            payment_date=ids.lesson_day, status="ACTIVE",
        )
        db.add(prepaid)
        db.flush()
        ids.prepaid_income = prepaid.id
        db.add(EnrollmentFreeze(enrollment_id=frozen.id, start_session=2, reason="Travel"))
        # A contract of one session that was taught, in a class that goes on (BUG-042).
        short = Class(
            name="CLS-RAN-OUT", course="Python", capacity=5, status="ACTIVE", course_fee=400_000,
            planned_sessions=4, sessions_per_week=1, duration_months=1, start_date=ids.lesson_day,
        )
        db.add(short)
        db.flush()
        ran_out = Enrollment(
            student_id=students["HS-BULK-01"].id, class_id=short.id, class_name=short.name,
            course_name=short.course, status="ACTIVE", start_date=ids.lesson_day,
            agreed_course_fee=Decimal("100000"), unit_fee=Decimal("100000"), planned_sessions=1,
            enrolled_from_session=1, enrolled_until_session=1,
        )
        db.add_all([ran_out, Session(
            class_id=short.id, session_number=1, title="Only lesson", status="Completed",
            scheduled_date=ids.lesson_day, actual_date=ids.lesson_day,
        )])
        db.flush()
        ids.ran_out_class, ids.ran_out_enrollment = short.id, ran_out.id

        def enrollment(code: str, status: str) -> int:
            return db.scalars(select(Enrollment.id).where(
                Enrollment.student_id == students[code].id, Enrollment.status == status,
                Enrollment.class_id == ids.class_,
            )).one()

        ids.archived_student = students["HS-DONE"].id
        ids.deleted_student = students["HS-BULK-02"].id
        ids.duplicate_enrollment = enrollment("HS-DUP", "WITHDRAWN")
        ids.canonical_enrollment = enrollment("HS-DUP", "ACTIVE")
        ids.frozen_enrollment = frozen.id
        ids.due_session, ids.second_session = due.id, lessons[2]
        ids.parent = db.scalars(select(Parent.id).where(Parent.name == "Parent Main")).one()
        ids.highlight = db.scalars(select(StudentHighlight.id)).one()
        ids.target_user = db.scalars(select(User.id).where(User.username == "target")).one()
        ids.custom_role = custom.id
        locked = db.query(User).filter(User.username == "staff_b").one()
        locked.login_attempts, locked.locked_until = 5, datetime(2100, 1, 1)
        ids.locked_user = locked.id
        ids.advance = advance.id
        ids.period = db.scalars(select(FinancePeriod.id)).one()
    return ids


# Logins differ between the two databases, and the seeder inserts role
# permissions in set order; no write compared here touches these tables.
_UNCOMPARED_TABLES = {"auth_sessions", "users", "role_permissions"}


def _without_times(value):
    """Audit values quote the moment of a void, a deletion or a closing."""
    if isinstance(value, dict):
        return {key: _without_times(item) for key, item in value.items()}
    if isinstance(value, str):
        return re.sub(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(\.\d+)?", "<clock>", value)
    return value


class _Database:
    """One schema whose seeded state can be compared and restored."""

    def __init__(self, admin_engine, configured_url: str) -> None:
        self._admin = admin_engine
        self.schema = "cm_rpc_writes_" + uuid.uuid4().hex[:12]
        self._backup = self.schema + "_seed"
        with admin_engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))
            connection.execute(text(f'CREATE SCHEMA "{self._backup}"'))
        self.url = make_url(configured_url).update_query_dict(
            {"options": f"-csearch_path={self.schema}"}
        ).render_as_string(hide_password=False)
        self.engine = create_engine(self.url)
        Base.metadata.create_all(self.engine)
        self.factory = create_session_factory(self.engine)
        self.ids = _seed_writes(self.factory)
        self._tables = [table.name for table in Base.metadata.sorted_tables]

    def snapshot(self) -> None:
        with self.engine.begin() as connection:
            for name in self._tables:
                connection.execute(text(
                    f'CREATE TABLE "{self._backup}"."{name}" AS TABLE "{self.schema}"."{name}"'
                ))
            self._sequences = [
                (row.sequencename, row.last_value) for row in connection.execute(text(
                    "SELECT sequencename, last_value FROM pg_sequences WHERE schemaname = :s"
                ), {"s": self.schema})
            ]
        self.seeded = self.fingerprint()

    def restore(self) -> None:
        """Return to the seeded rows and ids unless nothing changed."""
        if self.fingerprint() == self.seeded:
            return
        with self.engine.begin() as connection:
            names = ", ".join(f'"{name}"' for name in self._tables)
            connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
            connection.execute(text("SET LOCAL session_replication_role = replica"))
            for name in self._tables:
                connection.execute(text(
                    f'INSERT INTO "{name}" SELECT * FROM "{self._backup}"."{name}"'
                ))
            for name, value in self._sequences:
                if value is not None:
                    connection.execute(
                        text("SELECT setval(CAST(:name AS regclass), :value)"),
                        {"name": f'"{self.schema}"."{name}"', "value": value},
                    )

    def fingerprint(self) -> tuple:
        """A digest of every row of every business table."""
        query = " UNION ALL ".join(
            f"SELECT '{name}', count(*), md5(string_agg(t::text, '|' ORDER BY t::text)) "
            f'FROM "{name}" t'
            for name in self._tables
        )
        with self.engine.connect() as connection:
            return tuple(sorted(tuple(row) for row in connection.execute(text(query))))

    def rows(self) -> dict[str, list]:
        """Every row, with clock readings reduced to whether they are set."""
        content = {}
        with self.engine.connect() as connection:
            for table in Base.metadata.sorted_tables:
                if table.name in _UNCOMPARED_TABLES:
                    continue
                columns = list(table.columns)
                content[table.name] = sorted(
                    (
                        {
                            column.name: (value is not None)
                            if isinstance(column.type, DateTime) else _without_times(value)
                            for column, value in zip(columns, row)
                        }
                        for row in connection.execute(select(*columns))
                    ),
                    key=repr,
                )
        return content

    def drop(self) -> None:
        self.engine.dispose()
        with self._admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{self.schema}" CASCADE'))
            connection.execute(text(f'DROP SCHEMA "{self._backup}" CASCADE'))


class _WriteEnv(_Env):
    def __init__(self, client: TestClient, remote: _Database, local: _Database) -> None:
        super().__init__(client, remote.factory, remote.ids)
        self.remote = remote
        self.local = local
        self.desktop = _desktop_services(local.factory)
        bus = self.desktop["StudentService"]._event_bus
        # app.py registers this handler next to the services.
        bus.register(StudentHighlightCreated, HighlightTimelineHandler(
            self.desktop["TimelineService"], self.desktop["SessionService"]
        ))
        self.local_events: list = []
        publish = bus.publish

        def recording_publish(event) -> None:
            self.local_events.append(event)
            publish(event)

        bus.publish = recording_publish

    def write_case(self, name: str):
        return WRITE_CASES[name](self.ids)

    def direct(self, username: str, name: str, /, *args, **kwargs):
        service, method = name.split(".")
        permissions = PermissionService(self.local.factory)
        user = permissions.get_user(permissions.get_user_by_username(username).id)
        self.local_events.clear()
        with CurrentUserContext(user):
            return getattr(self.desktop[service], method)(*args, **kwargs)


@pytest.fixture(scope="module")
def write_env():
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for RPC write tests.")
    admin_engine = create_engine(configured_url)
    databases: list[_Database] = []
    try:
        for _ in range(2):
            databases.append(_Database(admin_engine, configured_url))
        remote, local = databases
        assert vars(remote.ids) == vars(local.ids)
        app = create_app(Settings(
            _env_file=None, database_url=remote.url,
            jwt_secret="test-only-secret-with-at-least-32-characters",
            min_client_version="1.2.0",
        ))
        with TestClient(app) as client:
            env = _WriteEnv(client, remote, local)
            roster = env.result("admin", "AttendanceService.get_roster_for_session",
                                remote.ids.second_session)
            env.ids.second_roster = [student.id for student in roster]
            # Logging in updates the user row, so log in before the snapshot.
            for username in (*ROLES, "staff_a", "no_reads"):
                env.token(username)
            for database in databases:
                database.snapshot()
            yield env
    finally:
        for database in databases:
            database.drop()
        admin_engine.dispose()


@pytest.fixture
def env(write_env, at_center_time):
    # The seeded rows belong to TODAY: an open check-in, the coming week. A run that
    # crosses midnight at the center must not find them a day old (QA-102).
    at_center_time(*TODAY.timetuple()[:3], 10, 30)
    write_env.remote.restore()
    write_env.local.restore()
    return write_env


def _without_clock(event) -> tuple:
    return type(event), {k: v for k, v in vars(event).items() if k != "timestamp"}


def _comparable(value):
    """Encoded result with clock readings removed."""
    if isinstance(value, dict):
        if set(value) == {"$dt"}:
            return "<clock>"
        # Only the users of the remote side have signed in.
        content = {k: _comparable(v) for k, v in value.items() if k != "last_login"}
        if isinstance(content.get("permissions"), list):
            # The permissions of a role have no order; "$id" counts positions.
            content["permissions"] = sorted(
                ({k: v for k, v in item.items() if k != "$id"} for item in content["permissions"]),
                key=repr,
            )
        return content
    return [_comparable(item) for item in value] if isinstance(value, list) else value


# --- Permissions ----------------------------------------------------------------


def test_every_write_method_has_a_case_and_approved_roles() -> None:
    writes = {
        f"{service}.{method}"
        for service, policies in RPC_METHODS.items()
        for method, policy in policies.items()
        if policy.writes
    }
    assert writes == set(ALLOWED_ROLES) == set(WRITE_CASES)


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("name", sorted(WRITE_CASES))
def test_write_is_allowed_for_exactly_the_approved_roles(env, name: str, role: str) -> None:
    args, kwargs = env.write_case(name)

    response = env.rpc(role, name, *args, **kwargs)

    if role in ALLOWED_ROLES[name]:
        assert response.status_code == 200, response.text
        assert env.remote.fingerprint() != env.remote.seeded
    else:
        assert response.status_code == 403, response.text
        service, method = name.split(".")
        refusal = type(decode_exception(response.json()["error"]))
        if isinstance(RPC_METHODS[service][method], ServiceEnforced):
            assert refusal.__name__.endswith("AccessDeniedError")
        else:
            assert refusal is PermissionDeniedError
        assert "events" not in response.json()
        assert env.remote.fingerprint() == env.remote.seeded


@pytest.fixture(params=[(0, 23, 59), (1, 0, 1)], ids=["23:59", "00:01"])
def around_midnight(request, write_env):
    """The hour at which the test run arrives here; the rows were seeded on TODAY."""
    days, hour, minute = request.param
    zone = ZoneInfo("Asia/Ho_Chi_Minh")
    arrival = datetime.combine(TODAY + timedelta(days=days), time(hour, minute), zone)
    installed = get_clock()
    set_clock(zoned_clock(zone, lambda: arrival))
    yield
    set_clock(installed)


def test_a_check_out_does_not_depend_on_the_hour_of_the_run(around_midnight, env) -> None:
    """QA-102: the seeded check-in is of TODAY, and a check-out must be on its day."""
    name = "EmployeeWorkingTimeService.check_out"
    args, kwargs = env.write_case(name)
    entry = env.result("manager", name, *args, **kwargs)
    assert entry.end_time is not None and entry.work_date == TODAY


@pytest.mark.parametrize("status", ["ARCHIVED", "ACTIVE"])
def test_an_edit_cannot_archive_or_reactivate_without_that_permission(env, status) -> None:
    # A student with an open enrollment is archived by the command only (BUG-027).
    student = env.ids.archived_student if status == "ACTIVE" else env.ids.withdrawn
    name = "StudentService.update_student"
    for role in ("teacher", "reception"):
        assert env.rpc(role, name, student, status=status).status_code == 403
        # Positionally as well: status is the sixth parameter.
        positional = env.rpc(role, name, student, "Renamed", None, None, None, status)
        assert positional.status_code == 403
    assert env.remote.fingerprint() == env.remote.seeded
    if status == "ARCHIVED":
        assert env.rpc("manager", name, env.ids.student, status=status).status_code == 422
        assert env.remote.fingerprint() == env.remote.seeded
    assert env.result("manager", name, student, status=status).status == status


@pytest.mark.parametrize("status", ["ARCHIVED", "active", "", None, 1])
def test_class_status_accepts_only_the_values_of_the_form(env, status) -> None:
    for name, args in (
        ("ClassService.create_class", ("CLS-NEW",)),
        ("ClassService.update_class", (env.ids.class_,)),
    ):
        response = env.rpc("admin", name, *args, status=status)
        assert response.status_code == 422, response.text
        assert response.json()["error"] == {"type": "INVALID_ARGUMENTS"}
    assert env.remote.fingerprint() == env.remote.seeded
    for status in ("INACTIVE", "ACTIVE"):
        changed = env.result("admin", "ClassService.update_class", env.ids.class_, status=status)
        assert changed.status == status


DISCOUNTS = {
    "older amount": {"discount_amount": Decimal("200000")},
    "older amount with a reason": {
        "discount_amount": Decimal("200000"), "discount_reason": "Sibling",
    },
    "percent": {
        "discount_type": "PERCENT", "discount_value": Decimal("25"),
        "discount_source": "MANUAL", "discount_reason": "Sibling",
    },
    "fixed": {
        "discount_type": "FIXED", "discount_value": Decimal("200000"),
        "discount_source": "MANUAL", "discount_reason": "Sibling",
    },
}


@pytest.mark.parametrize("discount", DISCOUNTS.values(), ids=DISCOUNTS)
@pytest.mark.parametrize("name", ["EnrollmentService.enroll", "ClassService.enroll_student"])
def test_a_discount_needs_the_permission_and_a_reason(env, name, discount) -> None:
    """BUG-026: the older ``discount_amount`` asked for neither."""
    ids = env.ids
    args = (ids.student, ids.target_class)
    if name.startswith("ClassService"):
        args = args[::-1]
    for role in sorted(STUDENT_STAFF - {"admin"}):
        assert env.rpc(role, name, *args, **discount).status_code == 403, role
    unexplained = env.rpc("admin", name, *args, **{**discount, "discount_reason": "  "})
    assert unexplained.status_code == 422, unexplained.text
    assert "reason is required" in unexplained.text
    assert env.remote.fingerprint() == env.remote.seeded

    if "discount_reason" in discount:
        saved = env.result("admin", name, *args, **discount)
        assert saved.discount_amount == Decimal("200000")
        with env.remote.factory() as db:
            log = db.scalars(
                select(AuditLog).where(AuditLog.action == "TUITION_ENROLLMENT_DISCOUNT")
            ).one()
        assert log.target_id == str(saved.id) and "Sibling" in log.details


@pytest.mark.parametrize("name", ["EnrollmentService.enroll", "ClassService.enroll_student"])
def test_an_individually_agreed_fee_is_refused_for_every_role(env, name) -> None:
    """D-022: also for the administrator, with a message for the user."""
    ids = env.ids
    args = (ids.student, ids.target_class)
    if name.startswith("ClassService"):
        args = args[::-1]
    for role in sorted(STUDENT_STAFF):
        response = env.rpc(role, name, *args, agreed_course_fee_override=Decimal("500000"),
                           override_reason="Friend")
        assert response.status_code == 422, role
        error = decode_exception(response.json()["error"])
        assert type(error) is EnrollmentValidationError and "giá niêm yết" in str(error)
    assert env.remote.fingerprint() == env.remote.seeded


def test_client_cannot_choose_the_actor(env) -> None:
    """An actor built by the client would pass the admin-only checks in the service."""
    with env.remote.factory() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        assert admin.role.name == "admin"
    pricing = {"discount_amount": Decimal("1"), "discount_reason": "Mine"}
    for name, args in (
        ("EnrollmentService.enroll", (env.ids.student, env.ids.target_class)),
        ("ClassService.enroll_student", (env.ids.target_class, env.ids.student)),
    ):
        assert env.rpc("reception", name, *args, **pricing).status_code == 403
        for actor in (admin, None):
            forged = env.rpc("reception", name, *args, actor=actor, **pricing)
            assert forged.status_code == 422
            assert forged.json()["error"] == {"type": "INVALID_ARGUMENTS"}
    assert env.remote.fingerprint() == env.remote.seeded


# --- Parity ---------------------------------------------------------------------

PARITY_WRITES = sorted(name for name in WRITE_CASES if not name.startswith("PermissionService."))


@pytest.mark.parametrize("name", PARITY_WRITES)
def test_write_over_http_equals_direct_service_call(env, name: str) -> None:
    args, kwargs = env.write_case(name)
    # A non-admin wherever possible: its name must reach timeline and audit.
    actor = next(role for role in ("teacher", "manager", "admin")
                 if role in ALLOWED_ROLES[name])
    if name == "EnrollmentTransferService.transfer":
        actor = "manager"  # the amounts are withheld without finance.view
    # A finance user receives less of the student: see test_rpc_student_privacy.py.
    limits = {}
    if actor != "admin":
        # Only the name of the person who accepted: see test_rpc_admin.py.
        limits[EmployeeWorkRegistration, "accepted_by"] = frozenset({"id", "full_name"})

    expected = env.direct(actor, name, *args, **kwargs)
    expected_events = [_without_clock(event) for event in env.local_events]
    response = env.rpc(actor, name, *args, **kwargs)

    assert response.status_code == 200, response.text
    body = response.json()
    assert _comparable(body["result"]) == _comparable(encode(expected, limited=limits))
    assert encode(decode(body["result"])) == body["result"]
    assert env.remote.rows() == env.local.rows()
    events = [decode(event) for event in body["events"]]
    assert [_without_clock(event) for event in events] == expected_events
    assert bool(events) == (name not in SILENT_WRITES)


def test_history_names_the_user_of_the_token(env) -> None:
    ids = env.ids
    env.result("teacher", "StudentService.update_student", ids.student, notes="Seen")
    env.result("manager", "EnrollmentService.freeze", ids.enrollment, 8, "Holiday")
    with env.remote.factory() as db:
        edited = db.scalars(select(TimelineEvent).where(
            TimelineEvent.student_id == ids.student, TimelineEvent.title == "Student Updated"
        )).one()
        frozen = db.scalars(select(AuditLog).where(
            AuditLog.action == "TUITION_ENROLLMENT_FREEZE"
        )).one()
        manager = db.scalars(select(User.id).where(User.username == "manager")).one()
    assert edited.created_by == "teacher"
    assert frozen.actor_id == manager


def test_highlight_reaches_the_student_timeline(env) -> None:
    name = "StudentHighlightService.create_highlight"
    args, kwargs = env.write_case(name)
    env.result("teacher", name, *args, **kwargs)
    timeline = env.result("teacher", "TimelineService.get_student_timeline", env.ids.student)
    entries = [event for event in timeline if event.title == "Student Highlight"]
    assert len(entries) == 1
    assert "Helped a friend" in entries[0].description


# --- Events -----------------------------------------------------------------------


def test_reads_return_no_events(env) -> None:
    response = env.rpc("teacher", "StudentService.get_student", env.ids.student)
    assert response.json()["events"] == []


def test_parallel_requests_receive_only_their_own_events(env) -> None:
    """Both calls are held inside publish(), so they are certainly in progress together."""
    bus = env.client.app.state.rpc_registry._services["StudentService"]._event_bus
    both_publishing = threading.Barrier(2, timeout=20)
    students = {"teacher": env.ids.student, "reception": env.ids.withdrawn}
    bodies, failures = {}, []

    def hold(_event) -> None:
        both_publishing.wait()

    def update(role: str) -> None:
        try:
            response = env.rpc(role, "StudentService.update_student", students[role], notes=role)
            bodies[role] = response.json()
        except Exception as exc:
            failures.append(exc)

    bus.register(StudentUpdated, hold)
    try:
        threads = [threading.Thread(target=update, args=(role,)) for role in students]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
    finally:
        bus.unregister(StudentUpdated, hold)

    assert failures == [] and not both_publishing.broken
    for role, student in students.items():
        assert [decode(event).student_id for event in bodies[role]["events"]] == [student]


def test_failed_call_returns_no_events(env, monkeypatch) -> None:
    """Even when the service had already published before it failed."""
    service = env.client.app.state.rpc_registry._services["StudentService"]

    def publish_then_fail(student_id: int) -> None:
        service._event_bus.publish(StudentUpdated(student_id, "HS", "Name", []))
        raise StudentValidationError("too late")

    monkeypatch.setattr(service, "archive_student", publish_then_fail)
    failed = env.rpc("manager", "StudentService.archive_student", env.ids.student)
    assert failed.status_code == 422
    assert set(failed.json()) == {"error", "request_id"}
    # Nothing is left over for the next call either.
    following = env.rpc("manager", "StudentService.get_student", env.ids.student)
    assert following.json()["events"] == []


def test_unencodable_event_does_not_hide_a_committed_write(env, caplog) -> None:
    service = env.client.app.state.rpc_registry._services["StudentService"]

    def publish_unencodable(_event) -> None:
        bus.publish(object())

    bus = service._event_bus
    bus.register(StudentUpdated, publish_unencodable)
    try:
        response = env.rpc(
            "teacher", "StudentService.update_student", env.ids.student, notes="Kept"
        )
    finally:
        bus.unregister(StudentUpdated, publish_unencodable)
    assert response.status_code == 200
    assert [type(decode(event)) for event in response.json()["events"]] == [StudentUpdated]
    assert "RPC event encoding failed" in caplog.text


# --- Domain errors ------------------------------------------------------------------

DOMAIN_ERRORS = [
    ("StudentService.create_student", lambda i: (("X",), {"student_code": "HS001"}),
     422, StudentValidationError),
    ("StudentService.update_student", lambda i: ((MISSING_ID,), {"notes": "x"}),
     404, StudentNotFoundError),
    ("StudentService.delete_student", lambda i: ((i.deleted_student,), {}),
     409, StudentAlreadyDeletedError),
    ("StudentService.restore_student", lambda i: ((i.student,), {}),
     409, StudentNotDeletedError),
    ("ClassService.create_class", lambda i: ((" ",), {}), 422, ClassValidationError),
    ("ClassService.update_class", lambda i: ((i.archived_class,), {"course": "X"}),
     409, ClassArchivedError),
    ("ClassService.archive_class", lambda i: ((i.archived_class,), {}),
     409, ClassAlreadyDeletedError),
    ("ClassService.restore_class", lambda i: ((i.class_,), {}), 409, ClassNotDeletedError),
    ("ClassService.enroll_student", lambda i: ((i.full_class, i.student), {}),
     409, ClassFullError),
    ("ClassService.enroll_student", lambda i: ((i.class_, i.student), {}),
     409, StudentAlreadyEnrolledError),
    ("ClassService.withdraw_student", lambda i: ((i.target_class, i.student), {}),
     404, ClassNotFoundError),
    ("ClassService.assign_teacher", lambda i: ((i.class_, i.teacher), {}), 422, ValueError),
    ("ClassService.mark_legacy_enrollment_legitimate",
     lambda i: ((i.class_, i.duplicate_enrollment), {"reason": " "}),
     422, EnrollmentReconciliationValidationError),
    ("EnrollmentService.enroll", lambda i: ((i.student, i.class_), {}),
     409, EnrollmentAlreadyActiveError),
    ("EnrollmentService.complete", lambda i: ((i.withdrawn_enrollment,), {}),
     409, InvalidEnrollmentTransitionError),
    ("EnrollmentService.freeze", lambda i: ((i.enrollment, 2, "Late"), {}),
     422, EnrollmentValidationError),
    ("EnrollmentTransferService.transfer",
     lambda i: ((i.enrollment, i.class_), {"reason": "Same class"}),
     422, EnrollmentTransferValidationError),
    ("SessionService.complete_scheduled_session", lambda i: ((i.session,), {}),
     422, SessionValidationError),
    ("SessionNoteService.create_note", lambda i: ((i.session, "COMPLETED", "GOOD"), {}),
     422, SessionNoteValidationError),
    ("SessionNoteService.update_note", lambda i: ((i.due_session,), {"homework": "x"}),
     404, SessionNoteNotFoundError),
    ("StudentHighlightService.create_highlight",
     lambda i: ((i.due_session, i.student, "POSITIVE", "Early"), {}), 422, ValueError),
    ("AttendanceService.save_session_attendance",
     lambda i: ((i.second_session, {i.student: {"status": "Present"}}), {}), 422, ValueError),
    ("TuitionAdjustmentService.refund",
     lambda i: ((i.enrollment, Decimal("999999999"), "CASH", TODAY),
                {"reason": "Too much", "idempotency_key": "refund-2",
                 "invoice_status": "INVOICED"}),
     422, RefundExceedsAvailableError),
    ("IncomeService.create_income",
     lambda i: ((Decimal("1000"), "Other", "CASH", CLOSED_MONTH), {"invoice_status": "INVOICED"}),
     422, IncomeValidationError),
    ("IncomeService.update_income", lambda i: ((MISSING_ID,), {"note": "x"}),
     404, IncomeNotFoundError),
    ("ExpenseService.create_expense",
     lambda i: (("Office Rent", "Rent", Decimal("1000"), "CASH", CLOSED_MONTH), {}),
     422, ExpenseValidationError),
    ("ExpenseService.delete_expense", lambda i: ((MISSING_ID,), {}), 404, ExpenseNotFoundError),
    ("WalletTransferService.create_transfer",
     lambda i: ((CLOSED_MONTH, "CASH", "BANK", Decimal("1000")), {}),
     422, WalletTransferValidationError),
    ("WalletTransferService.create_transfer",
     lambda i: ((TODAY + timedelta(days=1), "CASH", "BANK", Decimal("1000")), {}),
     422, WalletTransferValidationError),
    ("WalletTransferService.void_transfer", lambda i: ((i.wallet_transfer, " "), {}),
     422, WalletTransferValidationError),
    ("WalletTransferService.void_transfer", lambda i: ((MISSING_ID, "Wrong"), {}),
     404, WalletTransferNotFoundError),
    ("FinancialSettlementService.save_draft", lambda i: ((), {"target_date": CLOSED_MONTH}),
     422, ValueError),
    ("FinancialSettlementService.reopen",
     lambda i: ((), {"target_date": i.lesson_day, "reason": "Not closed"}), 422, ValueError),
    ("FinancePeriodService.configure", lambda i: ((1, date(2020, 1, 1)), {}), 422, ValueError),
]


@pytest.mark.parametrize(
    ("name", "case", "status", "error"), DOMAIN_ERRORS,
    ids=[f"{name}-{error.__name__}" for name, _, _, error in DOMAIN_ERRORS],
)
def test_domain_error_reaches_the_client_as_its_own_class(env, name, case, status, error) -> None:
    ids = env.ids
    with env.remote.factory.begin() as db:
        db.execute(text("UPDATE students SET student_code = 'HS001' WHERE student_code = 'HS-WD'"))
        # Capacity equals the current active enrollments.
        db.execute(text("UPDATE classes SET capacity = 1 WHERE id = :id"), {"id": ids.target_class})
    ids.full_class = ids.target_class
    before = env.remote.fingerprint()
    args, kwargs = case(ids)

    response = env.rpc("admin", name, *args, **kwargs)

    assert response.status_code == status, response.text
    raised = decode_exception(response.json()["error"])
    assert type(raised) is error
    assert str(raised)
    assert "events" not in response.json()
    assert env.remote.fingerprint() == before


# --- Invalid arguments --------------------------------------------------------------

INVALID_ARGUMENTS = [
    ("StudentService.get_student", ("abc",), {}),
    ("StudentService.get_student", (2**40,), {}),
    ("StudentService.get_student_by_code", ({"code": 1},), {}),
    ("ParentService.get_parents_for_student", ([1],), {}),
    ("StudentService.get_student_by_code", ("HS\x00",), {}),
    ("StudentService.create_student", ("New",), {"enrollment_date": "not a date"}),
    ("StudentService.create_student", ("N" * 5000,), {}),
    ("ParentService.create_parent", ("abc", "Parent"), {}),
    ("TimelineService.get_student_timeline", (1,), {"limit": -1}),
    ("TimelineService.get_student_timeline", (1, 501), {}),
    ("TimelineService.get_student_timeline", (1,), {"limit": "1000"}),
    ("StudentService.search_students_page", (), {"per_page": 501}),
    ("IncomeService.list_incomes", (), {"per_page": 501}),
    ("TuitionAdjustmentService.refund", (1, "abc", "CASH", TODAY),
     {"reason": "x", "idempotency_key": "k", "invoice_status": "INVOICED"}),
]


@pytest.mark.parametrize(
    ("name", "args", "kwargs"), INVALID_ARGUMENTS,
    ids=[f"{index}-{case[0]}" for index, case in enumerate(INVALID_ARGUMENTS)],
)
def test_invalid_argument_is_422_without_stack_trace(env, caplog, name, args, kwargs) -> None:
    response = env.rpc("admin", name, *args, **kwargs)
    assert response.status_code == 422, response.text
    assert response.json()["error"] == {"type": "INVALID_ARGUMENTS"}
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []
    assert env.remote.fingerprint() == env.remote.seeded


def test_page_size_cap_is_inclusive_and_none_stays_unlimited(env) -> None:
    timeline = "TimelineService.get_student_timeline"
    everything = env.result("admin", timeline, env.ids.student)
    assert len(everything) > 0
    for limit in (500, None):
        rows = env.result("admin", timeline, env.ids.student, limit=limit)
        assert len(rows) == len(everything)
    env.result("admin", "StudentService.search_students_page", per_page=500)


def test_permission_is_checked_before_the_arguments(env) -> None:
    response = env.rpc("finance", "TimelineService.get_student_timeline", 1, limit=501)
    assert response.status_code == 403


def test_unexpected_integrity_error_stays_a_logged_500(env, caplog) -> None:
    response = env.rpc("teacher", "ParentService.create_parent", MISSING_ID, "Orphan")
    assert response.status_code == 500
    assert response.json()["error"] == {"type": "INTERNAL_ERROR"}
    assert "RPC execution failed" in caplog.text
    assert env.remote.fingerprint() == env.remote.seeded


def test_lost_connection_stays_a_logged_500(env, caplog, monkeypatch) -> None:
    service = env.client.app.state.rpc_registry._services["StudentService"]

    def lose_connection(student_id: int):
        raise OperationalError("SELECT 1", {}, Exception("server closed the connection"))

    monkeypatch.setattr(service, "get_student", lose_connection)
    response = env.rpc("teacher", "StudentService.get_student", env.ids.student)
    assert response.status_code == 500
    assert "RPC execution failed" in caplog.text


# --- Manifest -----------------------------------------------------------------------


def _manifest(env, role: str) -> dict:
    response = env.client.get(
        "/api/v1/rpc/manifest", headers={"Authorization": f"Bearer {env.token(role)}"}
    )
    assert response.status_code == 200
    return response.json()


def test_manifest_marks_each_method_as_read_or_write(env) -> None:
    manifest = _manifest(env, "admin")
    assert list(manifest["access"]) == manifest["methods"]
    writes = {name for name, access in manifest["access"].items() if access == "write"}
    assert writes == set(WRITE_CASES)
    assert set(manifest["access"].values()) == {"read", "write"}


def test_manifest_lists_only_the_writes_of_the_role(env) -> None:
    for role in ROLES:
        access = _manifest(env, role)["access"]
        writes = {name for name, kind in access.items() if kind == "write"}
        expected = {name for name, roles in ALLOWED_ROLES.items() if role in roles}
        # Listed by the RPC policy, refused by the service's own admin-only check.
        if role != "admin" and role in STUDENT_STAFF:
            expected |= {name for name, roles in ALLOWED_ROLES.items() if roles == {"admin"}
                         and name.startswith("ClassService.")}
        # Whether the service allows it depends on the row, so everybody sees it.
        expected |= {name for name in WRITE_CASES
                     if isinstance(RPC_METHODS[name.split(".")[0]][name.split(".")[1]], ServiceEnforced)}
        assert writes == expected
