# -*- coding: utf-8 -*-
from typing import Collection, Dict, List, Optional, Tuple
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import desc, func

from centermanager.models.attendance import Attendance
from centermanager.models.session import Session  # Import Session để dùng trong joinedload
from centermanager.repositories.allocation_lock import AllocationLock, lock_allocation
from centermanager.repositories.base import BaseRepository


class AttendanceRepository(BaseRepository[Attendance]):
    def __init__(self, session: Session):
        super().__init__(session, Attendance)

    def lock_sheet(self, session_id: int) -> None:
        """Hold the right to save this session's sheet until this transaction ends."""
        lock_allocation(self._session, AllocationLock.ATTENDANCE_SHEET, session_id)

    def list_for_session_ids(self, session_ids: list[int]) -> List[Attendance]:
        if not session_ids:
            return []
        return self._session.query(Attendance).filter(
            Attendance.session_id.in_(session_ids)
        ).all()

    def list_statuses(self, student_ids: Collection[int]) -> List[Tuple[int, int, str]]:
        """Student, session and status of every record of these students, without rows."""
        return [tuple(row) for row in self._session.query(
            Attendance.student_id, Attendance.session_id, Attendance.status
        ).filter(Attendance.student_id.in_(student_ids))]

    def get_by_session(self, session_id: int) -> List[Attendance]:
        return (
            self._session.query(Attendance)
            .options(
                joinedload(Attendance.session).joinedload(Session.class_)
            )
            .filter(Attendance.session_id == session_id)
            .order_by(Attendance.student_id)
            .all()
        )

    def get_by_student(self, student_id: int) -> List[Attendance]:
        return (
            self._session.query(Attendance)
            .options(
                joinedload(Attendance.session).joinedload(Session.class_)
            )
            .filter(Attendance.student_id == student_id)
            .order_by(desc(Attendance.created_at))
            .all()
        )

    def get_by_session_and_student(self, session_id: int, student_id: int) -> Optional[Attendance]:
        return (
            self._session.query(Attendance)
            .options(
                joinedload(Attendance.session).joinedload(Session.class_)
            )
            .filter(
                Attendance.session_id == session_id,
                Attendance.student_id == student_id
            )
            .first()
        )

    def get_summary_by_session(self, session_id: int) -> Dict[str, int]:
        results = (
            self._session.query(Attendance.status, func.count(Attendance.id))
            .filter(Attendance.session_id == session_id)
            .group_by(Attendance.status)
            .all()
        )
        summary = {status: 0 for status in ["Present", "Late", "Absent", "Excused"]}
        for status, count in results:
            summary[status] = count
        return summary

    def add(self, attendance: Attendance) -> Attendance:
        self._session.add(attendance)
        return attendance

    def delete(self, attendance: Attendance) -> None:
        self._session.delete(attendance)