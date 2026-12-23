"""
ClassTimelineService - log timeline events for classes.
"""
import json
from typing import Dict, List, Optional

from sqlalchemy.orm import sessionmaker

from centermanager.models.class_timeline_event import ClassTimelineEvent, ClassTimelineEventType
from centermanager.repositories.provider import RepositoryProvider, SqlAlchemyRepositoryProvider
from centermanager.services.timeline_actor import resolve_timeline_actor


class ClassTimelineService:
    """Application service for class timeline events.

    Repository construction is delegated to the repository provider. The
    service continues to own the session/transaction lifecycle for backward
    compatibility with existing callers.
    """

    def __init__(
        self,
        session_factory: sessionmaker,
        repository_provider: Optional[RepositoryProvider] = None,
    ) -> None:
        self._session_factory = session_factory
        self._repository_provider = repository_provider or SqlAlchemyRepositoryProvider()

    def log_event(
        self,
        class_id: int,
        event_type: ClassTimelineEventType,
        title: str,
        description: Optional[str] = None,
        metadata: Optional[dict] = None,
        created_by: Optional[str] = None,
    ) -> ClassTimelineEvent:
        if isinstance(event_type, ClassTimelineEventType):
            event_type_str = event_type.value
        else:
            event_type_str = str(event_type)

        metadata_json = json.dumps(metadata) if metadata else None

        with self._session_factory() as session:
            event = ClassTimelineEvent(
                class_id=class_id,
                event_type=event_type_str,
                title=title,
                description=description,
                metadata_json=metadata_json,
                created_by=resolve_timeline_actor(created_by),
            )
            repo = self._repository_provider.class_timeline(session)
            repo.add(event)
            session.commit()
            repo.refresh(event)
            return event

    def get_class_timeline(self, class_id: int, limit: Optional[int] = None) -> List[ClassTimelineEvent]:
        with self._session_factory() as session:
            repo = self._repository_provider.class_timeline(session)
            return repo.get_by_class(class_id, limit)

    def get_timelines_for_classes(
        self, class_ids: List[int], limit: Optional[int] = None
    ) -> Dict[int, List[ClassTimelineEvent]]:
        """Newest events of every given class, at most ``limit`` for each class."""
        result: Dict[int, List[ClassTimelineEvent]] = {class_id: [] for class_id in class_ids}
        if not result:
            return result
        with self._session_factory() as session:
            repo = self._repository_provider.class_timeline(session)
            for event in repo.list_by_classes(class_ids, limit):
                result[event.class_id].append(event)
        return result
