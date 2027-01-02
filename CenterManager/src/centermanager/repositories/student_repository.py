"""Student repository with domain-specific queries."""
import re
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import Row, and_, asc, desc, or_
from centermanager.models.student import Student
from centermanager.models.enrollment import Enrollment
from centermanager.models.assessment import Assessment
from centermanager.models.class_ import Class
from centermanager.repositories.allocation_lock import AllocationLock, lock_allocation
from centermanager.repositories.base import BaseRepository
from centermanager.repositories.uploaded_files import UploadedFileRows
from centermanager.models.parent import Parent
from centermanager.dto.student_filter_dto import StudentFilter

class StudentRepository(UploadedFileRows, BaseRepository[Student]):
    _stored_path_column = "profile_image_path"

    def __init__(self, session: Session) -> None:
        super().__init__(session, Student)

    def get_by_code(self, student_code: str) -> Optional[Student]:
        return self._session.query(Student).filter(Student.student_code == student_code, Student.deleted_at.is_(None)).first()
    def get_by_code_including_deleted(self, student_code: str) -> Optional[Student]:
        return self._session.query(Student).filter(Student.student_code == student_code).first()
    def get_by_id_including_deleted(self, student_id: int) -> Optional[Student]:
        return self._session.get(Student, student_id)
    def list_active(self) -> List[Student]:
        return self._session.query(Student).filter(Student.deleted_at.is_(None)).order_by(Student.student_code).all()
    def list_active_non_archived(self) -> List[Student]:
        return self._session.query(Student).filter(Student.deleted_at.is_(None), Student.status != "ARCHIVED").order_by(Student.student_code).all()
    def list_identities(self, *, include_archived: bool) -> List[Tuple[int, str, str, str]]:
        """Return id, code, name and status only, never contact or birth data."""
        query = self._session.query(
            Student.id, Student.student_code, Student.full_name, Student.status
        ).filter(Student.deleted_at.is_(None))
        if not include_archived:
            query = query.filter(Student.status != "ARCHIVED")
        return [tuple(row) for row in query.order_by(Student.student_code)]
    def list_all_including_deleted(self) -> List[Student]:
        return self._session.query(Student).all()
    def lock_student_codes(self) -> None:
        """Hold the right to assign student codes until this transaction ends."""
        lock_allocation(self._session, AllocationLock.STUDENT_CODE)
    def lock_profile_image(self, student_id: int) -> None:
        """Hold the right to replace the photo of this student until the transaction ends."""
        lock_allocation(self._session, AllocationLock.STUDENT_PHOTO, student_id)
    def get_all_student_codes(self) -> List[str]:
        results = self._session.query(Student.student_code).all()
        return [r[0] for r in results]
    def get_highest_hs_number(self) -> Optional[int]:
        pattern = re.compile(r"^HS(\d+)$")
        max_num = None
        for code in self.get_all_student_codes():
            if code is None: continue
            match = pattern.match(code)
            if match:
                num = int(match.group(1))
                if max_num is None or num > max_num: max_num = num
        return max_num
    def search_students(self, query: str) -> List[Student]:
        q = (
            self._session.query(Student)
            .options(selectinload(Student.parents))
            .filter(Student.deleted_at.is_(None))
        )
        if query:
            like = f"%{query.strip()}%"
            q = q.filter(
                or_(
                    Student.student_code.ilike(like),
                    Student.full_name.ilike(like),
                    Student.preferred_name.ilike(like),
                    Student.parents.any(
                        or_(Parent.phone.ilike(like), Parent.name.ilike(like))
                    ),
                )
            )
        return q.order_by(Student.student_code.asc()).all()

    def search_page(
        self,
        *,
        search_text: str = "",
        status: Optional[str] = None,
        enrollment_status: Optional[str] = None,
        assessment_status: Optional[str] = None,
        offset: int = 0,
        limit: int = 20,
        sort_by: str = "student_code",
        ascending: bool = True,
    ) -> Tuple[List[Student], int]:
        """Server-side Student search/filter page without per-row relationship queries."""
        q = self._search(search_text, status, enrollment_status, assessment_status)
        total = q.count()
        rows = (
            self._in_order(q, sort_by, ascending)
            .offset(max(0, int(offset)))
            .limit(max(1, int(limit)))
            .all()
        )
        return rows, total

    def list_matching(
        self,
        *,
        search_text: str = "",
        status: Optional[str] = None,
        enrollment_status: Optional[str] = None,
        assessment_status: Optional[str] = None,
        class_id: Optional[int] = None,
        sort_by: str = "student_code",
        ascending: bool = True,
    ) -> List[Tuple[int, Optional[date]]]:
        """Id and date of birth of every student that the list finds, in its order."""
        q = self._search(search_text, status, enrollment_status, assessment_status)
        if class_id is not None:
            q = q.filter(Student.enrollments.any(and_(
                Enrollment.class_id == class_id, *self._is_current(),
            )))
        return [tuple(row) for row in self._in_order(q, sort_by, ascending).with_entities(
            Student.id, Student.date_of_birth
        )]

    def count_active(self) -> int:
        return self._session.query(Student.id).filter(
            Student.deleted_at.is_(None), Student.status == "ACTIVE"
        ).count()

    def list_with_parents(self, student_ids: Sequence[int]) -> Dict[int, Student]:
        rows = self._session.query(Student).options(selectinload(Student.parents)).filter(
            Student.id.in_(student_ids)
        )
        return {row.id: row for row in rows}

    def list_for_export(
        self,
        columns: Sequence[str],
        *,
        search_text: str = "",
        status: Optional[str] = None,
        enrollment_status: Optional[str] = None,
        assessment_status: Optional[str] = None,
        sort_by: str = "student_code",
        ascending: bool = True,
    ) -> List[Row]:
        """These columns of every student that ``search_page`` finds, from one statement."""
        q = self._search(search_text, status, enrollment_status, assessment_status)
        return (
            self._in_order(q, sort_by, ascending)
            .with_entities(*(getattr(Student, name) for name in columns))
            .all()
        )

    def list_for_export_by_ids(
        self, columns: Sequence[str], student_ids: Sequence[int]
    ) -> Dict[int, Row]:
        """These columns of the students that exist, by id."""
        rows = (
            self._session.query(Student.id, *(getattr(Student, name) for name in columns))
            .filter(Student.id.in_(student_ids), Student.deleted_at.is_(None))
            .all()
        )
        return {row.id: row for row in rows}

    def list_names_and_birth_dates(self) -> List[Tuple[str, str, Optional[date]]]:
        """Code, name and date of birth of every student, archived ones included."""
        return [tuple(row) for row in self._session.query(
            Student.student_code, Student.full_name, Student.date_of_birth
        ).filter(Student.deleted_at.is_(None))]

    def _search(
        self, search_text: str, status: Optional[str], enrollment_status: Optional[str],
        assessment_status: Optional[str],
    ):
        q = self._session.query(Student).filter(Student.deleted_at.is_(None))

        if status == "ACTIVE":
            q = q.filter(Student.status == "ACTIVE")
        elif status == "ARCHIVED":
            q = q.filter(Student.status == "ARCHIVED")

        q = self._filter_enrollment_status(q, enrollment_status)

        if assessment_status == "has_assessment":
            q = q.filter(Student.assessments.any())
        elif assessment_status == "no_assessment":
            q = q.filter(~Student.assessments.any())

        term = (search_text or "").strip()
        if term:
            like = f"%{term}%"
            q = q.filter(
                or_(
                    Student.student_code.ilike(like),
                    Student.full_name.ilike(like),
                    Student.preferred_name.ilike(like),
                    Student.parents.any(
                        or_(Parent.phone.ilike(like), Parent.name.ilike(like))
                    ),
                )
            )

        return q

    @staticmethod
    def _in_order(query, sort_by: str, ascending: bool):
        sort_columns = {
            "student_code": Student.student_code,
            "full_name": Student.full_name,
            "status": Student.status,
            "current_level": Student.current_level,
            "created_at": Student.created_at,
        }
        column = sort_columns.get(sort_by, Student.student_code)
        order = asc(column) if ascending else desc(column)
        return query.order_by(order, Student.id.asc())

    @staticmethod
    def _is_current() -> tuple:
        return (
            Enrollment.status == "ACTIVE",
            Enrollment.reconciled_into_enrollment_id.is_(None),
        )

    @staticmethod
    def _filter_enrollment_status(query, enrollment_status: Optional[str]):
        """Keep students with ("enrolled") or without ("not_enrolled") a current Enrollment."""
        is_current = and_(*StudentRepository._is_current())
        if enrollment_status == "enrolled":
            return query.filter(Student.enrollments.any(is_current))
        if enrollment_status == "not_enrolled":
            return query.filter(~Student.enrollments.any(is_current))
        return query

    def get_with_relations(self, student_id: int) -> Optional[Student]:
        return (self._session.query(Student).options(selectinload(Student.enrollments).selectinload(Enrollment.class_).selectinload(Class.teachers), selectinload(Student.parents), selectinload(Student.notes_structured), selectinload(Student.assessments)).filter(Student.id == student_id, Student.deleted_at.is_(None)).first())

    def filter_students(self, filter_criteria: StudentFilter) -> List[Student]:
        """Apply database-backed Student filters; age filtering stays in the service."""
        q = (
            self._session.query(Student)
            .options(selectinload(Student.parents))
            .filter(Student.deleted_at.is_(None))
        )
        if filter_criteria.status == "ARCHIVED":
            q = q.filter(Student.status == "ARCHIVED")
        elif filter_criteria.status == "ACTIVE":
            q = q.filter(Student.status == "ACTIVE")
        q = self._filter_enrollment_status(q, filter_criteria.enrollment_status)
        if filter_criteria.assessment_status == "has_assessment":
            q = q.join(Student.assessments).distinct()
        elif filter_criteria.assessment_status == "no_assessment":
            q = q.outerjoin(Student.assessments).filter(Assessment.id.is_(None))
        if filter_criteria.class_name:
            q = q.join(Student.enrollments).join(Enrollment.class_).filter(Class.name == filter_criteria.class_name)
        return q.all()
