"""TECH-106g (D-016): a user without finance.view never receives a payment amount.

Every allowlisted method is scanned, so a new method is covered as soon as it
has the parity or write case that the other test modules demand.
"""

from __future__ import annotations

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select

from centermanager.core.capabilities import Capability
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_transfer import EnrollmentTransfer
from centermanager.models.income import Income
from centermanager.models.timeline_event import TimelineEvent
from centermanager.services.enrollment_transfer_service import EnrollmentTransferValidationError
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.services.tuition_adjustment_service import (
    RefundExceedsAvailableError,
    TuitionAdjustmentValidationError,
)
from centermanager.wire import decode, decode_exception, encode
from centermanager_server.app import create_app
from centermanager_server.rpc.registry import RPC_METHODS, Requires
from centermanager_server.settings import Settings
from admin_cases import EXPECTED_ADMIN_ONLY
from test_rpc_reads import PARITY_CASES, READ_METHODS, TODAY, _Env
from test_rpc_writes import ALLOWED_ROLES, DOMAIN_ERRORS, WRITE_CASES, _Database

# Roles seeded without finance.view, and a custom role holding everything else.
LIMITED_USERS = ("teacher", "reception", "without_finance_view")
# Holds enrollment.manage, which the roles without finance.view do not have (D-024).
MOVER = "without_finance_view"
# Digits that appear in no price, date or id of the fixture.
TUITION, DUPLICATE_TUITION, OTHER_INCOME = Decimal("7654321"), Decimal("543219"), Decimal("8765432")
EDITED_INCOME = Decimal("9876543")
MONEY_EVENTS = {"IncomeCreated", "IncomeUpdated", "IncomeDeleted", "TuitionCollected"}

PREVIEW = "EnrollmentTransferService.preview"
TRANSFER = "EnrollmentTransferService.transfer"
TIMELINE = "TimelineService.get_student_timeline"
DUPLICATES = "ClassService.find_legacy_enrollment_duplicates"


def _finance_only(name: str) -> bool:
    service, method = name.split(".")
    policy = RPC_METHODS[service][method]
    return isinstance(policy, Requires) and Capability.FINANCE_VIEW in policy.capabilities


SCANNED_READS = sorted(name for name in READ_METHODS if not _finance_only(name))
FINANCE_READS = sorted(name for name in READ_METHODS if _finance_only(name))
SCANNED_WRITES = sorted(name for name in WRITE_CASES if not _finance_only(name))
REFUND = "TuitionAdjustmentService.refund"


class _MoneyEnv(_Env):
    def __init__(self, client: TestClient, database: _Database) -> None:
        super().__init__(client, database.factory, database.ids)
        self.database = database
        self.secrets: set[str] = set()

    def leaks(self, text: str) -> set[str]:
        """Secret amounts found in a response, whatever their formatting."""
        # 7,654,321.0000 and 7654321 are the same amount.
        digits = re.sub(r"(?<=\d)[,._ ](?=\d{3})", "", text)
        return {secret for secret in self.secrets if secret in digits}


def _seed_money(env: _MoneyEnv) -> set[str]:
    """Add payments through IncomeService, which also writes their timeline events."""
    ids = env.ids

    def income(method: str, *args, **kwargs):
        return env.direct("admin", f"IncomeService.{method}", *args, **kwargs)

    with env.factory() as db:
        duplicate_student = db.get(Enrollment, ids.duplicate_enrollment).student_id
    common = {"payment_method": "CASH", "payment_date": ids.lesson_day,
              "invoice_status": "INVOICED"}
    income("create_income", TUITION, "Tuition", student_id=ids.student, class_id=ids.class_,
           enrollment_id=ids.enrollment, **common)
    other = income("create_income", OTHER_INCOME, "Tuition", student_id=ids.student,
                   class_id=ids.class_, enrollment_id=ids.enrollment, **common)
    income("update_income", other.id, amount=EDITED_INCOME)
    income("delete_income", other.id)
    with env.factory.begin() as db:
        db.add(Income(
            student_id=duplicate_student, class_id=ids.class_,
            enrollment_id=ids.duplicate_enrollment, amount=DUPLICATE_TUITION,
            income_type="Tuition", status="ACTIVE", **common,
        ))
        db.add(TimelineEvent(
            student_id=ids.student, event_type="TuitionCollected", title="Tuition Collected",
            description=f"Collected {TUITION:,.0f} VND",
            metadata_json=json.dumps({"amount": str(TUITION)}),
        ))
    preview = env.direct("admin", PREVIEW, ids.enrollment, ids.target_class)
    credit = preview["available_prepaid_credit"]
    assert credit > 0
    return {
        str(int(amount))
        for amount in (TUITION, DUPLICATE_TUITION, OTHER_INCOME, EDITED_INCOME, credit)
    }


