"""BUG-016: the parent form saves the address, and an emptied field stays empty."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import centermanager.models  # noqa: F401
from centermanager.database.base import Base
from centermanager.models.parent import Parent
from centermanager.models.student import Student
from centermanager.services.parent_service import ParentService
from centermanager.ui.parents.parent_dialog import ParentDialog

STORED = {
    "relation_type": "Mother", "phone": "0900000001", "email": "me@example.com",
    "occupation": "Kế toán", "address": "12 Lê Lợi", "notes": "Gọi buổi tối",
}
EMPTY = {
    "relation_type": lambda form: form.relationship_combo.setCurrentIndex(0),
    "phone": lambda form: form.phone_edit.clear(),
    "email": lambda form: form.email_edit.setText("  "),
    "occupation": lambda form: form.occupation_edit.clear(),
    "address": lambda form: form.address_edit.clear(),
    "notes": lambda form: form.notes_edit.clear(),
}


@pytest.fixture
def family(tmp_path, qtbot, monkeypatch):
    for kind in ("warning", "critical"):
        monkeypatch.setattr(QMessageBox, kind, staticmethod(
            lambda _parent, title, text, *_rest: pytest.fail(f"{title}: {text}")))
    engine = create_engine(f"sqlite:///{tmp_path / 'center.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as db:
        student = Student(student_code="HS1", full_name="Student", status="ACTIVE")
        db.add(student)
        db.flush()
        parent = Parent(student_id=student.id, name="Mẹ", **STORED)
        db.add(parent)
        db.flush()
        student_id, parent_id = student.id, parent.id
    service = ParentService(factory)

    def open_form(parent_id=None) -> ParentDialog:
        form = ParentDialog(service, student_id, parent_id)
        qtbot.addWidget(form)
        return form

    def stored(key: int) -> dict:
        with factory() as db:
            return {name: getattr(db.get(Parent, key), name) for name in STORED}

    def change(**values) -> None:
        with factory.begin() as db:
            for name, value in values.items():
                setattr(db.get(Parent, parent_id), name, value)

    def newest() -> int:
        with factory() as db:
            return db.query(Parent).order_by(Parent.id.desc()).first().id

    yield SimpleNamespace(
        parent_id=parent_id, open_form=open_form, stored=stored, change=change, newest=newest)
    engine.dispose()


def _save(form: ParentDialog) -> None:
    form.save_btn.click()
    assert form.result() == ParentDialog.DialogCode.Accepted


def test_a_new_parent_keeps_the_address(family) -> None:
    form = family.open_form()
    form.name_edit.setText("Bố")
    form.address_edit.setText(" 5 Trần Phú ")
    _save(form)
    assert family.newest() != family.parent_id
    assert family.stored(family.newest()) == {**dict.fromkeys(STORED), "address": "5 Trần Phú"}


def test_an_edited_address_is_saved(family) -> None:
    form = family.open_form(family.parent_id)
    assert form.address_edit.text() == STORED["address"]
    form.address_edit.setText("5 Trần Phú")
    _save(form)
    assert family.stored(family.parent_id) == {**STORED, "address": "5 Trần Phú"}


@pytest.mark.parametrize("field", EMPTY)
def test_an_emptied_field_is_empty_after_saving(family, field) -> None:
    form = family.open_form(family.parent_id)
    EMPTY[field](form)
    _save(form)
    assert family.stored(family.parent_id) == {**STORED, field: None}


def test_saving_without_a_change_keeps_everything(family) -> None:
    _save(family.open_form(family.parent_id))
    assert family.stored(family.parent_id) == STORED


def test_an_old_relationship_outside_the_choices_survives_another_edit(family) -> None:
    family.change(relation_type="Bác ruột")
    form = family.open_form(family.parent_id)
    assert form.relationship_combo.currentText() == "Bác ruột"
    form.phone_edit.setText("0900000002")
    _save(form)
    assert family.stored(family.parent_id) == {
        **STORED, "relation_type": "Bác ruột", "phone": "0900000002"}
