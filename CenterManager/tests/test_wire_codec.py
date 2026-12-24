"""TECH-105a acceptance tests for centermanager.wire."""
from __future__ import annotations

import ast
import json
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timezone, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import DetachedInstanceError

from centermanager.models.class_ import Class
from centermanager.models.employee import Employee
from centermanager.models.parent import Parent, RelationshipType
from centermanager.models.role import Role
from centermanager.models.student import Student
from centermanager.models.tuition_adjustment import TuitionAdjustment
from centermanager.models.user import User
from centermanager.services.exceptions import StudentNotFoundError
from centermanager.services.finance_ledger_guard import FinancePeriodClosedError
from centermanager.services.income_service import IncomeValidationError
from centermanager.services.parent_service import ParentAdded, ParentDeleted, ParentUpdated
from centermanager.wire import (
    RemoteServiceError, WireDecodeError, WireEncodeError, decode, decode_exception,
    encode, encode_exception,
)


def test_round_trip_primitives_and_temporal_values():
    stamp = datetime(2026, 12, 21, 10, 11, 12, tzinfo=timezone(timedelta(hours=7)))
    value = {
        "none": None, "bool": True, "int": 7, "str": "AnTechKids", "float": 1.25,
        "decimal": Decimal("0.3000"), "date": date(2026, 12, 21), "datetime": stamp,
        "time": time(10, 11, tzinfo=timezone(timedelta(hours=7))),
        "list": [1, "two"], "tuple": ("x", 2),
    }
    restored = decode(encode(value))
    assert restored == value
    assert str(restored["decimal"]) == "0.3000"
    assert restored["datetime"].utcoffset() == timedelta(hours=7)


def test_round_trip_string_enum_and_allowlisted_dataclass():
    from centermanager.core.wallet import Wallet
    from centermanager.dto.wallet_dto import WalletBalanceDTO

    assert decode(encode(RelationshipType.MOTHER)) is RelationshipType.MOTHER
    dto = WalletBalanceDTO(Wallet.CASH, Decimal("100.0000"), Decimal("20.0000"),
                           Decimal("5.0000"), Decimal("115.0000"))
    restored = decode(encode(dto))
    assert restored == dto
    assert restored.movement == Decimal("15.0000")


def test_class_round_trip_preserves_derived_unit_fee(test_db_path):
    from centermanager.database.engine import create_engine_for_path

    engine = create_engine_for_path(test_db_path)
    try:
        with Session(engine) as session:
            model = Class(name="Python Basic", course_fee=900000, planned_sessions=30)
            session.add(model)
            session.flush()
            payload = encode(model)
        restored = decode(payload)
        assert restored.unit_fee == Decimal("30000")
    finally:
        engine.dispose()


def test_loaded_bidirectional_graph_and_repeated_instance_are_identity_preserving(test_db_path):
    from centermanager.database.engine import create_engine_for_path

    engine = create_engine_for_path(test_db_path)
    try:
        with Session(engine) as session:
            student = Student(student_code="HS-WIRE-1", full_name="Wire Student")
            student.parents.append(Parent(name="Wire Parent", relation_type="Mother"))
            session.add(student)
            session.commit()
            student_id = student.id
        with Session(engine) as session:
            student = session.scalar(
                select(Student).where(Student.id == student_id)
                .options(selectinload(Student.parents).selectinload(Parent.student))
            )
            payload = encode([student, student])
        first, second = decode(payload)
        assert first is second
        assert first.parents[0].student is first
        assert first.parents[0].name == "Wire Parent"
    finally:
        engine.dispose()


def test_an_answer_says_that_the_command_was_recorded_before():
    """Not a column, so only a repeated command carries it."""
    first = TuitionAdjustment(id=1, amount=Decimal("1000.50"), kind="REFUND")
    assert "already_recorded" not in str(encode(first))
    assert decode(encode(first)).already_recorded is False
    repeated = TuitionAdjustment(id=1, amount=Decimal("1000.50"), kind="REFUND")
    repeated.already_recorded = True
    received = decode(json.loads(json.dumps(encode(repeated))))
    assert received.already_recorded is True and received.amount == Decimal("1000.50")
    # Any other attribute set on a row stays behind, and is refused on arrival.
    repeated.other = "value"
    payload = encode(repeated)
    assert "other" not in str(payload)
    with pytest.raises(WireDecodeError):
        decode(json.loads(json.dumps(payload).replace("already_recorded", "other")))


