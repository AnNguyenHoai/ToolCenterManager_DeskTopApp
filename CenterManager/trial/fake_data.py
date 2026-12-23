"""Fill the empty trial database with invented people. Runs in the server container.

A database that already has users is left as it is.
"""

from __future__ import annotations

import os
import sys
from datetime import date, time, timedelta
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session as Database

import centermanager.models  # noqa: F401 - registers every table
from centermanager.database.seed import seed_roles_and_permissions
from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.income import Income
from centermanager.models.parent import Parent
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.models.teacher import Teacher
from centermanager.models.teacher_assignment import TeacherAssignment
from centermanager.models.user import User
from centermanager.security.password import hash_password

USERS = {
    "quanly": ("manager", "Quản lý (thử)"),
    "giaovien": ("teacher", "Giáo viên (thử)"),
    "letan": ("reception", "Lễ tân (thử)"),
}
CLASSES = (
    ("Lớp thử Scratch", "Scratch", 1_200_000),
    ("Lớp thử Python", "Python", 1_800_000),
    ("Lớp thử Robotics", "Robotics", 2_400_000),
)
STUDENTS_PER_CLASS = 8
PLANNED, TAUGHT = 12, 4


def add_roles(db: Database, password_hash: str) -> None:
    # The seed gives this user the admin role, and adds no default password.
    if db.scalar(select(User.id).where(User.username == "admin")) is None:
        db.add(User(username="admin", password_hash=password_hash, full_name="Quản trị (thử)",
                    is_active=True, force_password_change=False))
        db.flush()
    seed_roles_and_permissions(db)


def add_users(db: Database, password_hash: str) -> None:
    roles = dict(db.execute(select(Role.name, Role.id)).all())
    for username, (role, full_name) in USERS.items():
        db.add(User(username=username, password_hash=password_hash, full_name=full_name,
                    role_id=roles[role], is_active=True, force_password_change=False))


def add_center(db: Database, today: date) -> None:
    db.add(FinancePeriod(duration_months=1, status="ACTIVE", effective_from=date(2020, 1, 1)))
    teacher = Teacher(teacher_code="GV001", full_name="Giáo Viên Thử", status="ACTIVE")
    db.add(teacher)
    db.flush()
    first_day = today - timedelta(days=7 * TAUGHT)
    number = 0
    for name, course, fee in CLASSES:
        class_ = Class(
            name=name, course=course, capacity=12, status="ACTIVE", course_fee=fee,
            planned_sessions=PLANNED, sessions_per_week=1, duration_months=3,
            start_date=first_day,
        )
        db.add(class_)
        db.flush()
        db.add(TeacherAssignment(teacher_id=teacher.id, class_id=class_.id))
        lessons = [
            Session(
                class_id=class_.id, session_number=index + 1, title=f"Buổi {index + 1}",
                scheduled_date=first_day + timedelta(days=7 * index),
                actual_date=first_day + timedelta(days=7 * index) if index < TAUGHT else None,
                start_time=time(18, 0), end_time=time(19, 30),
                status="Completed" if index < TAUGHT else "Scheduled",
            )
            for index in range(TAUGHT + 2)
        ]
        db.add_all(lessons)
        db.flush()
        unit_fee = Decimal(fee) / PLANNED
        for _ in range(STUDENTS_PER_CLASS):
            number += 1
            student = Student(
                student_code=f"HS{number:03d}", full_name=f"Học Sinh Thử {number:02d}",
                status="ACTIVE", enrollment_date=first_day,
                date_of_birth=date(today.year - 8 - number % 6, number % 12 + 1, number),
            )
            db.add(student)
            db.flush()
            enrollment = Enrollment(
                student_id=student.id, class_id=class_.id, class_name=name, course_name=course,
                status="ACTIVE", start_date=first_day, agreed_course_fee=Decimal(fee),
                unit_fee=unit_fee, planned_sessions=PLANNED,
                enrolled_from_session=1, enrolled_until_session=PLANNED,
            )
            db.add(enrollment)
            db.flush()
            db.add(Parent(
                student_id=student.id, name=f"Phụ Huynh Thử {number:02d}", relation_type="Mother",
                phone=f"09000000{number:02d}", is_primary_contact=True,
            ))
            db.add_all(
                Attendance(
                    session_id=lesson.id, student_id=student.id,
                    status="Absent" if (number + index) % 7 == 0 else "Present",
                )
                for index, lesson in enumerate(lessons[:TAUGHT])
            )
            if number % 3:
                db.add(Income(
                    student_id=student.id, class_id=class_.id, enrollment_id=enrollment.id,
                    amount=Decimal(fee), income_type="Tuition", payment_method="CASH",
                    payment_date=first_day, received_by="Lễ tân (thử)", status="ACTIVE",
                ))


def main() -> int:
    password = os.environ["TRIAL_USER_PASSWORD"]
    engine = create_engine(os.environ["CM_SERVER_DATABASE_URL"])
    try:
        with Database(engine) as db:
            if db.scalar(select(User.id).where(User.username != "admin").limit(1)) is not None:
                print("Dữ liệu đã có sẵn, giữ nguyên.")
                return 0
            password_hash = hash_password(password)
            add_roles(db, password_hash)
            add_center(db, date.today())
            add_users(db, password_hash)
            db.commit()
    finally:
        engine.dispose()
    print(f"Đã tạo {len(CLASSES)} lớp và {len(CLASSES) * STUDENTS_PER_CLASS} học sinh giả.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
