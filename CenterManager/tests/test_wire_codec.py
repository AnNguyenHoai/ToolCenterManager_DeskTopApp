"""TECH-105a acceptance tests for centermanager.wire."""
from __future__ import annotations

import ast
from datetime import date, datetime, time, timezone, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import DetachedInstanceError

from centermanager.models.class_ import Class
from centermanager.models.parent import Parent, RelationshipType
from centermanager.models.student import Student
from centermanager.services.exceptions import StudentNotFoundError
from centermanager.services.finance_ledger_guard import FinancePeriodClosedError
from centermanager.services.income_service import IncomeValidationError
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


def test_rejects_non_string_dictionary_keys():
    with pytest.raises(WireEncodeError):
        encode({1: "invalid"})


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
