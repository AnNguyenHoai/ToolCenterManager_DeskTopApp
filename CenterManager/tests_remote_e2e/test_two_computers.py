"""Two users work at the same moment; every change carries its own user."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import select

from centermanager.models.audit_log import AuditLog
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.student import Student
from centermanager.models.timeline_event import TimelineEvent
from centermanager.models.user import User
from test_rpc_reads import PASSWORD

HERE = Path(__file__).resolve().parent
USERS = ("manager", "teacher")
ROUNDS = 3


def _line(computer: subprocess.Popen, log: Path) -> str:
    line = computer.stdout.readline().strip()
    assert line, log.read_text(errors="replace")[-4000:]
    return line


def test_each_change_belongs_to_the_user_who_made_it(server, database, tmp_path) -> None:
    with database.factory() as db:
        class_id = db.scalar(select(Class.id).where(Class.name == "CLS002"))
    logs = {user: tmp_path / f"{user}.log" for user in USERS}
    computers: dict[str, subprocess.Popen] = {}
    try:
        for user in USERS:
            with logs[user].open("w") as log:
                computers[user] = subprocess.Popen(
                    [sys.executable, str(HERE / "second_computer.py"), server.url, user,
                     PASSWORD, str(ROUNDS), str(class_id)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True,
                    env={**os.environ, "PYTHONPATH": str(HERE.parent / "src"),
                         "QT_QPA_PLATFORM": "offscreen"},
                )
        def ready(user: str) -> None:
            assert _line(computers[user], logs[user]) == "READY"

        def go(user: str) -> None:
            computers[user].stdin.write("GO\n")
            computers[user].stdin.flush()

        for user in USERS:
            ready(user)
        for _round in range(ROUNDS):
            # One after the other: two students added at the same instant get the
            # same code until TECH-109 adds the lock of AD-07.
            for user in USERS:
                go(user)
                ready(user)
            for user in USERS:
                go(user)
            for user in USERS:
                ready(user)
        for user in USERS:
            go(user)
        results = {}
        for user, computer in computers.items():
            line = _line(computer, logs[user])
            results[user] = json.loads(line.removeprefix("RESULT "))
            assert computer.wait(30) == 0, logs[user].read_text(errors="replace")[-4000:]
    finally:
        for computer in computers.values():
            if computer.poll() is None:
                computer.kill()
            computer.communicate()

    for user in USERS:
        assert "DetachedInstanceError" not in logs[user].read_text(errors="replace")
        assert results[user]["boxes"] == []
    totals = {result["total"] for result in results.values()}
    assert len(totals) == 1, "both see the students of both"

    with database.factory() as db:
        user_ids = dict(db.execute(select(User.username, User.id)).all())
        for user in USERS:
            students = db.scalars(
                select(Student.id).where(Student.full_name.like(f"By {user} %"))
            ).all()
            assert len(students) == ROUNDS
            timeline = db.scalars(
                select(TimelineEvent).where(TimelineEvent.student_id.in_(students))
            ).all()
            assert {event.student_id for event in timeline} == set(students)
            assert {event.created_by for event in timeline} == {user}

            enrollments = db.scalars(
                select(Enrollment.id).where(Enrollment.student_id.in_(students))
            ).all()
            assert len(enrollments) == ROUNDS
            audit = db.scalars(select(AuditLog).where(
                AuditLog.entity_type == "enrollment",
                AuditLog.entity_id.in_([str(item) for item in enrollments]),
            )).all()
            assert {item.entity_id for item in audit} == {str(item) for item in enrollments}
            assert {(item.actor_id, item.actor_name) for item in audit} == {
                (user_ids[user], user)
            }
