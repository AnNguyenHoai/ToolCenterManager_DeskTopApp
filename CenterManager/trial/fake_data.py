"""Fill the trial database with invented people and money. Runs in the server container.

A database that is already filled keeps everything that was entered in it. One
from an older version gets only what that version lacks: the accountant and the
bookkeeping, the employees and their schedules, the documents and vouchers.
"""

from __future__ import annotations

import hashlib
import os
import struct
import sys
import uuid
import zlib
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session as Database

import centermanager.models  # noqa: F401 - registers every table
from centermanager.core.invoice import INVOICED, NOT_INVOICED
from centermanager.database.seed import seed_roles_and_permissions
from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.document import Document
from centermanager.models.employee import Employee
from centermanager.models.employee_document import EmployeeDocument
from centermanager.models.employee_schedule import (
    EmployeeScheduleAssignment,
    EmployeeScheduleRule,
    EmployeeScheduleWeek,
)
from centermanager.models.employee_work_registration import (
    EmployeeWorkRegistration,
    EmployeeWorkRegistrationBlock,
)
from centermanager.models.employee_work_registration_period import EmployeeWorkRegistrationPeriod
from centermanager.models.employee_working_time import EmployeeWorkingTimeEntry
from centermanager.models.enrollment import Enrollment
from centermanager.models.expense import Expense
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.models.income import Income
from centermanager.models.parent import Parent
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.models.teacher import Teacher
from centermanager.models.teacher_assignment import TeacherAssignment
from centermanager.models.teacher_document import TeacherDocument
from centermanager.models.user import User
from centermanager.models.wallet_transfer import WalletTransfer
from centermanager.security.password import hash_password

USERS = {
    "quanly": ("manager", "Quản lý (thử)"),
    "giaovien": ("teacher", "Giáo viên (thử)"),
    "letan": ("reception", "Lễ tân (thử)"),
    "ketoan": ("finance", "Kế toán (thử)"),
}
# Account (None: works here without one), name, department, position, first and last hour.
EMPLOYEES = (
    ("quanly", "Quản lý (thử)", "Văn phòng", "Quản lý", 8, 17),
    ("letan", "Lễ tân (thử)", "Văn phòng", "Lễ tân", 8, 16),
    ("giaovien", "Giáo viên (thử)", "Giảng dạy", "Giáo viên", 14, 20),
    (None, "Trợ Giảng Thử", "Giảng dạy", "Trợ giảng", 16, 20),
)
WORK_DAYS = (0, 2, 4)  # Monday, Wednesday, Friday
CLASSES = (
    ("Lớp thử Scratch", "Scratch", 1_200_000),
    ("Lớp thử Python", "Python", 1_800_000),
    ("Lớp thử Robotics", "Robotics", 2_400_000),
)
STUDENTS_PER_CLASS = 8
PLANNED, TAUGHT = 12, 4
# Every month: day, what, amount, wallet, invoice.
MONTHLY_INCOMES = (
    (6, "Bán sách bài tập", 450_000, "CASH", NOT_INVOICED),
    (18, "Bán bộ robot", 1_350_000, "BANK", INVOICED),
)
# Every month: day, category, what, amount, wallet.
MONTHLY_EXPENSES = (
    (3, "Office Rent", "Thuê phòng học", 3_000_000, "BANK"),
    (8, "Electricity", "Tiền điện", 420_000, "CASH"),
    (15, "Teacher Salary", "Lương giáo viên", 4_000_000, "BANK"),
)
MONTHLY_TRANSFERS = (
    (12, "Nộp tiền mặt vào ngân hàng", 600_000, "CASH", "BANK"),
    (18, "Rút tiền lẻ cho quầy", 200_000, "BANK", "CASH"),
)
MONTHS_OF_BOOKS = 4


def add_roles(db: Database, password_hash: str) -> None:
    # The seed gives this user the admin role, and adds no default password.
    if db.scalar(select(User.id).where(User.username == "admin")) is None:
        db.add(User(username="admin", password_hash=password_hash, full_name="Quản trị (thử)",
                    is_active=True, force_password_change=False))
        db.flush()
    seed_roles_and_permissions(db)


