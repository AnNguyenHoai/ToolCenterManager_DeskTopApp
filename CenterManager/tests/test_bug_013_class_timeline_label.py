"""BUG-013: the class timeline names a class by its name, not by an invented code."""
from __future__ import annotations

import pytest
from sqlalchemy.orm import sessionmaker

from centermanager.database.base import Base
from centermanager.database.engine import create_engine_for_path
from centermanager.services.class_service import ClassService
from centermanager.services.class_timeline_service import ClassTimelineService


@pytest.fixture
def factory(tmp_path):
    engine = create_engine_for_path(tmp_path / "center.db")
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def test_every_new_class_is_named_without_a_code(factory) -> None:
    timeline = ClassTimelineService(factory)
    service = ClassService(factory, timeline_service=timeline)
    # A class may still be called like the old label.
    for name in ("Scratch A", "Python B", "CLS007"):
        created = service.create_class(name)
        (event,) = timeline.get_class_timeline(created.id)
        assert event.description == f"{name} was created."
        assert event.metadata_json is None


def test_an_event_stored_with_the_old_label_stays_as_it_was(factory) -> None:
    timeline = ClassTimelineService(factory)
    service = ClassService(factory, timeline_service=timeline)
    old = service.create_class("Scratch A")
    text = "Scratch A (CLS001) was created."
    timeline.log_event(old.id, "ClassCreated", "Class Created", text, {"class_code": "CLS001"})
    service.create_class("Python B")
    assert text in [event.description for event in timeline.get_class_timeline(old.id)]
