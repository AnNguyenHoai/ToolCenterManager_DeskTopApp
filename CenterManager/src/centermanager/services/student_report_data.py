# -*- coding: utf-8 -*-
"""Collects what the student PDF report prints. Needs no PDF library."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import List, Optional

from centermanager.core.clock import get_clock
from centermanager.core.current_user import get_current_user
from centermanager.dto.outstanding_dto import TuitionStatementLine
from centermanager.dto.student_report_dto import (
    ReportAssessment,
    ReportAttendance,
    ReportClass,
    ReportEnrollment,
    ReportNote,
    ReportParent,
    ReportStudent,
    ReportTuition,
    ReportTuitionLine,
    StudentReportData,
)
from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.income import Income
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.services.permission_service import PermissionDeniedError

_LATEST = 5
_PAYMENTS_AT_ONCE = 50


class StudentReportDataService:
    def __init__(
        self,
        student_service,
        parent_service,
        attendance_service,
        session_service,
        student_note_service,
        outstanding_service,
        income_service,
    ) -> None:
        self._student_service = student_service
        self._parent_service = parent_service
        self._attendance_service = attendance_service
        self._session_service = session_service
        self._student_note_service = student_note_service
        self._outstanding_service = outstanding_service
        self._income_service = income_service

    def get_student_report_data(self, student_id: int) -> StudentReportData:
        student = self._student_service.get_student_with_relations(student_id)
        parents = self._parent_service.get_parents_for_student(student_id)
        attendances = self._attendances(student_id)
        notes = self._student_note_service.get_notes_for_student(student_id)
        enrollments = student.enrollments
        classes = [e.class_ for e in enrollments if e.status == "ACTIVE" and e.class_]
        assessments = getattr(student, "assessments", None)
        latest_assessment = max(
            assessments, key=lambda item: item.assessment_date or date.min
        ) if assessments else None
        latest_attendances = sorted(
            attendances,
            key=lambda item: item.session.scheduled_date if item.session else date.min,
            reverse=True,
        )[:_LATEST]
        latest_notes = sorted(notes, key=lambda item: item.created_at, reverse=True)[:_LATEST]
        return StudentReportData(
            student=ReportStudent(
                id=student.id,
                student_code=student.student_code,
                full_name=student.full_name,
                gender=student.gender,
                date_of_birth=student.date_of_birth,
                status=student.status,
                enrollment_date=student.enrollment_date,
                profile_image_path=student.profile_image_path,
            ),
            parents=[
                ReportParent(
                    name=parent.name,
                    relationship=parent.relation_type or "",
                    phone=parent.phone,
                    email=parent.email,
                    is_primary_contact=bool(parent.is_primary_contact),
                )
                for parent in parents
            ],
            current_class=(
                ReportClass(classes[0].name, _teachers(classes[0])) if classes else None
            ),
            active_enrollments=_with_status(enrollments, "ACTIVE"),
            completed_enrollments=_with_status(enrollments, "COMPLETED"),
            withdrawn_enrollments=_with_status(enrollments, "WITHDRAWN"),
            latest_assessment=ReportAssessment(
                assessment_date=latest_assessment.assessment_date,
                assessment_type=latest_assessment.assessment_type,
                overall_score=latest_assessment.overall_score,
                strengths=latest_assessment.strengths,
                improvements=(
                    latest_assessment.improvements or latest_assessment.areas_for_improvement
                ),
                next_goal=latest_assessment.next_goal,
                teacher_comment=latest_assessment.teacher_comment or latest_assessment.comments,
            ) if latest_assessment else None,
            total_sessions=sum(len(self._sessions_of_class(cls.id)) for cls in classes),
            present_count=sum(1 for item in attendances if item.status == "Present"),
            latest_attendances=[_attendance(item) for item in latest_attendances],
            latest_notes=[
                ReportNote(note.note_type, note.created_at, note.content) for note in latest_notes
            ],
            tuition=self._tuition(student),
        )

    def _attendances(self, student_id: int) -> List[Attendance]:
        return self._attendance_service.get_attendance_for_student(student_id)

    def _sessions_of_class(self, class_id: int) -> List[Session]:
        return self._session_service.get_sessions_for_class(class_id)

    def _tuition(self, student: Student) -> Optional[ReportTuition]:
        try:
            statement = self._outstanding_service.get_student_statement(student.id)
            last_payment = self._last_payment(student.id)
        except PermissionDeniedError:
            if get_current_user() is None:
                raise
            return None  # without finance.view the section is left out (D-016)
        contracts = {item.id: item for item in student.enrollments}
        lines = [_tuition_line(item, contracts[item.balance.enrollment_id]) for item in statement]
        return ReportTuition(
            lines=lines,
            total_owed=sum((line.owed or Decimal(0) for line in lines), Decimal(0)),
            total_prepaid=sum((line.prepaid or Decimal(0) for line in lines), Decimal(0)),
            last_payment_date=last_payment.payment_date if last_payment else None,
            last_payment_method=last_payment.payment_method if last_payment else None,
        )

    def _last_payment(self, student_id: int) -> Optional[Income]:
        """The latest tuition received that still counts; a refund is not one."""
        page = 1
        while True:
            incomes, total = self._income_service.list_incomes(
                student_id=student_id, income_type="Tuition", status=Income.STATUS_ACTIVE,
                date_to=get_clock().today(), sort_by="payment_date", ascending=False,
                page=page, per_page=_PAYMENTS_AT_ONCE,
            )
            for income in incomes:
                if income.amount > 0:
                    return income
            if page * _PAYMENTS_AT_ONCE >= total:
                return None
            page += 1


def _tuition_line(item: TuitionStatementLine, enrollment: Enrollment) -> ReportTuitionLine:
    balance = item.balance
    known = balance.tuition_configured
    return ReportTuitionLine(
        class_name=balance.class_name,
        start_date=enrollment.start_date,
        status=enrollment.status,
        accrued=balance.expected_tuition if known else None,
        money=item.money,
        discount=item.discount,
        refunded=item.refunded,
        transferred=item.transferred,
        owed=Decimal(balance.debt_amount) if known else None,
        prepaid=Decimal(balance.prepaid_amount) if known else None,
    )


def _teachers(cls: Class) -> str:
    return ", ".join(teacher.full_name for teacher in cls.teachers or [])


def _with_status(enrollments: List[Enrollment], status: str) -> List[ReportEnrollment]:
    return [
        ReportEnrollment(
            class_name=item.class_.name if item.class_ else "",
            course=(item.class_.course or "") if item.class_ else "",
            start_date=item.start_date,
            end_date=item.end_date,
            status=item.status,
        )
        for item in enrollments if item.status == status
    ]


def _attendance(item: Attendance) -> ReportAttendance:
    lesson = item.session
    return ReportAttendance(
        session_date=lesson.scheduled_date if lesson else None,
        session_title=lesson.title if lesson else "",
        status=item.status,
        teacher=_teachers(lesson.class_) if lesson and lesson.class_ else "",
        note=item.teacher_note or "",
    )


__all__ = ["StudentReportDataService"]