def add_users(db: Database, password_hash: str) -> None:
    roles = dict(db.execute(select(Role.name, Role.id)).all())
    present = set(db.scalars(select(User.username)))
    for username, (role, full_name) in USERS.items():
        if username in present:
            continue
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
                    # The first ones are left as an older version recorded them.
                    invoice_status=None if number <= 2 else INVOICED if number % 2 else NOT_INVOICED,
                    payment_date=first_day, received_by="Lễ tân (thử)", status="ACTIVE",
                ))


def add_books(db: Database, today: date) -> None:
    """Income and expenses of this month and the ones before, none in the future."""
    # The first version left the period of its tuition payments empty. The trial
    # has periods of one month, so the period begins on the first of the month.
    for income in db.scalars(select(Income).where(Income.finance_period_start.is_(None))):
        income.finance_period_start = income.payment_date.replace(day=1)
    month = today.replace(day=1)
    for _ in range(MONTHS_OF_BOOKS):
        for day, source, amount, wallet, invoice in MONTHLY_INCOMES:
            db.add(Income(
                amount=Decimal(amount), income_type="Other", payment_method=wallet,
                invoice_status=invoice,
                payment_date=min(month.replace(day=day), today), finance_period_start=month,
                received_by="Kế toán (thử)", note=f"Nguồn khác: {source}", status="ACTIVE",
            ))
        for day, category, description, amount, wallet in MONTHLY_EXPENSES:
            db.add(Expense(
                category=category, description=f"{description} {month:%m/%Y}",
                amount=Decimal(amount), payment_method=wallet, status="Completed",
                funding_source=Expense.FUNDING_COMPANY, paid_by="Kế toán (thử)",
                payment_date=min(month.replace(day=day), today),
            ))
        month = (month - timedelta(days=1)).replace(day=1)
    # Paid by a teacher and still to be repaid.
    db.add(Expense(
        category="Equipment", description="Giáo viên mua dây cáp", amount=Decimal(180_000),
        payment_method="PERSONAL", funding_source=Expense.FUNDING_PERSONAL, status="Pending",
        payment_date=today, incurred_date=today, paid_by="Giáo viên (thử)",
    ))


def add_wallet_transfers(db: Database, today: date) -> int:
    """Between the wallets in the months with books; a closed period stays as it is."""
    db.flush()
    period = db.scalars(select(FinancePeriod).order_by(FinancePeriod.id)).first()
    closed = db.scalars(
        select(FinancialSettlement).where(FinancialSettlement.status == "CONFIRMED")
    ).all()
    added = 0
    month = today.replace(day=1)
    for _ in range(MONTHS_OF_BOOKS if period is not None else 0):
        for day, note, amount, source, target in MONTHLY_TRANSFERS:
            moved_on = min(month.replace(day=day), today)
            if any(row.finance_period_start <= moved_on <= row.finance_period_end
                   for row in closed):
                continue
            db.add(WalletTransfer(
                transfer_date=moved_on, finance_period_id=period.id, from_wallet=source,
                to_wallet=target, amount=Decimal(amount), note=note, status="ACTIVE",
                created_by="Kế toán (thử)",
            ))
            added += 1
        month = (month - timedelta(days=1)).replace(day=1)
    return added