def test_unloaded_relationship_stays_unloaded_on_detached_instance(test_db_path):
    from centermanager.database.engine import create_engine_for_path

    engine = create_engine_for_path(test_db_path)
    try:
        with Session(engine) as session:
            student = Student(student_code="HS-WIRE-2", full_name="Detached Student")
            session.add(student)
            session.commit()
            student_id = student.id
        with Session(engine) as session:
            student = session.get(Student, student_id)
            assert "parents" in inspect(student).unloaded
            payload = encode(student)
        with pytest.raises(DetachedInstanceError):
            _ = decode(payload).parents
    finally:
        engine.dispose()


@dataclass(frozen=True)
class _UserHolder:
    user: User
    others: list[User]


def _loaded_user() -> User:
    return User(
        id=7, username="lan", password_hash="$stored-hash$", full_name="Lan", email=None,
        phone="0900", is_active=True, role_id=3, force_password_change=False,
        last_login=datetime(2026, 12, 23, 8), login_attempts=0, locked_until=None,
    )


@pytest.mark.parametrize("wrap", [
    pytest.param(lambda user: user, id="root"),
    pytest.param(lambda user: [{"rows": (user,)}], id="containers"),
    pytest.param(lambda user: Role(id=3, name="teacher", users=[user]), id="relationship-list"),
    pytest.param(lambda user: Employee(id=5, user=user), id="relationship-scalar"),
    pytest.param(lambda user: _UserHolder(user, []), id="dataclass"),
    pytest.param(lambda user: _UserHolder(None, [user]), id="list-in-dataclass"),
])
def test_password_hash_is_never_encoded(wrap):
    text = json.dumps(encode(wrap(_loaded_user())))
    assert '"username": "lan"' in text
    assert "password_hash" not in text
    assert "$stored-hash$" not in text


def test_credential_column_is_unloaded_on_the_client_and_the_others_are_kept():
    user = _loaded_user()
    restored = decode(encode(user))
    assert inspect(restored).unloaded & set(inspect(User).column_attrs.keys()) == {
        "password_hash", "created_at", "updated_at",  # the last two were never loaded
    }
    for name in inspect(User).column_attrs.keys():
        if name not in inspect(restored).unloaded:
            assert getattr(restored, name) == getattr(user, name), name
    # Neither None nor "": code that needs the hash must fail.
    with pytest.raises(DetachedInstanceError):
        _ = restored.password_hash


@pytest.mark.parametrize("payload", [
    {"$dc": "os.Path", "f": {}},
    {"$enum": "centermanager.platform.fake.SomeEnum", "v": "x"},
    {"$orm": "centermanager.platform.fake.Model", "$id": 1, "f": {}, "r": {}},
])
def test_rejects_types_outside_allowlist(payload):
    with pytest.raises(WireDecodeError):
        decode(payload)


def test_rejects_wrong_dataclass_and_orm_categories():
    with pytest.raises(WireDecodeError):
        decode({"$dc": "centermanager.models.student.Student", "f": {}})
    with pytest.raises(WireDecodeError):
        decode({"$orm": "centermanager.services.exceptions.StudentNotFoundError",
                "$id": 1, "f": {}, "r": {}})


@pytest.mark.parametrize("exc", [
    StudentNotFoundError("student missing"),
    IncomeValidationError("invalid amount"),
    FinancePeriodClosedError("period closed"),
])
def test_round_trip_real_service_exceptions(exc):
    restored = decode_exception(encode_exception(exc))
    assert type(restored) is type(exc)
    assert str(restored) == str(exc)


def test_unknown_remote_exception_uses_remote_service_error():
    restored = decode_exception({"type": "os.SomeRemoteError", "message": "remote failed"})
    assert isinstance(restored, RemoteServiceError)
    assert restored.remote_type == "os.SomeRemoteError"
    assert "remote failed" in str(restored)


def test_integer_dictionary_keys_keep_their_type():
    rows = {12: {"status": "Present"}, 7: {"status": "Absent"}}
    payload = json.loads(json.dumps(encode(rows)))
    assert decode(payload) == rows
    assert list(decode(payload)) == [12, 7]
    assert decode(encode({1: "integer", "1": "string"})) == {1: "integer", "1": "string"}


@pytest.mark.parametrize("key", [True, 1.5, None, (1, 2), date(2026, 12, 23)])
def test_rejects_other_dictionary_keys(key):
    with pytest.raises(WireEncodeError):
        encode({key: "invalid"})
    with pytest.raises(WireEncodeError):
        encode({2: "valid", key: "invalid"})


@pytest.mark.parametrize("pairs", [
    {"1": "x"}, [[1]], [[1, "x", "y"]], [[None, "x"]], [[True, "x"]], [[[1], "x"]],
    [[1, "x"], [1, "y"]],
])
def test_decode_rejects_malformed_maps(pairs):
    with pytest.raises(WireDecodeError):
        decode({"$map": pairs})


