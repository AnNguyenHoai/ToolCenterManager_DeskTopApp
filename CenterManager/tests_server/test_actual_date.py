"""BUG-039 (Issue #123) on the server: the actual date belongs to a taught session only."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from centermanager.models.session import Session
from centermanager.services.session_service import SessionValidationError
from centermanager.wire import decode_exception
from test_concurrent_codes import env, seeded_env  # noqa: F401
from test_rpc_reads import TODAY

MADE_UP = date(2000, 1, 1)


def _lesson(env, scheduled: date) -> int:  # noqa: F811
    return env.result(
        "teacher", "SessionService.create_session", env.ids.class_, "New lesson", scheduled).id


def _stored(env, key: int) -> tuple:  # noqa: F811
    with env.factory() as db:
        row = db.get(Session, key)
        return row.status, row.scheduled_date, row.actual_date


@pytest.mark.parametrize(("values", "message"), [
    ({"actual_date": TODAY}, "Chỉ buổi đã hoàn thành"),
    ({"status": "Completed", "actual_date": MADE_UP}, "không được trước 01/01/2020"),
    ({"status": "Completed", "actual_date": TODAY + timedelta(days=1)}, "tương lai"),
    ({"status": "Completed", "scheduled_date": TODAY + timedelta(days=1)}, "chưa tới"),
])
def test_the_server_refuses_a_wrong_actual_date(env, values, message) -> None:  # noqa: F811
    key = _lesson(env, TODAY)
    response = env.rpc("teacher", "SessionService.update_session", key, **values)
    assert response.status_code == 422, response.text
    error = decode_exception(response.json()["error"])
    assert isinstance(error, SessionValidationError) and message in str(error)
    assert _stored(env, key) == ("Scheduled", TODAY, None)


def test_completing_replaces_a_made_up_date(env) -> None:  # noqa: F811
    day = TODAY - timedelta(days=2)
    key = _lesson(env, day)
    with env.factory.begin() as db:
        db.get(Session, key).actual_date = MADE_UP
    env.result("teacher", "SessionService.complete_scheduled_session", key)
    assert _stored(env, key) == ("Completed", day, day)


def test_the_diagnostics_list_suspect_dates_on_postgresql(env) -> None:  # noqa: F811
    day = TODAY - timedelta(days=30)
    dates = [MADE_UP, day - timedelta(days=8), day + timedelta(days=8),
             day - timedelta(days=7), day + timedelta(days=7), None]
    keys = [_lesson(env, day) for _ in dates]
    with env.factory.begin() as db:
        for key, actual in zip(keys, dates):
            row = db.get(Session, key)
            row.status, row.actual_date = "Completed", actual
    page = env.result(
        "finance", "FinanceDiagnosticsService.get_findings", as_of_date=TODAY, rule_id="D14")
    assert (page.state, page.total_count) == ("OK", 3)
    assert [item.entity_id for item in page.findings] == keys[:3]
    assert "01/01/2000" in page.findings[0].evidence