def add_staff(db: Database, today: date) -> None:
    """A second teacher, employees, two published weeks, hours and next week's registration."""
    if db.scalar(select(Teacher.id).where(Teacher.teacher_code == "GV002")) is None:
        db.add(Teacher(teacher_code="GV002", full_name="Giáo Viên Thử Hai", status="ACTIVE",
                       phone="0900000102", join_date=today - timedelta(days=200)))
    accounts = dict(db.execute(select(User.username, User.id)).all())
    last_week, this_week, next_week = (
        today - timedelta(days=today.weekday()) + timedelta(days=days) for days in (-7, 0, 7))
    period = EmployeeWorkRegistrationPeriod(week_start=next_week, status="OPEN")
    weeks = [EmployeeScheduleWeek(week_start=start, status="PUBLISHED", published_at=datetime.now(),
                                  published_by_user_id=accounts.get("quanly"))
             for start in (last_week, this_week)]
    db.add_all([period, *weeks])
    db.flush()
    number = 0
    codes = set(db.scalars(select(Employee.employee_code)))
    for username, full_name, department, position, first, last in EMPLOYEES:
        user_id = accounts.get(username)
        # The server gives an account a profile of its own when it needs one.
        employee = user_id and db.scalar(select(Employee).where(Employee.user_id == user_id))
        if not employee:
            while f"EMP-{(number := number + 1):05d}" in codes:
                pass
            employee = Employee(
                employee_code=f"EMP-{number:05d}", full_name=full_name, user_id=user_id,
                department=department, position=position, hire_date=today - timedelta(days=200),
                phone=f"09000002{number:02d}",
            )
            db.add(employee)
            db.flush()
        hours = {"start_time": time(first), "end_time": time(last)}
        for day in WORK_DAYS:
            db.add(EmployeeScheduleRule(employee_id=employee.id, day_of_week=day,
                                        effective_from=last_week, **hours))
            db.add_all(EmployeeScheduleAssignment(
                schedule_week_id=week.id, employee_id=employee.id, source="TEMPLATE",
                work_date=week.week_start + timedelta(days=day), **hours,
            ) for week in weeks)
            # The hours of Friday still wait for the manager.
            db.add(EmployeeWorkingTimeEntry(
                employee_id=employee.id, work_date=last_week + timedelta(days=day),
                status="BOOKED" if day == WORK_DAYS[-1] else "APPROVED",
                approved_by_user_id=None if day == WORK_DAYS[-1] else accounts.get("quanly"),
                **hours,
            ))
    # The last one has registered for next week; "giaovien" is left to be tried.
    registration = EmployeeWorkRegistration(
        employee_id=employee.id, period_id=period.id, status="SUBMITTED",
        submitted_at=datetime.now(),
    )
    db.add(registration)
    db.flush()
    db.add_all(EmployeeWorkRegistrationBlock(
        registration_id=registration.id, work_date=next_week + timedelta(days=day), **hours,
    ) for day in WORK_DAYS)


def fake_pdf(line: str) -> bytes:
    """A page with one line of ASCII text."""
    text = f"BT /F1 18 Tf 60 760 Td ({line}) Tj ET".encode("ascii")
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    )
    content, offsets = b"%PDF-1.4\n", []
    for number, item in enumerate(objects, 1):
        offsets.append(len(content))
        content += b"%d 0 obj\n%s\nendobj\n" % (number, item)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return content + (
        b"xref\n0 %d\n0000000000 65535 f \n%strailer\n<< /Size %d /Root 1 0 R >>\n"
        b"startxref\n%d\n%%%%EOF\n"
        % (len(objects) + 1, table, len(objects) + 1, len(content))
    )


