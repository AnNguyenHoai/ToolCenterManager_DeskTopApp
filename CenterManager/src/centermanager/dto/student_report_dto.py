# -*- coding: utf-8 -*-
"""What the student PDF report prints, and nothing else.

The desktop app builds these values itself; in server mode the server sends them,
so they hold only what the reader of the report may see.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional


@dataclass(frozen=True)
class ReportStudent:
    student_code: str
    full_name: str
    gender: Optional[str]
    date_of_birth: Optional[date]
    status: Optional[str]
    enrollment_date: Optional[date]
    profile_image_path: Optional[str]
    id: int


@dataclass(frozen=True)
class ReportParent:
    name: Optional[str]
    relationship: str
    phone: Optional[str]
    email: Optional[str]
    is_primary_contact: bool


@dataclass(frozen=True)
class ReportClass:
    name: str
    teacher: str


@dataclass(frozen=True)
class ReportEnrollment:
    class_name: str
    course: str
    start_date: Optional[date]
    end_date: Optional[date]
    status: Optional[str]


@dataclass(frozen=True)
class ReportAssessment:
    assessment_date: Optional[date]
    assessment_type: Optional[str]
    overall_score: Optional[int]
    strengths: Optional[str]
    improvements: Optional[str]
    next_goal: Optional[str]
    teacher_comment: Optional[str]


@dataclass(frozen=True)
class ReportAttendance:
    session_date: Optional[date]
    session_title: str
    status: str
    teacher: str
    note: str


@dataclass(frozen=True)
class ReportNote:
    note_type: str
    created_at: datetime
    content: str


@dataclass(frozen=True)
class ReportTuition:
    expected: Decimal
    paid: Decimal
    outstanding: Decimal
    last_payment_date: Optional[date]
    last_payment_method: Optional[str]


@dataclass(frozen=True)
class StudentReportData:
    student: ReportStudent
    parents: List[ReportParent]
    current_class: Optional[ReportClass]
    active_enrollments: List[ReportEnrollment]
    completed_enrollments: List[ReportEnrollment]
    withdrawn_enrollments: List[ReportEnrollment]
    latest_assessment: Optional[ReportAssessment]
    total_sessions: int
    present_count: int
    latest_attendances: List[ReportAttendance]
    latest_notes: List[ReportNote]
    # None leaves the whole section out: its reader has no finance.view (D-016).
    tuition: Optional[ReportTuition]

    @property
    def attendance_rate(self) -> float:
        return self.present_count / self.total_sessions * 100 if self.total_sessions else 0.0
