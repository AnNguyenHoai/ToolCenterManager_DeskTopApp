from typing import List, Optional, Tuple
from sqlalchemy import or_
from sqlalchemy.orm import Session
from centermanager.models.audit_log import AuditLog
from centermanager.repositories.base import BaseRepository


class AuditLogRepository(BaseRepository[AuditLog]):
    def __init__(self, session: Session):
        super().__init__(session, AuditLog)

    def search(
        self,
        actor_id: Optional[int] = None,
        action: Optional[str] = None,
        module: Optional[str] = None,
        result: Optional[str] = None,
        limit: int = 500,
    ) -> List[AuditLog]:
        q = self._session.query(AuditLog)
        if actor_id is not None:
            q = q.filter(AuditLog.actor_id == actor_id)
        if action:
            q = q.filter(AuditLog.action == action)
        if module:
            q = q.filter(AuditLog.module == module)
        if result:
            q = q.filter(AuditLog.result == result)
        return q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).all()

    def search_page(
        self,
        *,
        search_text: Optional[str],
        module: Optional[str],
        result: Optional[str],
        page: int,
        per_page: int,
    ) -> Tuple[List[AuditLog], int]:
        """One page, newest first, and the number of all matching rows."""
        q = self._session.query(AuditLog)
        if module:
            q = q.filter(AuditLog.module == module)
        if result:
            q = q.filter(AuditLog.result == result)
        if search_text:
            # The columns the Audit Log screen searches.
            q = q.filter(or_(*(
                column.icontains(search_text, autoescape=True)
                for column in (
                    AuditLog.actor_name, AuditLog.action, AuditLog.module,
                    AuditLog.target_name, AuditLog.details, AuditLog.target_id,
                )
            )))
        rows = (
            q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .offset((page - 1) * per_page).limit(per_page).all()
        )
        return rows, q.count()

    def has_entry(self, action: str, target_type: str, target_id: int) -> bool:
        """Whether ``action`` was recorded for the target."""
        return self._session.query(AuditLog.id).filter(
            AuditLog.action == action,
            AuditLog.target_type == target_type,
            AuditLog.target_id == str(target_id),
        ).first() is not None

    def persist(self, log: AuditLog) -> AuditLog:
        """Persist an audit row within the caller-owned transaction."""
        self.add(log)
        self.flush()
        self.refresh(log)
        return log