def fake_png(red: int, green: int, blue: int, width: int = 240, height: int = 320) -> bytes:
    """A picture of one colour."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data))

    rows = (b"\0" + bytes((red, green, blue)) * width) * height
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def add_files(db: Database, attachments: Path, today: date) -> None:
    """A few documents, photos and vouchers, named on the disk as the server names them."""
    def store(stored_path: str, content: bytes) -> str:
        path = attachments / stored_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return stored_path

    def document(folder: str, line: str) -> str:
        return store(f"Uploads/{folder}/{uuid.uuid4()}.pdf", fake_pdf(line))

    for number, student in enumerate(db.scalars(
        select(Student).where(Student.student_code.in_(("HS001", "HS002", "HS003")))
    )):
        db.add(Document(
            student_id=student.id, file_name="Đơn đăng ký (thử).pdf", document_type="Đơn đăng ký",
            file_path=document("Students", f"Tai lieu thu - {student.student_code}"),
        ))
        if student.profile_image_path is None:
            student.profile_image_path = store(
                f"Uploads/Photos/{uuid.uuid4()}.png", fake_png(90 + 60 * number, 140, 200))
    for teacher in db.scalars(select(Teacher).where(Teacher.teacher_code == "GV001")):
        db.add(TeacherDocument(
            teacher_id=teacher.id, file_name="Bằng cấp (thử).pdf", document_type="Bằng cấp",
            file_path=document("Teachers", "Bang cap thu - GV001"),
        ))
    for employee in db.scalars(select(Employee).join(User, Employee.user_id == User.id).where(
        User.username.in_(("quanly", "giaovien"))
    )):
        db.add(EmployeeDocument(
            employee_id=employee.id, original_filename="CV (thử).pdf", document_type="CV",
            relative_path=document("Employees", f"CV thu - {employee.employee_code}"),
        ))
    records = [
        (FinanceAttachment.ENTITY_INCOME, item.id) for item in db.scalars(
            select(Income).where(Income.status == "ACTIVE").order_by(Income.id.desc()).limit(3))
    ] + [
        (FinanceAttachment.ENTITY_EXPENSE, item.id) for item in db.scalars(
            select(Expense).where(Expense.deleted_at.is_(None))
            .order_by(Expense.id.desc()).limit(4))
    ]
    for entity_type, record_id in records:
        content = fake_pdf(f"Chung tu thu - {entity_type} {record_id}")
        digest = hashlib.sha256(content).hexdigest()
        db.add(FinanceAttachment(
            entity_type=entity_type, entity_id=record_id, original_filename="Hóa đơn (thử).pdf",
            stored_path=store(f"Finance/{today:%Y}/{today:%m}/{digest}.pdf", content),
            mime_type="application/pdf", size_bytes=len(content), sha256=digest,
            uploaded_by="Kế toán (thử)", uploaded_at=datetime.now(),
        ))


def fill(db: Database, password: str, today: date, attachments: Path) -> str:
    """Bring the database to the content of this version; says what was done."""
    if db.scalar(select(User.id).where(User.username != "admin").limit(1)) is None:
        password_hash = hash_password(password)
        add_roles(db, password_hash)
        add_center(db, today)
        add_users(db, password_hash)
        add_books(db, today)
        add_wallet_transfers(db, today)
        add_staff(db, today)
        add_files(db, attachments, today)
        return (f"Đã tạo {len(CLASSES)} lớp, {len(CLASSES) * STUDENTS_PER_CLASS} học sinh, "
                f"{len(EMPLOYEES)} nhân viên và {MONTHS_OF_BOOKS} tháng thu chi giả.")
    added = []
    if db.scalar(select(User.id).where(User.username == "ketoan")) is None:
        add_users(db, hash_password(password))
        if db.scalar(select(func.count()).select_from(Expense)) == 0:
            add_books(db, today)
        added.append("tài khoản ketoan và thu chi giả")
    # No screen deletes a schedule week, so one shows that the staff are here.
    if db.scalar(select(func.count()).select_from(EmployeeScheduleWeek)) == 0:
        add_staff(db, today)
        added.append("nhân viên, lịch làm và đăng ký lịch giả")
    # A removed voucher is only hidden, so one shows that the files are here.
    if db.scalar(select(func.count()).select_from(FinanceAttachment)) == 0:
        add_files(db, attachments, today)
        added.append("tài liệu, ảnh và chứng từ giả")
    # Transfers are cancelled, never deleted, so one shows that they are here.
    if (db.scalar(select(func.count()).select_from(WalletTransfer)) == 0
            and add_wallet_transfers(db, today)):
        added.append("chuyển tiền giữa hai ví giả")
    if not added:
        return "Dữ liệu đã có sẵn, giữ nguyên."
    return f"Đã thêm {', '.join(added)}. Dữ liệu cũ giữ nguyên."


def main() -> int:
    password = os.environ["TRIAL_USER_PASSWORD"]
    engine = create_engine(os.environ["CM_SERVER_DATABASE_URL"])
    try:
        with Database(engine) as db:
            done = fill(
                db, password, date.today(),
                Path(os.environ["CM_SERVER_FILES_DIR"]) / "Attachment",
            )
            db.commit()
    finally:
        engine.dispose()
    print(done)
    return 0


if __name__ == "__main__":
    sys.exit(main())
