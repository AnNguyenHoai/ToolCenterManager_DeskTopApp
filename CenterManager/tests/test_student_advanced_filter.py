"""BUG-008: the advanced Student filter agrees with the server-side list search."""
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import centermanager.models  # noqa: F401
from centermanager.database.base import Base
from centermanager.dto.student_filter_dto import StudentFilter
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.student import Student
from centermanager.services.student_filter_service import StudentFilterService
from centermanager.services.student_service import StudentService


@pytest.fixture
def factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'filter.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as db:
        first, second = Class(name="CLS001", status="ACTIVE"), Class(name="CLS002", status="ACTIVE")
        students = {
            code: Student(student_code=code, full_name=code, status="ACTIVE")
            for code in ("ONE", "TWO-CLASSES", "WITHDRAWN", "NEVER", "RECONCILED")
        }
        db.add_all([first, second, *students.values()])
        db.flush()

        def enroll(code: str, class_: Class, status: str, **extra) -> Enrollment:
            row = Enrollment(
                student_id=students[code].id, class_id=class_.id, class_name=class_.name,
                status=status, start_date=date(2026, 1, 1), **extra,
            )
            db.add(row)
            db.flush()
            return row

        kept = enroll("ONE", first, "ACTIVE")
        enroll("TWO-CLASSES", first, "ACTIVE")
        enroll("TWO-CLASSES", second, "ACTIVE")
        enroll("WITHDRAWN", first, "WITHDRAWN")
        enroll("RECONCILED", first, "ACTIVE", reconciled_into_enrollment_id=kept.id)
    yield factory
    engine.dispose()


@pytest.mark.parametrize(("enrollment_status", "expected"), [
    ("enrolled", ["ONE", "TWO-CLASSES"]),
    ("not_enrolled", ["NEVER", "RECONCILED", "WITHDRAWN"]),
    (None, ["NEVER", "ONE", "RECONCILED", "TWO-CLASSES", "WITHDRAWN"]),
])
def test_enrollment_filter_matches_the_student_list(factory, enrollment_status, expected) -> None:
    filtered = StudentFilterService(factory).filter_students(
        StudentFilter(enrollment_status=enrollment_status)
    )
    service = StudentService(factory, attachments_root=Path("unused"))
    page, total = service.search_students_page(enrollment_status=enrollment_status)

    assert sorted(row.student_code for row in filtered) == expected
    assert ([row.student_code for row in page], total) == (expected, len(expected))


def test_enrolled_filter_combines_with_the_class_filter(factory) -> None:
    rows = StudentFilterService(factory).filter_students(
        StudentFilter(enrollment_status="enrolled", class_name="CLS002")
    )
    assert [row.student_code for row in rows] == ["TWO-CLASSES"]