@pytest.fixture(scope="module")
def money_env():
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for RPC money tests.")
    admin_engine = create_engine(configured_url)
    database = None
    try:
        database = _Database(admin_engine, configured_url)
        app = create_app(Settings(
            _env_file=None, database_url=database.url,
            jwt_secret="test-only-secret-with-at-least-32-characters",
            min_client_version="1.2.0",
        ))
        with TestClient(app) as client:
            env = _MoneyEnv(client, database)
            env.secrets = _seed_money(env)
            roster = env.result(
                "admin", "AttendanceService.get_roster_for_session", env.ids.second_session
            )
            env.ids.second_roster = [student.id for student in roster]
            env.ids.full_class = env.ids.target_class
            # Logging in updates the user row, so log in before the snapshot.
            for username in ("admin", "manager", *LIMITED_USERS):
                env.token(username)
            database.snapshot()
            yield env
    finally:
        if database is not None:
            database.drop()
        admin_engine.dispose()


@pytest.fixture
def env(money_env):
    money_env.database.restore()
    return money_env


# --- Scan ---------------------------------------------------------------------


def test_the_scan_recognizes_amounts_for_a_finance_user(env) -> None:
    """Otherwise a scan that finds nothing would prove nothing."""
    ids = env.ids
    for name, args in (
        (TIMELINE, (ids.student,)),
        (DUPLICATES, (ids.class_,)),
        (PREVIEW, (ids.enrollment, ids.target_class)),
    ):
        assert env.leaks(env.rpc("manager", name, *args).text), name
    too_much = env.rpc("manager", TRANSFER, ids.enrollment, ids.target_class,
                       transferred_credit=Decimal("99999999"), reason="Level")
    assert too_much.status_code == 422
    assert env.leaks(too_much.text)


@pytest.mark.parametrize("username", LIMITED_USERS)
@pytest.mark.parametrize("name", SCANNED_READS)
def test_no_read_returns_an_amount(env, name: str, username: str) -> None:
    args, kwargs = PARITY_CASES[name](env.ids)
    response = env.rpc(username, name, *args, **kwargs)
    # Limited roles may lack other capabilities; the custom role has all that a role can have.
    allowed = username == "without_finance_view" and name not in EXPECTED_ADMIN_ONLY
    assert response.status_code == 200 or not allowed, response.text
    assert env.leaks(response.text) == set()


@pytest.mark.parametrize("username", LIMITED_USERS)
def test_every_finance_read_is_refused_without_finance_view(env, username: str) -> None:
    """Whatever else the user holds, such as finance.settlement.view."""
    assert "FinancialSettlementService.get_preview" in FINANCE_READS
    for name in FINANCE_READS:
        args, kwargs = PARITY_CASES[name](env.ids)
        response = env.rpc(username, name, *args, **kwargs)
        assert response.status_code == 403, name
        assert env.leaks(response.text) == set(), name


def test_no_read_returns_an_amount_after_a_transfer_or_an_archive(env) -> None:
    """Both leave rows that hold money: the transfer record and the settlement."""
    cases = {name: PARITY_CASES[name](env.ids) for name in SCANNED_READS}
    env.result("manager", TRANSFER, env.ids.enrollment, env.ids.target_class,
               transfer_all_credit=True, reason="Level")

    def scan() -> None:
        for name, (args, kwargs) in cases.items():
            response = env.rpc("without_finance_view", name, *args, **kwargs)
            assert env.leaks(response.text) == set(), name

    scan()
    env.result("manager", "ClassService.archive_class", env.ids.class_)
    scan()


