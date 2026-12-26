"""BUG-031: a field the user empties is empty after saving; one not passed keeps its value."""
from __future__ import annotations

from datetime import date, time
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox
from sqlalchemy.orm import sessionmaker

from centermanager.core.permission_guard import PermissionGuard
from centermanager.database.base import Base
from centermanager.database.engine import create_engine_for_path
from centermanager.models.assessment import Assessment
from centermanager.models.class_ import Class
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.models.user import User
from centermanager.services.assessment_service import AssessmentService
from centermanager.services.permission_service import PermissionService
from centermanager.services.session_service import SessionService
from centermanager.ui.admin_workspace.user_form_dialog import UserFormDialog
from centermanager.ui.assessment.assessment_dialog import AssessmentDialog
from centermanager.ui.session.session_dialog import SessionDialog

DAY = date(2026, 12, 5)
STORED = {
    Session: {"lesson_topic": "Loops", "note": "Bring the robot"},
    Assessment: {"teacher_comment": "Very good"},
    User: {"email": "a@example.com", "phone": "0900000001"},
}
# The box of each field in its form.
FIELDS = {
    "lesson_topic": (Session, "topic_edit"),
    "note": (Session, "note_edit"),
    "teacher_comment": (Assessment, "comment_edit"),
    "email": (User, "email_edit"),
    "phone": (User, "phone_edit"),
}


@pytest.fixture
def center(tmp_path, qtbot, monkeypatch):
    monkeypatch.setattr(PermissionGuard, "require", lambda self, name, user=None: None)
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *_args: None))
    for kind in ("warning", "critical"):
        monkeypatch.setattr(QMessageBox, kind, staticmethod(
            lambda _parent, title, text, *_rest: pytest.fail(f"{title}: {text}")))
    engine = create_engine_for_path(tmp_path / "center.db")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as db:
        student = Student(student_code="HS1", full_name="Student", status="ACTIVE")
        class_ = Class(name="Python", status="ACTIVE")
        role = Role(name="reception", display_name="Reception")
        db.add_all([student, class_, role])
        db.flush()
        rows = {
            Session: Session(
                class_id=class_.id, session_number=1, title="Lesson", scheduled_date=DAY,
                actual_date=DAY, start_time=time(8), end_time=time(10), status="Scheduled",
                **STORED[Session]),
            Assessment: Assessment(
                student_id=student.id, assessment_date=DAY, assessment_type="Weekly",
                overall_score=4, strengths="S", improvements="I", next_goal="G",
                **STORED[Assessment]),
            User: User(username="an", password_hash="x", full_name="An", role_id=role.id,
                       is_active=True, **STORED[User]),
        }
        db.add_all(rows.values())
        db.flush()
        ids = {model: row.id for model, row in rows.items()}
        student_id, class_id = student.id, class_.id
    services = {
        Session: SessionService(factory), Assessment: AssessmentService(factory),
        User: PermissionService(factory),
    }
    forms = {
        Session: lambda: SessionDialog(services[Session], class_id, ids[Session]),
        Assessment: lambda: AssessmentDialog(services[Assessment], student_id, ids[Assessment]),
        User: lambda: UserFormDialog(services[User], ids[User]),
    }

    def open_form(model):
        form = forms[model]()
        qtbot.addWidget(form)
        return form

    def stored(model) -> dict:
        with factory() as db:
            return {name: getattr(db.get(model, ids[model]), name) for name in STORED[model]}

    def update(model, **values) -> None:
        method = {Session: "update_session", Assessment: "update_assessment", User: "update_user"}
        getattr(services[model], method[model])(ids[model], **values)

    yield SimpleNamespace(open_form=open_form, stored=stored, update=update)
    engine.dispose()


@pytest.mark.parametrize("text", ["", "  "])
@pytest.mark.parametrize("field", FIELDS)
def test_a_field_emptied_in_the_form_is_empty_after_saving(center, field, text) -> None:
    model, box = FIELDS[field]
    form = center.open_form(model)
    edit = getattr(form, box)
    (edit.setPlainText if hasattr(edit, "setPlainText") else edit.setText)(text)
    form.save_btn.click()
    assert form.result() == form.DialogCode.Accepted
    assert center.stored(model) == {**STORED[model], field: None}


@pytest.mark.parametrize("model", STORED, ids=lambda model: model.__name__)
def test_saving_the_form_without_a_change_keeps_everything(center, model) -> None:
    form = center.open_form(model)
    form.save_btn.click()
    assert center.stored(model) == STORED[model]


@pytest.mark.parametrize(("model", "other"), [
    (Session, {"title": "Renamed"}), (Session, {"status": "Completed"}),
    (Assessment, {"overall_score": 2}), (User, {"full_name": "Renamed"}),
])
def test_a_field_that_is_not_passed_keeps_its_value(center, model, other) -> None:
    center.update(model, **other)
    assert center.stored(model) == STORED[model]
