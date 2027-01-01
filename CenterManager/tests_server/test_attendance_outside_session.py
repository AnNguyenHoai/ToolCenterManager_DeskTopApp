"""Issue #139 (BUG-042) through the real server: who is missing from a sheet, and why."""

from __future__ import annotations

from test_concurrent_codes import env, seeded_env  # noqa: F401
from test_enrollment_scope import PLANNED, _billed, _class, _enroll, _student, _teach

OUTSIDE = "AttendanceService.get_students_outside_session"
PREVIEW = "ClassService.preview_enrollment_pricing"
SAVE = "AttendanceService.save_session_attendance"


def test_a_contract_that_ran_out_is_named_and_the_next_one_leaves_no_gap(env) -> None:  # noqa: F811
    class_id, lessons = _class(env)
    student, newcomer = _student(env, "Ran Out"), _student(env, "Newcomer")
    old = _enroll(env, student, class_id, enrolled_until_session=3)
    _teach(env, lessons, 1, 2, 3, 4, 5)

    answer = env.rpc("teacher", OUTSIDE, lessons[4])
    assert answer.status_code == 200 and "fee" not in answer.text and "$dec" not in answer.text
    (row,) = env.result("teacher", OUTSIDE, lessons[4])
    assert (row["student_id"], row["student_name"]) == (student, "Ran Out")
    assert (row["reason"], row["warning"]) == ("Hết hợp đồng ở buổi 3", True)

    env.result("reception", "EnrollmentService.complete", old)
    terms = env.result("reception", PREVIEW, class_id, student_ids=[student])
    assert (terms["enrolled_from_session"], terms["taught_sessions"]) == (4, [4, 5])
    mixed = env.result("reception", PREVIEW, class_id, student_ids=[student, newcomer])
    assert (mixed["enrolled_from_session"], mixed["mixed_starts"]) == (6, True)

    renewed = env.result("reception", "ClassService.enroll_student", class_id, student)
    assert (renewed.enrolled_from_session, renewed.enrolled_until_session) == (4, PLANNED)
    assert env.result("teacher", OUTSIDE, lessons[4]) == []
    for number in (4, 5):
        env.result("teacher", SAVE, lessons[number], {student: {"status": "Present"}})
    assert (_billed(env, old), _billed(env, renewed.id)) == ((1, 2, 3), (4, 5))
