# -*- coding: utf-8 -*-
"""
ClassTimeline repository - data access for ClassTimelineEvent.
"""
from typing import Collection, List, Optional

from sqlalchemy.orm import Session
from sqlalchemy import desc, func

from centermanager.models.class_timeline_event import ClassTimelineEvent
from centermanager.repositories.base import BaseRepository


class ClassTimelineRepository(BaseRepository[ClassTimelineEvent]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, ClassTimelineEvent)

    def get_by_class(self, class_id: int, limit: Optional[int] = None) -> List[ClassTimelineEvent]:
        query = self._session.query(ClassTimelineEvent).filter(
            ClassTimelineEvent.class_id == class_id
        ).order_by(desc(ClassTimelineEvent.created_at))
        if limit:
            query = query.limit(limit)
        return query.all()

    def list_by_classes(
        self, class_ids: Collection[int], limit: Optional[int] = None
    ) -> List[ClassTimelineEvent]:
        """Newest events of each class; ``limit`` applies to each class separately."""
        # The id only settles equal timestamps, in the order they were logged.
        newest_first = (desc(ClassTimelineEvent.created_at), ClassTimelineEvent.id)
        query = self._session.query(ClassTimelineEvent).filter(
            ClassTimelineEvent.class_id.in_(class_ids)
        )
        if limit:
            ranked = self._session.query(
                ClassTimelineEvent.id,
                func.row_number().over(
                    partition_by=ClassTimelineEvent.class_id, order_by=newest_first
                ).label("position"),
            ).filter(ClassTimelineEvent.class_id.in_(class_ids)).subquery()
            query = query.join(ranked, ranked.c.id == ClassTimelineEvent.id).filter(
                ranked.c.position <= limit
            )
        return query.order_by(ClassTimelineEvent.class_id, *newest_first).all()

    def add(self, event: ClassTimelineEvent) -> ClassTimelineEvent:
        self._session.add(event)
        return event

    def delete(self, event: ClassTimelineEvent) -> None:
        self._session.delete(event)