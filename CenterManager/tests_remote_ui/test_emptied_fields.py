"""BUG-031 in client-server mode: a field emptied in a form is empty on the server."""

from __future__ import annotations

import pytest

from centermanager.core.based_on import based_on
from centermanager.models.assessment import Assessment
from centermanager.models.session import Session
from centermanager.models.user import User
from centermanager.ui.assessment.assessment_dialog import AssessmentDialog
from centermanager.ui.session.session_dialog import SessionDialog
from test_unsaved_line import _student_page, _user_form

# Per form: the row, how it is opened, its boxes, and the method it calls.
FORMS = {
    "session": (
        Session, "second_session",
        lambda d, key: SessionDialog(
            d.window._session_service, d.ids.class_, key, parent=d.window),
        {"lesson_topic": "topic_edit", "note": "note_edit"}, "title",
        "SessionService.update_session",
    ),
    "assessment": (
        Assessment, "assessment",
        lambda d, key: AssessmentDialog(
            _student_page(d)._assessment_service, d.ids.student, key),
        {"teacher_comment": "comment_edit"}, "overall_score",
        "AssessmentService.update_assessment",
    ),
    "account": (
        User, "target_user", _user_form,
        {"email": "email_edit", "phone": "phone_edit"}, "full_name",
        "PermissionService.update_user",
    ),
}


@pytest.mark.parametrize("name", FORMS)
def test_an_emptied_field_is_empty_on_the_server(desktop, name) -> None:
    model, id_name, open_form, boxes, other, method = FORMS[name]
    window = desktop("admin")
    key = getattr(window.ids, id_name)

    def fill(text: str) -> None:
        form = open_form(window, key)
        for box in boxes.values():
            edit = getattr(form, box)
            (edit.setPlainText if hasattr(edit, "setPlainText") else edit.setText)(text)
        form.save_btn.click()
        assert form.result() == form.DialogCode.Accepted

    def stored() -> dict:
        with window.factory() as db:
            return {field: getattr(db.get(model, key), field) for field in boxes}

    fill("0900000001")
    assert stored() == dict.fromkeys(boxes, "0900000001")
    # A call that does not name the fields leaves them alone.
    service, method_name = method.split(".")
    remote = window.backend.service(service)
    with window.factory() as db:
        row = db.get(model, key)
        with based_on(row):
            getattr(remote, method_name)(key, **{other: 3 if other == "overall_score" else "New"})
    assert stored() == dict.fromkeys(boxes, "0900000001")
    fill("")
    assert stored() == dict.fromkeys(boxes)
