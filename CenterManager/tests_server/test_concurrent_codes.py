"""BUG-011: codes and numbers stay unique when several users add at the same moment."""

from __future__ import annotations

import os
import threading
import time
from collections import Counter

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text

from centermanager.models.class_ import Class
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.repositories.session_repository import SessionRepository
from centermanager.services.exceptions import StudentValidationError
from centermanager.wire import decode, decode_exception
from centermanager_server.app import create_app
from centermanager_server.settings import Settings
from test_rpc_reads import TODAY, _Env
from test_rpc_writes import _Database

WORKERS = 4
ROUNDS = 10
WAIT_SECONDS = 20


@pytest.fixture(scope="module")
def seeded_env():
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for concurrency tests.")
    admin_engine = create_engine(configured_url)
    database = _Database(admin_engine, configured_url)
    try:
        app = create_app(Settings(
            _env_file=None, database_url=database.url,
            jwt_secret="test-only-secret-with-at-least-32-characters",
            min_client_version="1.2.0",
        ))
        with TestClient(app) as client:
            env = _Env(client, database.factory, database.ids)
            # Logging in updates the user row, so log in before the snapshot.
            for username in ("admin", "manager", "finance", "teacher"):
                env.token(username)
            database.snapshot()
            env.database = database
            yield env
    finally:
        database.drop()
        admin_engine.dispose()


@pytest.fixture
def env(seeded_env):
    seeded_env.database.restore()
    return seeded_env


def _at_the_same_time(call) -> list:
    """Responses of WORKERS threads that start each of ROUNDS rounds together."""
    start = threading.Barrier(WORKERS, timeout=WAIT_SECONDS)
    responses, failures = [], []

    def work(worker: int) -> None:
        try:
            for round_ in range(ROUNDS):
                start.wait()
                responses.append(call(worker, round_))
        except Exception as exc:
            failures.append(exc)
            start.abort()

    threads = [threading.Thread(target=work, args=(worker,)) for worker in range(WORKERS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert failures == []
    return responses


def _all_succeeded(responses: list) -> list:
    assert Counter(response.status_code for response in responses) == {200: WORKERS * ROUNDS}
    return [decode(response.json()["result"]) for response in responses]


def test_students_added_at_the_same_time_get_their_own_codes(env) -> None:
    students = _all_succeeded(_at_the_same_time(lambda worker, round_: env.rpc(
        "manager", "StudentService.create_student", f"Student {worker}-{round_}"
    )))

    numbers = sorted(int(student.student_code.removeprefix("HS")) for student in students)
    assert numbers == list(range(numbers[0], numbers[0] + WORKERS * ROUNDS))


def test_lessons_added_to_one_class_at_the_same_time_get_their_own_numbers(env) -> None:
    with env.factory() as db:
        last = db.scalar(select(func.max(Session.session_number)).where(
            Session.class_id == env.ids.class_
        ))

    lessons = _all_succeeded(_at_the_same_time(lambda worker, round_: env.rpc(
        "manager", "SessionService.create_session",
        env.ids.class_, f"Lesson {worker}-{round_}", TODAY,
    )))

    assert sorted(lesson.session_number for lesson in lessons) == list(
        range(last + 1, last + 1 + WORKERS * ROUNDS)
    )


def test_classes_added_at_the_same_time_are_all_saved(env) -> None:
    classes = _all_succeeded(_at_the_same_time(lambda worker, round_: env.rpc(
        "manager", "ClassService.create_class", f"Class {worker}-{round_}"
    )))

    with env.factory() as db:
        saved = dict(db.execute(select(Class.id, Class.name).where(
            Class.name.like("Class %")
        )).all())
    assert saved == {class_.id: class_.name for class_ in classes}
    assert len(saved) == WORKERS * ROUNDS


def test_the_same_code_typed_at_the_same_time_is_a_business_error(env) -> None:
    responses = _at_the_same_time(lambda worker, round_: env.rpc(
        "manager", "StudentService.create_student", f"Student {worker}-{round_}",
        student_code=f"HS{9000 + round_}",
    ))

    assert Counter(response.status_code for response in responses) == {
        200: ROUNDS, 422: (WORKERS - 1) * ROUNDS,
    }
    refused = [response for response in responses if response.status_code == 422]
    for response in refused:
        error = decode_exception(response.json()["error"])
        assert type(error) is StudentValidationError
        assert "already exists" in str(error)
    with env.factory() as db:
        assert db.scalar(select(func.count()).where(Student.student_code.like("HS90__"))) == ROUNDS


def test_a_typed_code_and_an_assigned_code_do_not_collide(env) -> None:
    """Workers 0 and 1 type the code that the others are about to be assigned."""
    with env.factory() as db:
        db.execute(text("UPDATE students SET student_code = 'HS100' WHERE id = :id"),
                   {"id": env.ids.student})
        db.commit()

    responses = _at_the_same_time(lambda worker, round_: env.rpc(
        "manager", "StudentService.create_student", f"Student {worker}-{round_}",
        **({"student_code": f"HS{101 + round_ * 3 + worker}"} if worker < 2 else {}),
    ))

    assert {response.status_code for response in responses} <= {200, 422}
    assert sum(response.status_code == 200 for response in responses) >= 2 * ROUNDS


def test_only_lessons_of_the_same_class_wait_for_each_other(env) -> None:
    done = {env.ids.class_: threading.Event(), env.ids.target_class: threading.Event()}
    statuses = {}

    def add_lesson(class_id: int) -> None:
        statuses[class_id] = env.rpc(
            "manager", "SessionService.create_session", class_id, "Lesson", TODAY
        ).status_code
        done[class_id].set()

    threads = [threading.Thread(target=add_lesson, args=(class_id,)) for class_id in done]
    with env.factory() as other_user:
        # Another user is between reading the last number and saving the lesson.
        SessionRepository(other_user).lock_session_numbers(env.ids.class_)
        try:
            for thread in threads:
                thread.start()
            assert done[env.ids.target_class].wait(WAIT_SECONDS), "another class must not wait"
            deadline = time.monotonic() + WAIT_SECONDS
            while not other_user.scalar(text(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
            )):
                assert time.monotonic() < deadline, "the same class must wait"
                time.sleep(0.02)
            assert not done[env.ids.class_].is_set()
        finally:
            other_user.rollback()
            for thread in threads:
                thread.join(WAIT_SECONDS)
    assert statuses == {env.ids.class_: 200, env.ids.target_class: 200}