@pytest.mark.parametrize("username", LIMITED_USERS)
@pytest.mark.parametrize("name", SCANNED_WRITES)
def test_no_write_returns_an_amount(env, name: str, username: str) -> None:
    args, kwargs = WRITE_CASES[name](env.ids)
    response = env.rpc(username, name, *args, **kwargs)
    if username in ALLOWED_ROLES[name]:
        assert response.status_code == 200, response.text
    assert env.leaks(response.text) == set()


@pytest.mark.parametrize("username", LIMITED_USERS)
def test_no_error_quotes_an_amount(env, username: str) -> None:
    for name, case, _status, _error in DOMAIN_ERRORS:
        if name not in SCANNED_WRITES:
            continue
        args, kwargs = case(env.ids)
        response = env.rpc(username, name, *args, **kwargs)
        assert env.leaks(response.text) == set(), name


@pytest.mark.parametrize("prepaid_only", [False, True])
@pytest.mark.parametrize("by_origin", [False, True])
def test_a_refused_refund_quotes_the_available_amount_only_with_finance_view(
    env, by_origin, prepaid_only
) -> None:
    ids = env.ids
    refundable = env.direct("admin", "TuitionAdjustmentService.preview", ids.enrollment)
    details = {"reason": "Too much", "idempotency_key": "refund-9", "prepaid_only": prepaid_only}
    if by_origin:
        details["origin_income_id"] = ids.income
    else:
        details["invoice_status"] = "INVOICED"
    args = (ids.enrollment, Decimal("99999999"), "CASH", TODAY)

    full = env.rpc("manager", REFUND, *args, **details)
    limited = env.rpc("without_finance_view", REFUND, *args, **details)

    assert (full.status_code, limited.status_code) == (422, 422)
    assert type(decode_exception(full.json()["error"])) is RefundExceedsAvailableError
    with env.factory() as db:
        origin = db.get(Income, ids.income).amount
    available = origin if by_origin else refundable["refundable_amount"]
    assert str(available.quantize(Decimal("0.01"))) in full.text
    error = decode_exception(limited.json()["error"])
    assert type(error) is TuitionAdjustmentValidationError
    assert not re.search(r"\d", str(error))
    assert env.database.fingerprint() == env.database.seeded


def test_a_refund_stops_at_the_tuition_not_yet_learned(env) -> None:
    """BUG-025 (D-021): the same limit for every role, and nothing turns it off."""
    ids = env.ids
    with env.factory() as db:
        paid = sum(db.scalars(select(Income.amount).where(
            Income.enrollment_id == ids.enrollment, Income.status == "ACTIVE",
            Income.deleted_at.is_(None),
        )))
    learned = Decimal("300000")  # three lessons of 100,000
    refundable = env.result(
        "manager", "TuitionAdjustmentService.preview", ids.enrollment
    )["refundable_amount"]
    assert type(refundable) is Decimal and refundable == paid - learned

    for username in ("admin", "manager"):
        for prepaid_only in (False, True):
            response = env.rpc(
                username, REFUND, ids.enrollment, refundable + 1, "CASH", TODAY,
                reason="Too much", idempotency_key="over", prepaid_only=prepaid_only,
                invoice_status="INVOICED",
            )
            assert response.status_code == 422, response.text
            assert "RefundExceedsAvailableError" in response.text
    assert env.database.fingerprint() == env.database.seeded

    env.result("manager", REFUND, ids.enrollment, refundable, "CASH", TODAY,
               reason="Stops", idempotency_key="all", invoice_status="INVOICED")
    again = env.rpc("manager", REFUND, ids.enrollment, Decimal("0.01"), "CASH", TODAY,
                    reason="Stops", idempotency_key="more", invoice_status="INVOICED")
    assert again.status_code == 422, again.text


def test_two_refunds_at_once_stay_within_the_limit(env) -> None:
    ids = env.ids
    preview = "TuitionAdjustmentService.preview"
    refundable = env.result("manager", preview, ids.enrollment)["refundable_amount"]
    part = (refundable * Decimal("0.6")).quantize(Decimal("0.01"))
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(
            lambda key: env.rpc("manager", REFUND, ids.enrollment, part, "CASH", TODAY,
                                reason="Stops", idempotency_key=key, invoice_status="INVOICED"),
            ("first", "second"),
        ))
    assert sorted(answer.status_code for answer in answers) == [200, 422]
    left = env.result("manager", preview, ids.enrollment)["refundable_amount"]
    assert left == refundable - part


