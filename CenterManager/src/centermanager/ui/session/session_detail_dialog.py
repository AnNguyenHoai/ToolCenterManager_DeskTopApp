# -*- coding: utf-8 -*-
"""The one window of a session: title, dates and attendance (FEAT-021).

Notes, highlights, the lesson topic and the session note are no longer shown. They stay
in the database, so nothing here may pass them to the service.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Generator, Iterator
from datetime import time
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDateEdit, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
    QVBoxLayout, QWidget,
)

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog
from centermanager.client import WriteOutcomeUnknown
from centermanager.client.read_ahead import Read
from centermanager.core.based_on import based_on
from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.models.session import Session, SessionStatus, session_title
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.class_service import ClassService
from centermanager.services.exceptions import ConcurrentModificationError
from centermanager.services.session_service import SessionNotFoundError, SessionService
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.components import PrimaryButton, SecondaryButton
from centermanager.ui.design_system.tokens import COLORS, SPACING, STATES
from centermanager.ui.edit_access import can, holds, restrict
from centermanager.ui.new_data_line import NewDataLine
from centermanager.ui.optional_date import OptionalDateEdit, OptionalTimeEdit
from centermanager.ui.record_navigation import SESSION_GONE_TEXT
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT
from centermanager.ui.session.session_attendance_widget import (
    SAVE_METHOD as SAVE_ATTENDANCE, SessionAttendanceWidget,
)
from centermanager.ui.unsaved_line import UnsavedLine

logger = logging.getLogger(__name__)

_CREATE = "SessionService.create_session"
_UPDATE = "SessionService.update_session"
_COMPLETE = "SessionService.complete_scheduled_session"

_DEFAULT_START, _DEFAULT_END = time(8, 0), time(9, 0)

_SCHEDULED = SessionStatus.SCHEDULED.value
_COMPLETED = SessionStatus.COMPLETED.value
_CANCELLED = SessionStatus.CANCELLED.value
_POSTPONED = SessionStatus.POSTPONED.value
STATUS_LABELS = {
    _SCHEDULED: "Đã lên lịch",
    _COMPLETED: "Đã hoàn thành",
    _CANCELLED: "Đã hủy",
    _POSTPONED: "Đã hoãn",
}

_INFO = "thông tin buổi học"
_SHEET = "điểm danh"

# The question before the status is changed: the button in the menu, the title, the text.
_STATUS_CHANGES = {
    _CANCELLED: (
        "Hủy buổi…", "Hủy buổi học",
        "Hủy buổi này? Buổi đã hủy không mở lại được; muốn dạy lại thì tạo buổi mới.\n\n"
        "Buổi hủy không tính học phí. Các ghi danh đang học được cộng thêm một buổi ở cuối.",
    ),
    _POSTPONED: (
        "Hoãn buổi…", "Hoãn buổi học",
        "Hoãn buổi này? Buổi hoãn không điểm danh được và chưa tính học phí. "
        "Khi có lịch dạy lại, hãy chuyển buổi về “Đã lên lịch”.",
    ),
    _SCHEDULED: (
        "Chuyển về “Đã lên lịch”…", "Chuyển về “Đã lên lịch”",
        "Chuyển buổi này về “Đã lên lịch”? Buổi chưa hoàn thành thì chưa tính học phí.",
    ),
}
_OFFERED_CHANGES = {
    _SCHEDULED: (_POSTPONED, _CANCELLED),
    _POSTPONED: (_SCHEDULED, _CANCELLED),
    _COMPLETED: (_SCHEDULED, _CANCELLED),
    _CANCELLED: (),
}


class SessionDetailDialog(AppDialog):
    """Opens a session, or an empty form for a new one of ``class_id``."""

    SHOWN_AREAS = frozenset({DataArea.SESSIONS, DataArea.ENROLLMENTS})

    session_updated = Signal()  # something was saved

    def __init__(
        self,
        session_service: SessionService,
        class_service: ClassService,
        attendance_service: AttendanceService,
        session_id: Optional[int] = None,
        *,
        class_id: Optional[int] = None,
        write_guard: Optional[Callable[[], bool]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        """``write_guard`` tells whether the app may write now.

        Without one the session is only looked at, as in an archived class.
        """
        super().__init__(parent)
        self._session_service = session_service
        self._attendance_service = attendance_service
        self._session_id = session_id
        self._class_id = class_id
        self._write_guard = write_guard
        self._is_new = session_id is None
        self._session: Optional[Session] = None
        self._shown_info: tuple = ()  # what the fields showed after they were filled

        self.setModal(True)
        self._setup_ui(class_service)
        if self._is_new:
            self._show_new()
        else:
            self._load()

    # ---- The window ----

    def _setup_ui(self, class_service: ClassService) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*[SPACING["md"]] * 4)
        layout.setSpacing(SPACING["sm"])

        fields = QHBoxLayout()
        fields.setSpacing(SPACING["sm"])
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Tiêu đề buổi học")
        self._add_field(fields, "Tiêu đề *", self.title_edit, stretch=1)
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd/MM/yyyy")
        self._add_field(fields, "Ngày *", self.date_edit)
        self.start_time_edit = OptionalTimeEdit(suggest=_DEFAULT_START)
        self._add_field(fields, "Giờ bắt đầu", self.start_time_edit)
        self.end_time_edit = OptionalTimeEdit(suggest=_DEFAULT_END)
        self._add_field(fields, "Giờ kết thúc", self.end_time_edit)
        # Only a session that was taught has one (BUG-039).
        self.actual_date_edit = OptionalDateEdit(
            suggest=lambda: self.date_edit.date().toPython(), clearable=False
        )
        self.actual_date_field = self._add_field(
            fields, "Ngày dạy thực tế", self.actual_date_edit
        )
        layout.addLayout(fields)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.attendance_widget = SessionAttendanceWidget(
            self._attendance_service, class_service, self, write_guard=self._write_guard
        )
        self.attendance_widget.roster_changed.connect(self._on_roster_changed)
        layout.addWidget(self.attendance_widget, 1)

        # What the last press of a button did, and what it did not.
        self.result_label = QLabel()
        self.result_label.setWordWrap(True)
        self.result_label.hide()
        layout.addWidget(self.result_label)
        self.unsaved_line = UnsavedLine(self, reload=self.load_new_version)
        layout.addWidget(self.unsaved_line)
        self.new_data_line = NewDataLine(
            self, has_unsaved_input=self.has_unsaved_input, reload=self.load_new_version,
        )
        layout.addWidget(self.new_data_line)

        footer = QHBoxLayout()
        footer.setSpacing(SPACING["sm"])
        self.more_btn = SecondaryButton("Khác")
        self.more_menu = QMenu(self.more_btn)
        self.status_actions = {}
        for status, (text, _title, _question) in _STATUS_CHANGES.items():
            action = self.more_menu.addAction(text)
            action.triggered.connect(
                lambda _checked=False, status=status: self._change_status(status)
            )
            self.status_actions[status] = action
        self.more_btn.setMenu(self.more_menu)
        footer.addWidget(self.more_btn)
        footer.addStretch()
        self.save_btn = SecondaryButton("Lưu")
        self.save_btn.clicked.connect(lambda: self._save())
        footer.addWidget(self.save_btn)
        self.complete_btn = PrimaryButton("Lưu và hoàn thành buổi")
        self.complete_btn.clicked.connect(lambda: self._save(complete=True))
        footer.addWidget(self.complete_btn)
        self.close_btn = SecondaryButton("Đóng")
        self.close_btn.clicked.connect(self.reject)
        footer.addWidget(self.close_btn)
        for button in (self.more_btn, self.save_btn, self.complete_btn, self.close_btn):
            button.setAutoDefault(False)  # Enter in a field must not save
        layout.addLayout(footer)
        self.date_edit.dateChanged.connect(self._show_status)

    @staticmethod
    def _add_field(row: QHBoxLayout, text: str, widget: QWidget, stretch: int = 0) -> QWidget:
        field = QWidget()
        column = QVBoxLayout(field)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        label = QLabel(text)
        set_role(label, "quiet")
        label.setBuddy(widget)
        column.addWidget(label)
        column.addWidget(widget)
        row.addWidget(field, stretch)
        return field

    # ---- Reading ----

    def _show_new(self) -> None:
        self.setWindowTitle("Buổi học mới")
        self.setMinimumWidth(720)
        self.attendance_widget.hide()
        self.status_label.hide()
        self.actual_date_field.hide()
        self.date_edit.setDate(get_clock().today())
        self.start_time_edit.set_value(_DEFAULT_START)
        self.end_time_edit.set_value(_DEFAULT_END)
        self._shown_info = self._entered_info()
        self._refresh_access()

    @staticmethod
    def reads(session_service, attendance_service, session_id: int) -> Iterator[list[Read]]:
        """What the constructor reads for an existing session."""
        yield [
            Read(session_service, "get_session", session_id),
            Read(attendance_service, "get_session_sheet", session_id),
        ]

    def _load(self) -> None:
        self.setWindowTitle("Buổi học")
        self.setMinimumSize(720, 480)
        self.resize(920, 640)
        try:
            self._read()
        except SessionNotFoundError:
            QMessageBox.warning(self, "Không mở được buổi học", SESSION_GONE_TEXT)
            close_unloaded(self)
        except Exception as exc:
            logger.exception("Could not open session %s", self._session_id)
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Không mở được buổi học", str(exc))
            close_unloaded(self)

    def _read(self) -> None:
        """Read first and then replace everything, so that a failure loses nothing."""
        session = self._session_service.get_session(self._session_id)
        sheet = self._attendance_service.get_session_sheet(self._session_id)
        self._show_session(session)
        self._show_sheet(sheet)
        self.new_data_line.hide()

    def load_new_version(self) -> None:
        self._read()
        self.unsaved_line.clear()
        self.result_label.hide()

    def is_loaded(self) -> bool:
        return self._is_new or self._session is not None

    def _show_session(self, session: Session) -> None:
        self._session = session
        self._class_id = session.class_id
        self.setWindowTitle(
            f"Buổi học #{session.session_number}"
            + ("" if self._write_guard is not None else " (chỉ xem)")
        )
        self.title_edit.setText(session_title(session))
        self.title_edit.setCursorPosition(0)
        self.date_edit.setDate(session.scheduled_date)
        self.start_time_edit.set_value(session.start_time)
        self.end_time_edit.set_value(session.end_time)
        today = get_clock().today()
        taught = session.status == _COMPLETED
        actual = session.actual_date if taught else None
        # A stored date is shown as it is, also a wrong one in the future.
        self.actual_date_edit.setMaximumDate(max(today, actual or today))
        self.actual_date_edit.set_value(actual)
        self.actual_date_field.setVisible(taught)
        self._shown_info = self._entered_info()
        self._show_status()

    def _show_sheet(self, sheet: Dict[str, Any]) -> None:
        self.attendance_widget.show_sheet(self._session_id, self._class_id, sheet)
        self._refresh_access()

    def _show_status(self, *_date) -> None:
        if self._session is None:
            return
        status = self._session.status
        text, look = STATUS_LABELS.get(status, status), "info"
        if status == _COMPLETED:
            look = "success"
        elif status == _CANCELLED:
            text, look = f"{text}. Buổi này không tính học phí và không điểm danh được.", "danger"
        elif status == _POSTPONED:
            text, look = f"{text}. Chuyển về “Đã lên lịch” để điểm danh.", "warning"
        elif not self._day_reached():
            text += ". Chưa tới ngày học nên chưa hoàn thành được."
        elif self.date_edit.date().toPython() < get_clock().today():
            text = f"{text}. Buổi đã qua nhưng chưa hoàn thành nên chưa tính học phí."
            look = "warning"
        self.status_label.setText(f"Buổi #{self._session.session_number} · {text}")
        self.status_label.setStyleSheet(
            f"padding: 6px; border-radius: 4px; background: {STATES[look]['background']}; "
            f"color: {COLORS['text_primary']};"
        )
        self._refresh_access()

    def _day_reached(self) -> bool:
        return self.date_edit.date().toPython() <= get_clock().today()

    # ---- Who may do what ----

    def _may_write_now(self) -> bool:
        return self._write_guard is not None and self._write_guard()

    def _info_permission(self) -> tuple:
        if self._is_new:
            return _CREATE, Capability.LESSON_CREATE
        return _UPDATE, Capability.LESSON_UPDATE

    def _may_edit_info(self) -> bool:
        method, capability = self._info_permission()
        return self._may_write_now() and can(method) and holds(capability.value)

    def _refresh_access(self) -> None:
        editing = self._write_guard is not None
        info = self._may_edit_info()
        for widget in self._info_widgets():
            widget.setEnabled(info)
        self.attendance_widget.refresh_access()

        self.save_btn.setVisible(editing)
        self.save_btn.setEnabled(info or self.attendance_widget.may_edit())
        if not (can(SAVE_ATTENDANCE) and holds(Capability.ATTENDANCE_CREATE.value)):
            method, capability = self._info_permission()
            restrict(self.save_btn, method, needs=capability.value)

        status = self._session.status if self._session is not None else None
        self.complete_btn.setVisible(editing and status == _SCHEDULED)
        self.complete_btn.setEnabled(self._may_write_now() and self._day_reached())
        restrict(self.complete_btn, _COMPLETE, needs=Capability.LESSON_UPDATE.value)

        offered = _OFFERED_CHANGES.get(status, ())
        for target, action in self.status_actions.items():
            action.setVisible(target in offered)
        self.more_btn.setVisible(editing and bool(offered))
        self.more_btn.setEnabled(self._may_write_now())
        restrict(self.more_btn, _UPDATE, needs=Capability.LESSON_UPDATE.value)

    # ---- What was entered ----

    def _info_widgets(self) -> List[QWidget]:
        return [
            self.title_edit, self.date_edit, self.start_time_edit, self.end_time_edit,
            self.actual_date_edit,
        ]

    def _entered_info(self) -> tuple:
        return (
            self.title_edit.text().strip(), self.date_edit.date().toPython(),
            self.start_time_edit.value(), self.end_time_edit.value(),
            self.actual_date_edit.value(),
        )

    def _changed_info(self) -> Dict[str, Any]:
        """The fields to send: an untouched one keeps what the database holds."""
        title, scheduled, start, end, actual = self._entered_info()
        old_title, old_scheduled, old_start, old_end, old_actual = self._shown_info
        changed: Dict[str, Any] = {}
        if title != old_title:
            changed["title"] = title
        if scheduled != old_scheduled:
            changed["scheduled_date"] = scheduled
        if (start, end) != (old_start, old_end):
            changed.update(start_time=start, end_time=end)
        if actual != old_actual:
            changed["actual_date"] = actual
        return changed

    def has_unsaved_input(self) -> bool:
        return self.is_loaded() and (
            self._entered_info() != self._shown_info or self.attendance_widget.has_unsaved_input()
        )

    def _problem(self) -> Optional[str]:
        """Checked before anything is saved, so that a typing error saves nothing."""
        title, _scheduled, start, end, _actual = self._entered_info()
        changed = self._changed_info()
        if not title and (self._is_new or "title" in changed):
            return "Hãy nhập tiêu đề buổi học."
        if self._is_new or "start_time" in changed:
            if start is None or end is None:
                return "Hãy nhập cả giờ bắt đầu và giờ kết thúc."
            if start >= end:
                return "Giờ bắt đầu phải trước giờ kết thúc."
        return self.attendance_widget.problem()

    # ---- Saving ----

    @in_background("Đang lưu…", done="Đã lưu")
    def _save(self, *, complete: bool = False) -> None:
        self.unsaved_line.clear()
        self.result_label.hide()
        refusal = "Chưa hoàn thành buổi" if complete else "Chưa lưu"
        problem = self._problem()
        if problem:
            QMessageBox.warning(self, refusal, problem)
            return
        if not self._still_may_write(refusal):
            return
        if self._is_new:
            yield from self._create()
            return
        if complete and not (yield from self._confirm_completion()):
            return
        moved = "scheduled_date" in self._changed_info()
        saved: List[str] = []
        # Each part that is saved becomes the new starting point, so that pressing the
        # button again after a failure sends only the rest.
        done = (
            (yield from self._save_info(saved, complete))
            and (yield from self._save_sheet(saved, complete))
            and (not complete or (yield from self._complete(saved)))
        )
        if saved or (complete and done):
            self.session_updated.emit()
        if done:
            if moved and not complete:  # the completion has read the sheet again already
                yield from self._read_sheet_again()
            sentences = [f"Đã lưu {' và '.join(saved)}."] if saved else []
            if complete:
                sentences.append("Đã hoàn thành buổi học.")
            self._show_result(" ".join(sentences) or "Không có thay đổi để lưu.")

    def _still_may_write(self, title: str) -> bool:
        if self._may_write_now():
            return True
        self._refresh_access()
        QMessageBox.warning(self, title, "Bấm “Start Editing” ở cửa sổ chính rồi mở lại buổi học.")
        return False

    # The steps of the handlers; ``yield from`` them.

    def _create(self) -> Generator:
        title, scheduled, start, end, _actual = self._entered_info()
        try:
            yield lambda: self._session_service.create_session(
                class_id=self._class_id, title=title, scheduled_date=scheduled,
                start_time=start, end_time=end,
            )
        except Exception as exc:
            logger.exception("Could not create a session")
            self._report(exc, None, "Chưa lưu", [])
            return
        self.session_updated.emit()
        self.accept()

    def _update(self, **changes: Any) -> Generator[Any, Any, Session]:
        with based_on(self._session):
            return (yield lambda: self._session_service.update_session(
                session_id=self._session_id, **changes
            ))

    def _save_info(self, saved: List[str], complete: bool) -> Generator[Any, Any, bool]:
        changed = self._changed_info()
        if not changed:
            return True
        try:
            session = yield from self._update(**changed)
        except Exception as exc:
            logger.exception("Could not save session %s", self._session_id)
            left = [_SHEET] if self.attendance_widget.has_unsaved_input() else []
            self._report(exc, _INFO, "Chưa lưu", saved, left, complete)
            return False
        saved.append(_INFO)
        self._show_session(session)
        return True

    def _save_sheet(self, saved: List[str], complete: bool) -> Generator[Any, Any, bool]:
        if not self.attendance_widget.has_unsaved_input():
            return True
        try:
            yield from self.attendance_widget.save()
        except Exception as exc:
            logger.exception("Could not save the attendance of session %s", self._session_id)
            self._report(exc, _SHEET, "Chưa lưu điểm danh", saved, [_SHEET], complete)
            return False
        saved.append(_SHEET)
        return True

    def _complete(self, saved: List[str]) -> Generator[Any, Any, bool]:
        try:
            session = yield lambda: self._session_service.complete_scheduled_session(self._session_id)
        except Exception as exc:
            logger.exception("Could not complete session %s", self._session_id)
            self._report(exc, None, "Chưa hoàn thành buổi", saved, [], True)
            return False
        self._show_session(session)
        yield from self._read_sheet_again()
        return True

    def _confirm_completion(self) -> Generator[Any, Any, bool]:
        """Ask with the session as it is stored now, before anything is saved."""
        title = "Chưa hoàn thành buổi"
        try:
            current = yield lambda: self._session_service.get_session(self._session_id)
        except Exception as exc:
            logger.exception("Could not read session %s before its completion", self._session_id)
            self._report(exc, None, title, [], [], True)
            return False
        if current.updated_at != self._session.updated_at:
            if self._changed_info():
                self._report(ConcurrentModificationError(), None, title, [], [], True)
                return False
            self._show_session(current)
        if current.status != _SCHEDULED:
            self.new_data_line.announce()
            QMessageBox.warning(
                self, title,
                f"Người khác đã chuyển buổi này sang “{STATUS_LABELS[current.status]}”.",
            )
            return False
        if not self._day_reached():
            QMessageBox.warning(self, title, "Chưa tới ngày học nên chưa hoàn thành được.")
            return False
        unmarked = len(self.attendance_widget.unmarked_students())
        return self._ask(
            "Hoàn thành buổi học",
            f"Buổi #{current.session_number} ngày {self.date_edit.date().toPython():%d/%m/%Y} "
            "đã dạy xong? Học phí của buổi được tính khi buổi hoàn thành."
            + (
                f"\n\n⚠ Còn {unmarked} học sinh chưa điểm danh. Các em vẫn có thể bị tính học phí."
                if unmarked else ""
            ),
        )

    @in_background("Đang lưu…", done="Đã lưu")
    def _change_status(self, status: str) -> None:
        self.unsaved_line.clear()
        self.result_label.hide()
        _text, title, question = _STATUS_CHANGES[status]
        if self.has_unsaved_input():
            QMessageBox.information(
                self, title, "Hãy lưu nội dung đang nhập trước, hoặc đóng cửa sổ để bỏ đi."
            )
            return
        if not self._still_may_write(title) or not self._ask(title, question):
            return
        try:
            session = yield from self._update(status=status)
        except Exception as exc:
            logger.exception("Could not change the status of session %s", self._session_id)
            self._report(exc, None, "Chưa đổi trạng thái buổi", [])
            return
        self._show_session(session)
        yield from self._read_sheet_again()
        self.session_updated.emit()
        self._show_result(f"Đã chuyển buổi sang “{STATUS_LABELS[status]}”.")

    def _ask(self, title: str, question: str) -> bool:
        return QMessageBox.question(
            self, title, question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    def _read_sheet_again(self) -> Generator:
        """Another status can change the roster and who may edit it."""
        try:
            sheet = yield lambda: self._attendance_service.get_session_sheet(self._session_id)
            self._show_sheet(sheet)
        except Exception:
            # The status was saved, so this is no failure of what the user asked for.
            logger.exception("Could not read the attendance sheet again")
            self.new_data_line.announce()

    @in_background()
    def _on_roster_changed(self) -> None:
        self.session_updated.emit()
        yield from self._read_sheet_again()

    # ---- What happened ----

    def _report(
        self, error: Exception, part: Optional[str], action: str, saved: List[str],
        left: Optional[List[str]] = None, complete: bool = False,
    ) -> None:
        """Say what went wrong and exactly which parts are saved.

        ``part`` is what the failed call was to save, ``left`` what was not sent.
        """
        uncertain = isinstance(error, WriteOutcomeUnknown)
        not_saved = [item for item in left or [] if not (uncertain and item == part)]
        sentences = []
        if saved:
            sentences.append(f"Đã lưu {' và '.join(saved)}.")
        if saved or (uncertain and (not_saved or complete)):
            if uncertain and part:
                sentences.append(f"Chưa chắc đã lưu {part}.")
            if not_saved:
                sentences.append(f"Chưa lưu {' và '.join(not_saved)}.")
            if complete:
                sentences.append(
                    "Chưa chắc buổi đã hoàn thành." if uncertain and not part
                    else "Buổi chưa hoàn thành."
                )
        if sentences:
            self._show_result(" ".join(sentences), look="warning")
        plain = action == "Chưa lưu" and not complete
        if self.unsaved_line.explain(error, None if plain else action):
            return
        reason = (
            OUTCOME_UNKNOWN_TEXT if uncertain
            else "Danh sách học sinh hoặc trạng thái của buổi có thể đã thay đổi. "
            f"Hãy đóng rồi mở lại buổi học.\n\nChi tiết: {error}"
            if part == _SHEET and isinstance(error, ValueError) else str(error)
        )
        done = " ".join(sentences)
        QMessageBox.warning(self, action, f"{done}\n\n{reason}" if done else reason)

    def _show_result(self, text: str, look: str = "success") -> None:
        self.result_label.setText(text)
        self.result_label.setStyleSheet(
            f"padding: 6px; border-radius: 4px; background: {STATES[look]['background']}; "
            f"color: {COLORS['text_primary']};"
        )
        self.result_label.show()

    # ---- Closing ----

    def reject(self) -> None:
        """Also for Esc and the close button of the window, which call this."""
        if self.has_unsaved_input() and not self._ask(
            "Chưa lưu buổi học", "Nội dung vừa nhập chưa được lưu và sẽ mất. Vẫn đóng cửa sổ?"
        ):
            return
        super().reject()


__all__ = ["STATUS_LABELS", "SessionDetailDialog"]
