# -*- coding: utf-8 -*-
"""
Session model - a teaching session.
Now unified with start_time, end_time, note.
"""
from __future__ import annotations

from datetime import date, time
from enum import Enum
from typing import Optional, List, TYPE_CHECKING

from sqlalchemy import String, Date, Integer, ForeignKey, Time, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from centermanager.database.base import Base
from centermanager.models.mixins import TimestampMixin
from centermanager.models.attendance import Attendance

if TYPE_CHECKING:
    from centermanager.models.class_ import Class
    from centermanager.models.session_note import SessionNote
    from centermanager.models.student_highlight import StudentHighlight


class SessionStatus(str, Enum):
    SCHEDULED = "Scheduled"
    COMPLETED = "Completed"
    CANCELLED = "Cancelled"
    POSTPONED = "Postponed"

    @classmethod
    def choices(cls):
        return [e.value for e in cls]


# Nothing was taught before this day; an earlier date is a slip or an old default.
EARLIEST_ACTUAL_DATE = date(2020, 1, 1)


def session_effective_date(session) -> Optional[date]:
    """The day a session counts for: tuition, attendance, reports, restore (BUG-039).

    Only a taught session has an actual date. Whatever ``actual_date`` holds before
    that means nothing, so the schedule decides.
    """
    scheduled = getattr(session, "scheduled_date", None)
    if getattr(session, "status", None) != SessionStatus.COMPLETED.value:
        return scheduled
    return getattr(session, "actual_date", None) or scheduled


def session_title(session) -> str:
    """The title to show; an older session may have only a lesson topic (FEAT-021)."""
    return (session.title or "").strip() or (getattr(session, "lesson_topic", None) or "").strip()


class Session(Base, TimestampMixin):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"), nullable=False)

    session_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    lesson_topic: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    scheduled_date: Mapped[date] = mapped_column(Date, nullable=False)
    actual_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)

    # New fields from LessonSession
    start_time: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    end_time: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)   # legacy note field

    status: Mapped[str] = mapped_column(String(20), nullable=False, default=SessionStatus.SCHEDULED.value)
    teacher_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # Relationships
    class_: Mapped[Class] = relationship("Class", back_populates="sessions")
    
    # Đổi tên relationship để tránh xung đột với cột 'note'
    session_note: Mapped[Optional[SessionNote]] = relationship(
        "SessionNote",
        back_populates="session",
        uselist=False,
        cascade="all, delete-orphan"
    )
    highlights: Mapped[List[StudentHighlight]] = relationship(
        "StudentHighlight",
        back_populates="session",
        cascade="all, delete-orphan"
    )
    attendances: Mapped[List[Attendance]] = relationship(
        "Attendance",
        back_populates="session",
        cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint('class_id', 'session_number', name='uq_session_number_per_class'),
    )

    def __repr__(self) -> str:
        return f"<Session(id={self.id}, class_id={self.class_id}, number={self.session_number})>"