# --- Withheld values --------------------------------------------------------------


def test_timeline_keeps_the_event_but_not_its_details(env) -> None:
    full = env.result("manager", TIMELINE, env.ids.student)
    limited = env.result("teacher", TIMELINE, env.ids.student)

    assert {event.event_type for event in full} >= MONEY_EVENTS
    assert [
        (event.id, event.event_type, event.title, event.created_at, event.created_by)
        for event in limited
    ] == [
        (event.id, event.event_type, event.title, event.created_at, event.created_by)
        for event in full
    ]
    for event, original in zip(limited, full, strict=True):
        if event.event_type in MONEY_EVENTS:
            assert original.description
            assert event.description is None and event.metadata_json is None
        else:
            assert encode(event) == encode(original)


def test_duplicates_keep_the_payment_count(env) -> None:
    full = env.result("manager", DUPLICATES, env.ids.class_)
    limited = env.result("teacher", DUPLICATES, env.ids.class_)
    assert [item.tuition_income_total for item in full] == [DUPLICATE_TUITION]
    assert [item.tuition_income_total for item in limited] == [None]
    assert [item.tuition_income_count for item in limited] == [1]


def test_transfer_preview_keeps_the_target_contract(env) -> None:
    args = (env.ids.enrollment, env.ids.target_class)
    full = env.result("manager", PREVIEW, *args)
    withheld = {"source_balance": None, "available_prepaid_credit": None}
    assert env.result("reception", PREVIEW, *args) == {**full, **withheld}


def test_the_kept_discount_is_shown_and_saved_without_finance_view(env) -> None:
    """BUG-024: a class price is no payment, and the discount needs no new approval."""
    with env.factory.begin() as db:
        db.get(Enrollment, env.ids.enrollment).discount_amount = Decimal("250000")  # 25%
    args = (env.ids.enrollment, env.ids.target_class)
    preview = env.result("reception", PREVIEW, *args)
    assert preview["agreed_course_fee"] == Decimal("800000")
    assert preview["discount_amount"] == Decimal("200000")
    assert preview["net_course_fee"] == Decimal("600000")
    assert preview["source_balance"] is None and preview["source_fee_overridden"] is False
    env.result(MOVER, TRANSFER, *args, transfer_all_credit=True, reason="Level")
    with env.factory() as db:
        moved = db.scalars(select(EnrollmentTransfer)).one().target_enrollment
        assert moved.discount_amount == Decimal("200000")
        assert moved.discount_reason == f"giữ từ ghi danh #{env.ids.enrollment}"


def test_withholding_does_not_change_the_stored_rows(env) -> None:
    before = env.database.fingerprint()
    env.result("teacher", TIMELINE, env.ids.student)
    env.result("teacher", DUPLICATES, env.ids.class_)
    assert env.database.fingerprint() == before
    env.result(MOVER, TRANSFER, env.ids.enrollment, env.ids.target_class,
               transfer_all_credit=True, reason="Level")
    with env.factory() as db:
        stored = db.scalars(select(EnrollmentTransfer)).one()
        assert stored.transferred_credit > 0 > stored.source_balance_before


# --- Transferring the whole credit ----------------------------------------------------


def _transfer_all(env, username: str, **extra):
    return env.rpc(username, TRANSFER, env.ids.enrollment, env.ids.target_class,
                   transfer_all_credit=True, reason="Level", **extra)


def _debts(env) -> str:
    """Everything Outstanding reports for the student, across both contracts."""
    summary = env.direct("admin", "OutstandingService.get_student_summary", env.ids.student)
    return json.dumps(encode(summary), sort_keys=True)


