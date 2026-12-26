"""Session repository - data access for Session entity."""
from datetime import date
from typing import Collection, List, Optional
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import asc, desc, func, or_
from centermanager.models.class_ import Class
from centermanager.models.session import EARLIEST_ACTUAL_DATE, Session, SessionStatus
from centermanager.repositories.allocation_lock import AllocationLock, lock_allocation
from centermanager.repositories.base import BaseRepository


class SessionRepository(BaseRepository[Session]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, Session)

    def list_monthly_for_attendance(self, start: date, end: date, class_id: Optional[int] = None) -> List[Session]:
        query = self._session.query(Session).options(joinedload(Session.class_)).filter(
            Session.scheduled_date >= start,
            Session.scheduled_date <= end,
        )
        if class_id is not None:
            query = query.filter(Session.class_id == class_id)
        return query.order_by(Session.scheduled_date, Session.class_id, Session.session_number).all()

    def get_by_class(self, class_id: int) -> List[Session]:
        return self._session.query(Session).filter(Session.class_id == class_id).order_by(asc(Session.session_number)).all()

    def list_by_classes(self, class_ids: Collection[int]) -> List[Session]:
        return self._session.query(Session).filter(
            Session.class_id.in_(class_ids)
        ).order_by(Session.class_id, desc(Session.session_number)).all()

    def get_by_class_ordered_desc(self, class_id: int) -> List[Session]:
        return self._session.query(Session).filter(Session.class_id == class_id).order_by(desc(Session.session_number)).all()

    def get_by_id(self, session_id: int) -> Optional[Session]:
        return self._session.get(Session, session_id)

    def get_class_id(self, session_id: int) -> Optional[int]:
        """The class of a session, without loading a row that may change before a lock."""
        return self._session.query(Session.class_id).filter(Session.id == session_id).scalar()

    def lock_session_numbers(self, class_id: int) -> None:
        """Hold the right to number sessions of this class until this transaction ends."""
        lock_allocation(self._session, AllocationLock.SESSION_NUMBER, class_id)

    def get_latest_session_number(self, class_id: int) -> Optional[int]:
        result = self._session.query(Session.session_number).filter(Session.class_id == class_id).order_by(desc(Session.session_number)).first()
        return result[0] if result else None

    def get_sessions_by_date(self, class_id: int, date: date) -> List[Session]:
        return self._session.query(Session).filter(Session.class_id == class_id, Session.scheduled_date == date).all()

    def count_by_status(self, status: str) -> int:
        """Count sessions with a given lifecycle status."""
        return self._session.query(Session).filter(Session.status == status).count()

    def _suspect_actual_date_query(self):
        """Completed sessions whose actual date looks made up (BUG-039)."""
        if self._session.get_bind().dialect.name == "sqlite":
            days = func.julianday(Session.actual_date) - func.julianday(Session.scheduled_date)
        else:
            days = Session.actual_date - Session.scheduled_date
        return self._session.query(
            Session.id.label("session_id"),
            Session.class_id.label("class_id"),
            Class.name.label("class_name"),
            Session.session_number.label("session_number"),
            Session.scheduled_date.label("scheduled_date"),
            Session.actual_date.label("actual_date"),
        ).join(Class, Class.id == Session.class_id).filter(
            Session.status == SessionStatus.COMPLETED.value,
            Session.actual_date.is_not(None),
            or_(Session.actual_date < EARLIEST_ACTUAL_DATE, days > 7, days < -7),
        )

    def count_suspect_actual_dates(self) -> int:
        return self._suspect_actual_date_query().count()

    def list_suspect_actual_dates(self, *, offset: int, limit: int):
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid diagnostics page bounds.")
        return (
            self._suspect_actual_date_query()
            .order_by(Session.id).offset(offset).limit(limit).all()
        )

    def add(self, session: Session) -> Session:
        self._session.add(session)
        return session

    def delete(self, session: Session) -> None:
        self._session.delete(session)
