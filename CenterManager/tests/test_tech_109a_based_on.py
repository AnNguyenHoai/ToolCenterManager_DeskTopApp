"""TECH-109a: stating the version of a form costs a local service nothing."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import centermanager.models  # noqa: F401
from centermanager.core.based_on import RowVersion, based_on, based_on_nothing, stated_versions
from centermanager.database.base import Base
from centermanager.models.student import Student
from centermanager.services.student_service import StudentService

SRC = Path(__file__).resolve().parents[1] / "src"
READ_AT = datetime(2026, 1, 2, 3, 4, 5, 678901)


def test_a_block_states_its_rows_and_nothing_afterwards() -> None:
    draft = RowVersion("financial_settlements", 7, READ_AT)
    student = Student(id=3, updated_at=READ_AT)
    assert stated_versions() is None
    with based_on(student, None, draft):
        assert stated_versions() == [RowVersion("students", 3, READ_AT), draft]
        with based_on(None):  # the form showed that there was no row
            assert stated_versions() == []
        with based_on_nothing():
            assert stated_versions() is None
        assert len(stated_versions()) == 2
    with pytest.raises(RuntimeError), based_on(student):
        raise RuntimeError
    assert stated_versions() is None


def test_a_row_read_without_its_version_is_a_programming_error() -> None:
    with based_on(Student(id=3)), pytest.raises(ValueError, match="Student was read without"):
        stated_versions()


def test_a_local_service_is_not_affected() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    service = StudentService(
        sessionmaker(bind=engine, expire_on_commit=False), attachments_root=Path("unused")
    )
    student = service.create_student(full_name="Test Student")
    # Neither an old version nor a row without one stops a local save.
    for shown in (RowVersion("students", student.id, READ_AT), Student(id=student.id)):
        with based_on(shown):
            assert service.update_student(student.id, notes="Saved").notes == "Saved"


def test_the_module_needs_neither_qt_nor_the_client() -> None:
    code = (
        "import sys; sys.modules['PySide6'] = None; import centermanager.core.based_on; "
        "assert not [m for m in sys.modules if m.startswith(('centermanager.client', "
        "'centermanager_server', 'centermanager.ui'))]"
    )
    subprocess.run([sys.executable, "-c", code], check=True, env={**os.environ, "PYTHONPATH": str(SRC)})