def test_a_user_without_finance_view_moves_the_same_credit_as_a_manager(env) -> None:
    args = (env.ids.enrollment, env.ids.target_class)
    credit = env.result("manager", PREVIEW, *args)["available_prepaid_credit"]
    untouched = _debts(env)
    chosen = env.result("manager", TRANSFER, *args, transferred_credit=credit, reason="Level")
    assert chosen.transferred_credit == credit
    expected = _debts(env)
    assert expected != untouched

    env.database.restore()
    response = _transfer_all(env, MOVER)
    assert response.status_code == 200, response.text
    moved = decode(response.json()["result"])
    assert moved.transferred_credit is None and moved.source_balance_before is None
    assert moved.transferred_cash is None
    assert _debts(env) == expected
    with env.factory() as db:
        assert db.scalars(select(EnrollmentTransfer.transferred_credit)).all() == [credit]
        assert db.scalars(select(EnrollmentTransfer.transferred_cash)).all() == [chosen.transferred_cash]
        assert chosen.transferred_cash is not None


def test_a_student_without_credit_transfers_nothing(env) -> None:
    with env.factory.begin() as db:
        for income in db.scalars(
            select(Income).where(Income.enrollment_id == env.ids.enrollment)
        ):
            db.delete(income)
    assert _transfer_all(env, MOVER).status_code == 200
    with env.factory() as db:
        stored = db.scalars(select(EnrollmentTransfer)).one()
        assert stored.transferred_credit == 0 < stored.source_balance_before


@pytest.mark.parametrize("arguments", [
    {}, {"transferred_credit": Decimal("0")}, {"transferred_credit": Decimal("1")},
    {"transferred_credit": Decimal("99999999")},
    {"transfer_all_credit": True, "transferred_credit": Decimal("1")},
    {"transfer_all_credit": 1}, {"transfer_all_credit": False},
])
def test_choosing_an_amount_needs_finance_view(env, arguments) -> None:
    for username in LIMITED_USERS:
        response = env.rpc(username, TRANSFER, env.ids.enrollment, env.ids.target_class,
                           reason="Level", **arguments)
        assert response.status_code == 403, response.text
        assert isinstance(decode_exception(response.json()["error"]), PermissionDeniedError)
        assert env.leaks(response.text) == set()
    assert env.database.fingerprint() == env.database.seeded


def test_an_amount_and_the_whole_credit_exclude_each_other(env) -> None:
    response = env.rpc("manager", TRANSFER, env.ids.enrollment, env.ids.target_class,
                       transfer_all_credit=True, transferred_credit=Decimal("1"), reason="Level")
    assert response.status_code == 422
    assert isinstance(
        decode_exception(response.json()["error"]), EnrollmentTransferValidationError
    )
    assert env.database.fingerprint() == env.database.seeded


def test_parallel_transfers_move_the_credit_once(env) -> None:
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: _transfer_all(env, MOVER), range(2)))
    assert [response.status_code for response in responses] == [200, 200]
    assert len({decode(response.json()["result"]).id for response in responses}) == 1
    with env.factory() as db:
        assert db.scalar(select(func.count()).select_from(EnrollmentTransfer)) == 1
        assert db.scalar(select(func.count()).select_from(Enrollment).where(
            Enrollment.student_id == env.ids.student, Enrollment.status == "ACTIVE",
        )) == 1


def test_a_different_transfer_of_the_same_enrollment_is_refused(env) -> None:
    assert _transfer_all(env, MOVER).status_code == 200
    other = env.rpc(MOVER, TRANSFER, env.ids.enrollment, env.ids.target_class,
                    transfer_all_credit=True, reason="Another reason")
    assert other.status_code == 422
    assert isinstance(
        decode_exception(other.json()["error"]), EnrollmentTransferValidationError
    )
    assert env.leaks(other.text) == set()


# --- Archiving --------------------------------------------------------------------


def test_archiving_needs_finance_view_and_restoring_does_not(env) -> None:
    username = "without_finance_view"  # holds class.delete
    for name in ("ClassService.preview_archive_class", "ClassService.archive_class"):
        response = env.rpc(username, name, env.ids.class_)
        assert response.status_code == 403, response.text
    assert env.database.fingerprint() == env.database.seeded
    restored = env.rpc(username, "ClassService.restore_class", env.ids.archived_class)
    assert restored.status_code == 200, restored.text
