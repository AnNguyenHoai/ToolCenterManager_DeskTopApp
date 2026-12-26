# -*- coding: utf-8 -*-
"""The parts of the center's data that a change is reported for (D-018)."""
from __future__ import annotations

from enum import Enum


class DataArea(str, Enum):
    """What was changed, never by whom or which row."""

    STUDENTS = "students"  # with parents, assessments, notes and the student history
    CLASSES = "classes"  # with the class history
    ENROLLMENTS = "enrollments"  # with freezes and transfers
    SESSIONS = "sessions"  # with attendance, session notes and highlights
    FINANCE = "finance"  # income, expenses, wallet transfers, tuition adjustments, periods, settlements
    TEACHERS = "teachers"  # with their class assignments and history
    EMPLOYEES = "employees"  # with schedules, registrations and working time
    ADMINISTRATION = "administration"  # accounts, roles and the center's settings


__all__ = ["DataArea"]