@pytest.mark.parametrize("cls", [ValueError, TypeError])
def test_builtin_validation_exceptions_keep_their_class(cls):
    restored = decode_exception(encode_exception(cls("bad input")))
    assert type(restored) is cls
    assert str(restored) == "bad input"


def test_other_builtin_exceptions_use_remote_service_error():
    assert isinstance(
        decode_exception({"type": "builtins.SystemExit", "message": "x"}), RemoteServiceError
    )


@pytest.mark.parametrize("cls", [ParentAdded, ParentUpdated, ParentDeleted])
def test_parent_events_round_trip(cls):
    event = cls(3, student_id=4)
    assert decode(encode(event)) == event
    assert (event.parent_id, event.student_id) == (3, 4)



@pytest.mark.parametrize("value", [
    {"$d": "5"}, {"$ordinary": 1}, {"safe": 1, "$tuple": []},
])
def test_plain_dict_reserved_keys_are_rejected(value):
    with pytest.raises(WireEncodeError):
        encode(value)


@pytest.mark.parametrize("payload", [
    {"$ordinary": 1}, {"safe": 1, "$tuple": []}, {"$d": "5", "extra": True},
])
def test_decode_rejects_unknown_or_malformed_reserved_markers(payload):
    with pytest.raises(WireDecodeError):
        decode(payload)


def test_decode_accepts_exact_decimal_marker():
    assert decode({"$d": "5"}) == Decimal("5")


@pytest.mark.parametrize("value", [
    Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity"),
    Decimal("1E+999999999"), Decimal("1E-999999999"),
])
def test_encode_rejects_non_finite_or_oversized_decimals(value):
    with pytest.raises(WireEncodeError):
        encode(value)


@pytest.mark.parametrize("raw", [
    "NaN", "Infinity", "-Infinity", "1E+999999999", "1E-999999999",
    "1" * 65,
])
def test_decode_rejects_non_finite_or_oversized_decimals(raw):
    with pytest.raises(WireDecodeError):
        decode({"$d": raw})


def test_decode_type_import_is_opt_in_and_uses_sys_modules_by_default():
    module_name = "centermanager.core.wallet"
    previous = sys.modules.pop(module_name, None)
    payload = {"$enum": f"{module_name}.Wallet", "v": "CASH"}
    try:
        before = set(sys.modules)
        with pytest.raises(WireDecodeError, match="not loaded"):
            decode(payload)
        assert set(sys.modules) == before
        restored = decode(payload, allow_import=True)
        assert restored.value == "CASH"
        assert module_name in sys.modules
    finally:
        sys.modules.pop(module_name, None)
        if previous is not None:
            sys.modules[module_name] = previous


def test_decode_exception_type_import_is_opt_in_and_uses_sys_modules_by_default():
    module_name = "centermanager.services.exceptions"
    previous = sys.modules.pop(module_name, None)
    payload = {
        "type": f"{module_name}.StudentNotFoundError",
        "message": "student missing",
        "args": {"$tuple": ["student missing"]},
    }
    try:
        before = set(sys.modules)
        with pytest.raises(WireDecodeError, match="not loaded"):
            decode_exception(payload)
        assert set(sys.modules) == before
        restored = decode_exception(payload, allow_import=True)
        assert type(restored).__name__ == "StudentNotFoundError"
        assert str(restored) == "student missing"
        assert module_name in sys.modules
    finally:
        sys.modules.pop(module_name, None)
        if previous is not None:
            sys.modules[module_name] = previous

def test_wire_package_has_no_forbidden_imports():
    root = Path(__file__).resolve().parents[1] / "src" / "centermanager" / "wire"
    forbidden = ("PySide", "centermanager.ui", "centermanager.platform", "fastapi", "httpx")
    violations = []
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            violations.extend(f"{path.name}: {name}" for name in names
                              if any(name == item or name.startswith(item + ".") for item in forbidden))
    assert not violations


def test_a_limit_on_a_relationship_applies_to_that_relationship_only():
    role = Role(id=3, name="teacher", display_name="Teacher")
    user = User(id=7, username="an", full_name="An", email="an@example.com", role=role)
    employee = Employee(id=9, employee_code="EMP-00009", full_name="An", user=user)
    limits = {(Employee, "user"): frozenset({"id", "full_name"})}

    for value in ([employee, user], [user, employee]):
        rows = {type(row): row for row in decode(encode(value, limited=limits))}
        named, full = rows[Employee].user, rows[User]
        assert (named.id, named.full_name) == (7, "An")
        assert {"email", "username", "role"} <= inspect(named).unloaded
        assert (full.email, full.role.name) == ("an@example.com", "teacher")
        assert named is not full
