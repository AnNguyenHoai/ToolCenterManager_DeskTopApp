"""S-01 Student overview read model (no persistence mutations).

Attendance coverage is available for every eligible student/class, including
students with no exception. Receivables remain contract-scoped until aggregated
per student; credits never offset other contracts.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Collection, Dict, List, Optional, Tuple

from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.current_user import get_current_user
from centermanager.repositories.provider import RepositoryProvider, SqlAlchemyRepositoryProvider
from centermanager.services.monthly_attendance_exception_service import MonthlyAttendanceExceptionService
from centermanager.services.authorization_service import AuthorizationService
from centermanager.services.enrollment_service import CONTRACT_ENDING_SESSIONS
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.session_scope import sessions_left


def _age(born: date, today: date) -> int:
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def _first_contact(parents) -> Tuple[str, str]:
    """Name and phone of the parent that the profile shows first."""
    parent = next((item for item in parents if item.is_primary_contact), None)
    parent = parent or (parents[0] if parents else None)
    return (parent.name or "", parent.phone or "") if parent else ("", "")


class StudentOverviewService:
    def __init__(self, session_factory, outstanding_service: OutstandingService,
                 repository_provider=None):
        self._session_factory = session_factory
        self._repository_provider = repository_provider or SqlAlchemyRepositoryProvider()
        self._outstanding = outstanding_service
        self._attendance = MonthlyAttendanceExceptionService(session_factory, self._repository_provider)

    @staticmethod
    def compose(students, attendance_rows, debt_rows, active_classes=None,
                class_links=None):
        active_classes = active_classes or {}
        class_links = class_links or {}
        attendance_by_student = defaultdict(list)
        for row in attendance_rows:
            attendance_by_student[row["student_id"]].append(row)
        debt_by_student = defaultdict(int)
        for debt in debt_rows:
            debt_by_student[debt.student_id] += int(debt.debt_amount)
        result = []
        for student in students:
            attendance = attendance_by_student[student.id]
            due = sum(row["required"] for row in attendance)
            present = sum(row["present"] for row in attendance)
            missing = sum(row["missing"] for row in attendance)
            absent = sum(row["absent"] for row in attendance)
            result.append({
                "student_id": student.id,
                "student_code": student.student_code,
                "student_name": student.full_name,
                "status": student.status,
                "classes": ", ".join(sorted(active_classes.get(student.id, set()))),
                "class_links": [
                    {"id": class_id, "name": name} for class_id, name in
                    sorted(class_links.get(student.id, {}).items(), key=lambda link: link[1])
                ],
                "monthly_classes": ", ".join(sorted({row["class_name"] for row in attendance})),
                "due": due, "present": present, "absent": absent, "missing": missing,
                "attendance_rate": round(present * 100 / due, 1) if due else None,
                "debt": debt_by_student[student.id],
            })
        return result

    def list_rows(self, *, year: int, month: int, as_of_date: date | None = None):
        cutoff = as_of_date or get_clock().today()
        with self._session_factory() as db:
            active_classes = defaultdict(set)
            class_links = defaultdict(dict)
            enrollments, _ = self._repository_provider.enrollments(db).list_for_outstanding(limit=None)
            for enrollment in enrollments:
                if (enrollment.status == "ACTIVE" and enrollment.class_ is not None
                        and enrollment.class_.deleted_at is None):
                    active_classes[enrollment.student_id].add(enrollment.class_.name)
                    class_links[enrollment.student_id][enrollment.class_id] = enrollment.class_.name
            students = [student for student in
                        self._repository_provider.students(db).list_all_including_deleted()
                        if student.deleted_at is None]
        attendance = self._attendance.list_rows(
            year=year, month=month, as_of_date=cutoff,
            minimum_rate=100, issue="ALL", include_all=True,
        )
        debt_rows, _, _ = self._outstanding.get_outstanding_page(
            view=OutstandingService.VIEW_OPEN_RECEIVABLES,
            on_date=cutoff, as_of_date=cutoff, limit=None,
        )
        return self.compose(students, attendance, debt_rows, active_classes, class_links)

    # What the tuition filter of the student list takes. The first two tell who owes.
    OWED, PREPAID, ENDED, ENDING = "OWED", "PREPAID", "ENDED", "ENDING"
    _MONEY_FILTERS = (OWED, PREPAID)
    _CONTRACT_FILTERS = (ENDED, ENDING)

    def list_student_page(
        self,
        *,
        student_id: Optional[int] = None,
        search_text: str = "",
        status: Optional[str] = None,
        class_id: Optional[int] = None,
        tuition: Optional[str] = None,
        enrollment_status: Optional[str] = None,
        assessment_status: Optional[str] = None,
        age_min: Optional[int] = None,
        age_max: Optional[int] = None,
        sort_by: str = "student_code",
        ascending: bool = True,
        page: int = 1,
        per_page: int = 20,
    ) -> dict:
        """One page of the student list, with classes, sessions left and balances (FEAT-023).

        A debt and a prepaid amount of two classes stay apart and never cancel out.
        Without ``finance.view`` both are None, and asking for them by filter or sort
        is refused. ``matching_ids`` are all found students in the shown order, and
        ``page`` is the last one if the asked page does not exist any more. The
        number of statements does not depend on the number of students.
        """
        sees_money = AuthorizationService.allows(get_current_user(), Capability.FINANCE_VIEW)
        if tuition not in (None, *self._MONEY_FILTERS, *self._CONTRACT_FILTERS):
            raise ValueError(f"Unsupported tuition filter: {tuition}")
        if not sees_money and (tuition in self._MONEY_FILTERS or sort_by == "tuition"):
            AuthorizationService.require(get_current_user(), Capability.FINANCE_VIEW)
        page, per_page = max(1, int(page)), max(1, int(per_page))
        derived_order = sort_by in ("classes", "sessions_left", "tuition")
        with self._session_factory() as db:
            students = self._repository_provider.students(db)
            found = students.list_matching(
                search_text=search_text, status=status, class_id=class_id,
                enrollment_status=enrollment_status, assessment_status=assessment_status,
                sort_by="student_code" if derived_order else sort_by,
                ascending=derived_order or ascending,
            )
            if student_id is not None:  # the same figures for the profile of one student
                found = [item for item in found if item[0] == student_id]
            if age_min is not None or age_max is not None:
                today = get_clock().today()
                found = [
                    (student_id, born) for student_id, born in found
                    if born is not None
                    and (age_min is None or _age(born, today) >= age_min)
                    and (age_max is None or _age(born, today) <= age_max)
                ]
            ids = [student_id for student_id, _born in found]
            facts = None
            if tuition is not None or derived_order:
                facts = self._facts(db, ids, sees_money)
                if tuition is not None:
                    ids = [item for item in ids if self._matches(facts[item], tuition)]
                if derived_order:
                    ids = self._ordered(ids, facts, sort_by, ascending)
            page = min(page, max(1, -(-len(ids) // per_page)))
            shown = ids[(page - 1) * per_page:page * per_page]
            if facts is None:
                facts = self._facts(db, shown, sees_money)
            people = students.list_with_parents(shown)
            rows = []
            for student_id in shown:
                student = people[student_id]
                parent_name, parent_phone = _first_contact(student.parents)
                rows.append({
                    "student_id": student_id, "student_code": student.student_code,
                    "full_name": student.full_name, "status": student.status,
                    "current_level": student.current_level, "created_at": student.created_at,
                    "parent_name": parent_name, "parent_phone": parent_phone,
                    **facts[student_id],
                })
            return {
                "rows": rows, "total": len(ids), "page": page, "matching_ids": ids,
                "active_students": students.count_active(),
                "class_names": sorted(
                    ((item[0], item[1]) for item in
                     self._repository_provider.classes(db).list_active_identities()),
                    key=lambda item: (item[1] or "").casefold(),
                ),
            }

    def _facts(self, db, student_ids: Collection[int], sees_money: bool) -> Dict[int, dict]:
        """Classes with the sessions left, and the amounts, of each of these students."""
        facts: Dict[int, dict] = {
            student_id: {
                "classes": [],
                "debt": Decimal("0") if sees_money else None,
                "prepaid": Decimal("0") if sees_money else None,
                "unpriced": False,
            }
            for student_id in student_ids
        }
        if not facts:
            return facts
        enrollments = self._repository_provider.enrollments(db).list_of_students(list(facts))
        sessions: Dict[int, list] = defaultdict(list)
        for item in self._repository_provider.sessions(db).list_by_classes(
            {item.class_id for item in enrollments}
        ):
            sessions[item.class_id].append(item)
        for item in enrollments:
            if item.status != "ACTIVE" or item.class_ is None or item.class_.deleted_at is not None:
                continue
            left = None  # a contract without a range of sessions has nothing to count
            if item.has_tuition_contract:
                left = len(sessions_left(item, sessions[item.class_id]))
            facts[item.student_id]["classes"].append({
                "id": item.class_id, "name": item.class_.name, "sessions_left": left,
                "ending": left is not None and left <= CONTRACT_ENDING_SESSIONS,
            })
        for fact in facts.values():
            fact["classes"].sort(key=lambda link: (link["name"] or "").casefold())
        if sees_money:
            for balance in self._outstanding.balances_of(db, enrollments, sessions):
                fact = facts[balance.student_id]
                if balance.tuition_configured:
                    fact["debt"] += balance.debt_amount
                    fact["prepaid"] += balance.prepaid_amount
                else:
                    fact["unpriced"] = True
        return facts

    def _matches(self, fact: dict, tuition: str) -> bool:
        if tuition == self.OWED:
            return fact["debt"] > 0
        if tuition == self.PREPAID:
            return fact["prepaid"] > 0
        left = [link["sessions_left"] for link in fact["classes"] if link["ending"]]
        return any(count == 0 for count in left) if tuition == self.ENDED else any(left)

    @staticmethod
    def _ordered(ids: List[int], facts: Dict[int, dict], sort_by: str, ascending: bool) -> List[int]:
        """Students without a value stay last in both directions."""
        def value(student_id: int):
            fact = facts[student_id]
            if sort_by == "tuition":
                return fact["debt"], -fact["prepaid"]
            if sort_by == "classes":
                return (fact["classes"][0]["name"] or "").casefold() if fact["classes"] else None
            left = [link["sessions_left"] for link in fact["classes"]
                    if link["sessions_left"] is not None]
            return min(left, default=None)

        values = {student_id: value(student_id) for student_id in ids}
        known = [item for item in ids if values[item] is not None]
        known.sort(key=values.__getitem__, reverse=not ascending)
        return known + [item for item in ids if values[item] is None]
