# -*- coding: utf-8 -*-
"""What the PDF report of one lesson prints, under the names the models use.

The report goes to the parents of a whole class, so in server mode the server
sends only these values.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from typing import Optional


@dataclass(frozen=True)
class ReportedSession:
    session_number: int
    title: str
    lesson_topic: Optional[str]
    scheduled_date: date
    actual_date: Optional[date]
    start_time: Optional[time]
    end_time: Optional[time]
    status: str


@dataclass(frozen=True)
class ReportedClass:
    name: str
    course: Optional[str]


@dataclass(frozen=True)
class ReportedNote:
    lesson_content: Optional[str]
    teaching_progress: Optional[str]
    class_atmosphere: Optional[str]
    remark: Optional[str]
    next_plan: Optional[str]
    homework: Optional[str]


@dataclass(frozen=True)
class HighlightedStudent:
    full_name: str


@dataclass(frozen=True)
class ReportedHighlight:
    student: Optional[HighlightedStudent]
    type: str
    title: str
    description: Optional[str]
