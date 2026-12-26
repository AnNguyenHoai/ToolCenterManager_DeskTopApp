"""Issue #127: "Enroll in class" on the real student profile, local mode, for a former student."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QInputDialog, QMessageBox, QPushButton

from centermanager.events.event_bus import EventBus
from centermanager.models.enrollment import Enrollment
from centermanager.services.assessment_service import AssessmentService
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.finance_period_service import FinancePeriodService
from centermanager.services.income_service import IncomeService
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.parent_service import ParentService
from centermanager.services.permission_service import PermissionService
from centermanager.services.session_note_service import SessionNoteService
from centermanager.services.session_service import SessionService
from centermanager.services.student_highlight_service import StudentHighlightService
from centermanager.services.student_note_service import StudentNoteService
from centermanager.services.student_service import StudentService
from centermanager.services.student_summary_service import StudentSummaryService
from centermanager.services.timeline_service import TimelineService
from centermanager.services.tuition_adjustment_service import TuitionAdjustmentService
from centermanager.ui.student_workspace.enrollment_pricing_dialog import EnrollmentPricingDialog
from centermanager.ui.student_workspace.student_detail_page import StudentDetailPage
from tests.test_feat_010_enrollment_permission import _as, _rows, center  # noqa: F401


@pytest.fixture
def profile(center, qapplication_session, monkeypatch, tmp_path):  # noqa: F811
    """Press "Enroll in class" as ``role`` and answer what is asked."""
    factory, bus = center.factory, EventBus()
    timeline = TimelineService(factory)
    students = StudentService(factory, attachments_root=tmp_path)
    sessions, permissions = SessionService(factory), PermissionService(factory)
    parents, assessments = ParentService(factory), AssessmentService(factory)
    pages: list[StudentDetailPage] = []

    def press(role: str, answer: str = "", reason: tuple[str, bool] = ("By mistake", True), pricing: bool = True):
        seen = SimpleNamespace(told=[], asked=[], priced=[], feedback=[])
        page = StudentDetailPage(
            students, parents, timeline, assessments,
            StudentSummaryService(students, parents, assessments, timeline, factory), sessions,
            SessionNoteService(factory, sessions), StudentHighlightService(factory, sessions, bus),
            StudentNoteService(factory), SimpleNamespace(get_documents_for_student=lambda _id: []),
            IncomeService(session_factory=factory, student_service=students, class_service=center.classes,
                          timeline_service=timeline, permission_service=permissions),
            center.classes, center.enrollments, permissions, OutstandingService(factory),
            AttendanceService(factory, timeline, permissions), None, FinancePeriodService(factory),
            TuitionAdjustmentService(factory), center.transfers, None,
            SimpleNamespace(ensure_write=lambda: True, is_write_mode=lambda: True),
        )
        pages.append(page)
        widget = page.enrollment_widget
        widget._feedback.feedback_requested.connect(seen.feedback.append)

        def choose(box) -> int:
            buttons = {item.text().replace("&", ""): item for item in box.findChildren(QPushButton)}
            seen.asked.append(box.text())
            buttons[answer].click()
            return 0

        def terms(dialog) -> int:
            seen.priced.append(dialog._class_id)
            if not pricing:
                dialog.reject()
            else:
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
            return dialog.result()

        monkeypatch.setattr(QMessageBox, "information", lambda _p, title, text: seen.told.append((title, text)))
        monkeypatch.setattr(QMessageBox, "warning", lambda _p, title, text: seen.told.append((title, text)))
        monkeypatch.setattr(QMessageBox, "exec", choose)
        monkeypatch.setattr(QInputDialog, "getText", lambda *_a, **_k: reason)
        monkeypatch.setattr(EnrollmentPricingDialog, "exec", terms)
        with _as(center, role):
            page.load_student(center.students[2])
            page.set_write_enabled(True)
            page.tab_widget.setCurrentWidget(page.enrollment_tab)
            page.show()
            QApplication.processEvents()
            widget.class_combo.setCurrentIndex(widget.class_combo.findData(center.one))
            assert widget.enroll_btn.isEnabled()
            widget.enroll_btn.click()
        return seen

    yield press
    for page in pages:
        page.close()
        page.deleteLater()


def _statuses(center) -> list[str]:  # noqa: F811
    with center.factory() as db:
        rows = db.query(Enrollment).filter_by(student_id=center.students[2], class_id=center.one)
        return [row.status for row in rows.order_by(Enrollment.id)]


@pytest.mark.parametrize("role", ["reception", "teacher", "helper"])
def test_others_are_referred_to_a_manager_before_the_terms(center, profile, role) -> None:  # noqa: F811
    before = _rows(center)
    seen = profile(role)
    (shown,) = seen.feedback
    assert shown.title == "Cần quản lý xử lý"
    assert "nghỉ lớp ONE" in shown.message and "nhờ quản lý" in shown.message
    assert "enrollment.manage" not in shown.message
    assert seen.told == seen.asked == seen.priced == [] and _rows(center) == before


@pytest.mark.parametrize("role", ["manager", "deputy"])
def test_the_old_enrollment_is_restored(center, profile, role) -> None:  # noqa: F811
    seen = profile(role, "Restore existing")
    assert len(seen.asked) == 1 and "không có buổi nào đã dạy" in seen.asked[0]
    assert seen.priced == [] and _statuses(center) == ["ACTIVE"]
    assert [item.message for item in seen.feedback] == ["Enrollment restored"]


@pytest.mark.parametrize("role", ["manager", "deputy"])
def test_a_new_enrollment_is_made_on_purpose(center, profile, role) -> None:  # noqa: F811
    seen = profile(role, "Create new Enrollment")
    assert seen.priced == [center.one] and _statuses(center) == ["WITHDRAWN", "ACTIVE"]
    assert [item.message for item in seen.feedback] == ["Student enrolled"]


@pytest.mark.parametrize("options", [
    {"answer": "Cancel"},
    {"answer": "Restore existing", "reason": ("", False)},
    {"answer": "Restore existing", "reason": ("   ", True)},
    {"answer": "Create new Enrollment", "pricing": False},
], ids=["question", "reason", "no reason", "terms"])
def test_cancelling_saves_nothing(center, profile, options) -> None:  # noqa: F811
    before = _rows(center)
    seen = profile("manager", **options)
    assert _rows(center) == before and seen.feedback == []
    assert bool(seen.told) is (options.get("reason") == ("   ", True))


def test_a_refusal_of_the_service_names_no_permission(center, profile, monkeypatch) -> None:  # noqa: F811
    """The student was withdrawn after the screen had looked."""
    monkeypatch.setattr(center.classes, "get_latest_restorable_enrollment", lambda *_args: None)
    before = _rows(center)
    seen = profile("reception")
    (shown,) = seen.feedback
    assert shown.title == "Cần quản lý xử lý" and "nhờ quản lý" in shown.message
    assert "enrollment.manage" not in shown.message
    assert seen.priced == [center.one] and _rows(center) == before
