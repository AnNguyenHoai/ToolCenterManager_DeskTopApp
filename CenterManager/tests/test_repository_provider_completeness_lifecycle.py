"""EP-ARCH-03.19 - RepositoryProvider completeness and lifecycle contract."""
from __future__ import annotations

import inspect

from centermanager.repositories.provider import RepositoryProvider, SqlAlchemyRepositoryProvider


EXPECTED_FACTORIES = {
    "audit_logs", "admin_data_resets", "class_timeline", "attendance", "enrollments", "enrollment_freezes", "enrollment_transfers", "tuition_adjustments", "sessions", "session_notes",
    "employees", "users", "roles", "permissions", "employee_schedules",
    "employee_work_registration_periods", "employee_work_registrations",
    "employee_working_times", "employee_documents", "classes", "students",
    "assessments", "reports", "expenses", "finance_attachments", "expense_timeline", "incomes",
    "teachers", "teacher_assignments", "teacher_documents", "teacher_timeline", "notes", "parents",
    "documents", "student_highlights", "finance_periods", "financial_settlements", "wallet_transfers", "timeline",
}


def _public_factory_names(provider_type: type) -> set[str]:
    return {
        name for name, member in inspect.getmembers(provider_type, predicate=inspect.isfunction)
        if not name.startswith("_")
        and len(inspect.signature(member).parameters) == 2
        and list(inspect.signature(member).parameters.values())[1].name == "session"
    }


def _bound_session(repository):
    if hasattr(repository, "session"):
        return repository.session
    if hasattr(repository, "_session"):
        return repository._session
    if hasattr(repository, "_s"):
        return repository._s
    raise AssertionError(f"{type(repository).__name__} does not expose its bound session")


def test_repository_provider_protocol_and_implementation_are_complete():
    protocol = _public_factory_names(RepositoryProvider)
    implementation = _public_factory_names(SqlAlchemyRepositoryProvider)
    assert protocol == EXPECTED_FACTORIES
    assert implementation == EXPECTED_FACTORIES
    assert protocol == implementation


def test_repository_provider_factories_are_session_scoped_and_not_cached():
    provider = SqlAlchemyRepositoryProvider()
    session_a = object()
    session_b = object()
    for factory_name in sorted(EXPECTED_FACTORIES):
        factory = getattr(provider, factory_name)
        first = factory(session_a)
        second = factory(session_a)
        other_session = factory(session_b)
        assert first is not second, f"{factory_name} returned a cached repository instance"
        assert other_session is not first, f"{factory_name} reused repository across sessions"
        assert _bound_session(first) is session_a
        assert _bound_session(second) is session_a
        assert _bound_session(other_session) is session_b


def test_repository_provider_factories_have_single_session_parameter():
    for name in sorted(EXPECTED_FACTORIES):
        method = getattr(SqlAlchemyRepositoryProvider, name)
        parameters = list(inspect.signature(method).parameters.values())
        assert len(parameters) == 2, f"{name} must accept self and session"
        assert parameters[1].name == "session"
