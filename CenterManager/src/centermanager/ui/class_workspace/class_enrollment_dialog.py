# -*- coding: utf-8 -*-
"""
ClassEnrollmentDialog - enroll/remove student from class.
"""
import logging
from typing import Optional, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QLabel, QLineEdit, QMessageBox, QInputDialog
)

from centermanager.services.class_service import ClassService
from centermanager.services.enrollment_service import EnrollmentError
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.notification import NotificationService
from centermanager.ui.student_workspace.enrollment_pricing_dialog import EnrollmentPricingDialog
from centermanager.core.capabilities import Capability
from centermanager.ui.edit_access import holds, restrict
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine

logger = logging.getLogger(__name__)


class ClassEnrollmentDialog(QDialog):
    enrollment_changed = Signal(int)
    def __init__(
        self,
        class_service: ClassService,
        class_id: int,
        collaboration_manager: CollaborationManager,
        notification_service: NotificationService,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._class_service = class_service
        self._class_id = class_id
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._all_students: List = []
        self._enrolled_ids: List[int] = []
        # What the user entered for a save that the server could not confirm,
        # offered again when the same students are tried again.
        self._unsaved_terms: Optional[tuple[set, Optional[EnrollmentPricingDialog]]] = None
        self._unsaved_restore_reasons: dict[int, str] = {}
        self._unsaved_withdrawal: Optional[tuple[set, str]] = None

        self.setWindowTitle("Manage Students")
        self.setMinimumSize(450, 400)
        self.setModal(True)

        self._setup_ui()
        self._load_data()
        self._update_write_state()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        # Search
        search_layout = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search students...")
        self.search_edit.textChanged.connect(self._filter_students)
        search_layout.addWidget(self.search_edit)
        layout.addLayout(search_layout)

        # Available students
        layout.addWidget(QLabel("Available Students"))
        self.available_list = QListWidget()
        self.available_list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
        layout.addWidget(self.available_list)

        # Buttons
        btn_layout = QHBoxLayout()
        self.enroll_btn = QPushButton("→ Enroll / Restore")
        self.enroll_btn.clicked.connect(self._enroll_selected)
        btn_layout.addStretch()
        btn_layout.addWidget(self.enroll_btn)

        # Enrolled students
        layout.addWidget(QLabel("Enrolled Students"))
        self.enrolled_list = QListWidget()
        self.enrolled_list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
        layout.addWidget(self.enrolled_list)

        self.remove_btn = QPushButton("← Withdraw")
        self.remove_btn.clicked.connect(self._remove_selected)

        self.reconcile_btn = QPushButton("Repair legacy duplicates")
        self.reconcile_btn.clicked.connect(self._repair_legacy_duplicates)

        btn_layout2 = QHBoxLayout()
        btn_layout2.addWidget(self.reconcile_btn)
        btn_layout2.addStretch()
        btn_layout2.addWidget(self.remove_btn)

        layout.addLayout(btn_layout)
        layout.addLayout(btn_layout2)

        self.unsaved_line = UnsavedLine(self)
        layout.addWidget(self.unsaved_line)

        # Done
        done_btn = QPushButton("Done")
        done_btn.clicked.connect(self.accept)
        layout.addWidget(done_btn)

    def _ensure_enrollment_write(self, action: str) -> bool:
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify(f"You must be in WRITE mode to {action}.", "warning")
            return False
        return True

    def _update_write_state(self) -> None:
        enabled = self._collaboration_manager.ensure_write()
        self.enroll_btn.setEnabled(enabled)
        # Whoever may not restore still enrolls students who never left this class.
        restrict(self.enroll_btn, "ClassService.enroll_student")
        self.remove_btn.setEnabled(enabled)
        restrict(self.remove_btn, "ClassService.withdraw_student")
        # The service asks for the override capability on top of the RPC policy.
        self.reconcile_btn.setEnabled(enabled)
        restrict(
            self.reconcile_btn,
            "ClassService.find_legacy_enrollment_duplicates",
            "ClassService.reconcile_legacy_enrollment_duplicate",
            "ClassService.mark_legacy_enrollment_legitimate",
            capability=Capability.TUITION_ENROLLMENT_OVERRIDE.value,
        )

    def _load_data(self) -> None:
        self._all_students = self._class_service.list_active_students()
        class_obj = self._class_service.get_class_with_details(self._class_id)
        self._enrolled_ids = [s.id for s in self._class_service.get_enrolled_students(self._class_id)]
        self._update_lists()

    def _filter_students(self, text: str) -> None:
        self._update_lists(text)

    def _update_lists(self, search_text: str = "") -> None:
        self.available_list.clear()
        self.enrolled_list.clear()

        enrolled_set = set(self._enrolled_ids)

        for s in self._all_students:
            if search_text and search_text.lower() not in s.full_name.lower() and search_text.lower() not in s.student_code.lower():
                continue
            display = f"{s.full_name} ({s.student_code})"
            if s.id in enrolled_set:
                item = QListWidgetItem(display)
                item.setData(Qt.ItemDataRole.UserRole, s.id)
                self.enrolled_list.addItem(item)
            else:
                item = QListWidgetItem(display)
                item.setData(Qt.ItemDataRole.UserRole, s.id)
                self.available_list.addItem(item)

    @staticmethod
    def _select_students(student_list: QListWidget, student_ids: List[int]) -> None:
        for item in map(student_list.item, range(student_list.count())):
            if item.data(Qt.ItemDataRole.UserRole) in student_ids:
                item.setSelected(True)

    def _restore_note(self, enrollment) -> tuple[str, bool]:
        """What restoring would do, and whether it is possible at all."""
        try:
            preview = self._class_service.preview_restore_student(
                self._class_id, enrollment.student_id, enrollment.id
            )
        except EnrollmentError as exc:
            return f"Không thể khôi phục: {exc}", False
        waived = preview["waived_sessions"]
        if not waived:
            return "Khôi phục: không có buổi nào đã dạy trong thời gian nghỉ.", True
        return (
            f"Khôi phục: {len(waived)} buổi đã dạy trong thời gian nghỉ được miễn học phí "
            f"(buổi {', '.join(map(str, waived))}).",
            True,
        )

    def _ask_existing_enrollment_action(self, enrollment) -> str:
        note, can_restore = self._restore_note(enrollment)
        box = QMessageBox(self)
        box.setWindowTitle("Existing Enrollment History")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(
            "This student has a withdrawn Enrollment in this class.\n\n"
            f"Enrollment #{enrollment.id}\n"
            f"Session range: {enrollment.enrolled_from_session or '-'}"
            f"–{enrollment.enrolled_until_session or '-'}\n"
            f"Withdrawn on: {enrollment.end_date or '-'}\n\n"
            "Restore the existing contract if the withdrawal was a mistake. "
            "Create a new Enrollment only for a genuine re-enrollment.\n\n"
            f"{note}"
        )
        restore_btn = box.addButton("Restore existing", QMessageBox.ButtonRole.AcceptRole)
        restore_btn.setEnabled(can_restore)
        new_btn = box.addButton("Create new Enrollment", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is restore_btn:
            return "restore"
        if clicked is new_btn:
            return "new"
        return "cancel"

    def _enroll_selected(self) -> None:
        if not self._ensure_enrollment_write("enroll students"):
            return
        items = self.available_list.selectedItems()
        if not items:
            QMessageBox.warning(self, "Warning", "Please select at least one student.")
            return

        self.unsaved_line.clear()
        student_ids = [item.data(Qt.ItemDataRole.UserRole) for item in items]
        kept_for, pricing = self._unsaved_terms or (set(), None)
        if kept_for != set(student_ids):
            pricing = None
        self._unsaved_terms = None
        not_saved: List[int] = []
        for_manager: List[str] = []

        enrollment_kwargs = None
        for position, student_id in enumerate(student_ids):
            reason = ""
            try:
                candidate = self._class_service.get_latest_restorable_enrollment(
                    self._class_id, student_id
                )
                if candidate is not None and not holds(Capability.ENROLLMENT_MANAGE.value):
                    # A new Enrollment in place of a restore would change the tuition (D-024).
                    for_manager.append(items[position].text())
                    continue
                if candidate is not None:
                    action = self._ask_existing_enrollment_action(candidate)
                    if action == "cancel":
                        continue
                    if action == "restore":
                        reason, accepted = QInputDialog.getText(
                            self,
                            "Restore Enrollment",
                            "Reason for restoring this withdrawn Enrollment:",
                            text=self._unsaved_restore_reasons.pop(student_id, ""),
                        )
                        if not accepted:
                            continue
                        reason = reason.strip()
                        if not reason:
                            QMessageBox.warning(
                                self, "Restore Enrollment", "A restore reason is required."
                            )
                            continue
                        self._class_service.restore_student(
                            self._class_id,
                            student_id,
                            candidate.id,
                            reason=reason,
                        )
                        if student_id not in self._enrolled_ids:
                            self._enrolled_ids.append(student_id)
                        self.enrollment_changed.emit(self._class_id)
                        logger.info("Restored enrollment %s for student %s", candidate.id, student_id)
                        continue

                if enrollment_kwargs is None:
                    if pricing is None:
                        pricing = EnrollmentPricingDialog(
                            self._class_service,
                            self._class_id,
                            parent=self,
                        )
                    if pricing.exec() != QDialog.DialogCode.Accepted:
                        break
                    enrollment_kwargs = pricing.enrollment_kwargs()

                logger.info("Enrolling student %s into class %s", student_id, self._class_id)
                self._class_service.enroll_student(
                    self._class_id,
                    student_id,
                    **enrollment_kwargs,
                )
                if student_id not in self._enrolled_ids:
                    self._enrolled_ids.append(student_id)
                self.enrollment_changed.emit(self._class_id)
                logger.info("Successfully enrolled student %s", student_id)
            except Exception as e:
                logger.exception("Failed to enroll/restore student %s: %s", student_id, e)
                self.unsaved_line.explain(e, "Chưa ghi danh")
                if shown_by_main_window(e):
                    # The other students would only meet the same problem.
                    not_saved = student_ids[position:]
                    self._unsaved_terms = (set(not_saved), pricing)
                    self._unsaved_restore_reasons[student_id] = reason
                    break
                QMessageBox.warning(
                    self, "Enrollment Error", f"Failed to enroll/restore student: {str(e)}"
                )

        if for_manager:
            QMessageBox.information(self, "Cần quản lý xử lý", self._manager_note(for_manager))
        self._update_lists()
        self._select_students(self.available_list, not_saved)

    @staticmethod
    def _manager_note(students: List[str]) -> str:
        names = "\n".join(f"• {student}" for student in students)
        return (
            "Các học sinh sau từng học rồi nghỉ lớp này nên chưa được ghi danh:\n\n"
            f"{names}\n\n"
            "Tài khoản của bạn không có quyền khôi phục ghi danh. Hãy nhờ quản lý "
            "khôi phục ghi danh cũ hoặc tạo ghi danh mới."
        )

    def _repair_legacy_duplicates(self) -> None:
        if not self._ensure_enrollment_write("repair legacy enrollment duplicates"):
            return
        self.unsaved_line.clear()
        try:
            candidates = self._class_service.find_legacy_enrollment_duplicates(
                self._class_id
            )
        except Exception as exc:
            logger.exception("Failed to scan legacy Enrollment duplicates: %s", exc)
            self.unsaved_line.explain(exc, "Chưa kiểm tra được ghi danh trùng")
            if not shown_by_main_window(exc):
                QMessageBox.warning(
                    self,
                    "Legacy Enrollment Repair",
                    f"Could not scan legacy duplicates: {str(exc)}",
                )
            return

        if not candidates:
            QMessageBox.information(
                self,
                "Legacy Enrollment Repair",
                "No unresolved legacy duplicate Enrollment contracts were found for this class.",
            )
            return

        changed = False
        for candidate in candidates:
            blocker_text = (
                "\nBlockers: " + ", ".join(candidate.blockers)
                if candidate.blockers
                else ""
            )
            # None means the server withheld the amount from this user.
            total = candidate.tuition_income_total
            total_text = "—" if total is None else f"{total:,.0f}"
            box = QMessageBox(self)
            box.setWindowTitle("Review legacy Enrollment")
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(
                f"{candidate.student_name}\n"
                f"{candidate.class_name}\n\n"
                f"Active canonical Enrollment #{candidate.canonical_enrollment_id} "
                f"(S{candidate.canonical_range[0]}–S{candidate.canonical_range[1]})\n"
                f"Historical withdrawn Enrollment #{candidate.duplicate_enrollment_id} "
                f"(effective S{candidate.duplicate_effective_range[0]}–"
                f"S{candidate.duplicate_effective_range[1]})\n"
                f"Tuition Income rows to re-attribute: {candidate.tuition_income_count}\n"
                f"Active tuition amount: {total_text}"
                f"{blocker_text}\n\n"
                "Choose Reconcile only if the historical row came from an accidental "
                "remove/add. Choose Keep separate if it is a genuine historical contract."
            )
            reconcile_btn = box.addButton(
                "Reconcile into active",
                QMessageBox.ButtonRole.AcceptRole,
            )
            keep_btn = box.addButton(
                "Keep separate",
                QMessageBox.ButtonRole.ActionRole,
            )
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            clicked = box.clickedButton()
            if clicked is reconcile_btn:
                if candidate.blockers:
                    QMessageBox.warning(
                        self,
                        "Automatic repair blocked",
                        "This Enrollment has immutable tuition history and cannot be "
                        "reconciled automatically:\n"
                        + "\n".join(candidate.blockers),
                    )
                    continue
                reason, accepted = QInputDialog.getText(
                    self,
                    "Reconciliation reason",
                    "Why is this an accidental duplicate?",
                )
                if not accepted:
                    continue
                reason = reason.strip()
                if not reason:
                    QMessageBox.warning(
                        self,
                        "Reconciliation reason",
                        "A reconciliation reason is required.",
                    )
                    continue
                try:
                    moved = self._class_service.reconcile_legacy_enrollment_duplicate(
                        self._class_id,
                        candidate.duplicate_enrollment_id,
                        candidate.canonical_enrollment_id,
                        reason=reason,
                    )
                    changed = True
                    QMessageBox.information(
                        self,
                        "Enrollment reconciled",
                        f"Enrollment #{candidate.duplicate_enrollment_id} was reconciled "
                        f"into #{candidate.canonical_enrollment_id}.\n"
                        f"Re-attributed Tuition Income rows: {len(moved)}.",
                    )
                except Exception as exc:
                    logger.exception("Legacy Enrollment reconciliation failed: %s", exc)
                    self.unsaved_line.explain(exc, "Chưa gộp ghi danh trùng")
                    if not shown_by_main_window(exc):
                        QMessageBox.warning(
                            self,
                            "Reconciliation failed",
                            str(exc),
                        )
            elif clicked is keep_btn:
                reason, accepted = QInputDialog.getText(
                    self,
                    "Keep separate",
                    "Why are these separate legitimate Enrollment contracts?",
                )
                if not accepted:
                    continue
                reason = reason.strip()
                if not reason:
                    QMessageBox.warning(
                        self,
                        "Review reason",
                        "A review reason is required.",
                    )
                    continue
                try:
                    self._class_service.mark_legacy_enrollment_legitimate(
                        self._class_id,
                        candidate.duplicate_enrollment_id,
                        reason=reason,
                    )
                    changed = True
                except Exception as exc:
                    logger.exception("Legacy Enrollment review failed: %s", exc)
                    self.unsaved_line.explain(exc, "Chưa ghi nhận ghi danh riêng")
                    if not shown_by_main_window(exc):
                        QMessageBox.warning(self, "Review failed", str(exc))
            else:
                break

        if changed:
            self.enrollment_changed.emit(self._class_id)
            self._load_data()

    def _remove_selected(self) -> None:
        # Keep the legacy authorization action key stable; the user-facing action is Withdraw.
        if not self._ensure_enrollment_write("remove students"):
            return
        items = self.enrolled_list.selectedItems()
        if not items:
            QMessageBox.warning(self, "Warning", "Please select at least one student.")
            return

        self.unsaved_line.clear()
        student_ids = [item.data(Qt.ItemDataRole.UserRole) for item in items]
        kept_for, kept_reason = self._unsaved_withdrawal or (set(), "")
        self._unsaved_withdrawal = None
        not_saved: List[int] = []

        names = ", ".join(item.text() for item in items)
        answer = QMessageBox.question(
            self,
            "Withdraw from class",
            "This action records a real withdrawal and keeps attendance, tuition, "
            "payment and Enrollment history.\n\n"
            f"Withdraw: {names}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        reason, accepted = QInputDialog.getText(
            self,
            "Withdrawal reason",
            "Reason for withdrawal:",
            text=kept_reason if kept_for == set(student_ids) else "",
        )
        if not accepted:
            return
        reason = reason.strip()
        if not reason:
            QMessageBox.warning(self, "Withdrawal reason", "A withdrawal reason is required.")
            return

        for position, student_id in enumerate(student_ids):
            try:
                logger.info("Withdrawing student %s from class %s", student_id, self._class_id)
                self._class_service.withdraw_student(
                    self._class_id,
                    student_id,
                    reason=reason,
                )
                if student_id in self._enrolled_ids:
                    self._enrolled_ids.remove(student_id)
                self.enrollment_changed.emit(self._class_id)
                logger.info("Successfully withdrew student %s", student_id)
            except Exception as e:
                logger.exception("Failed to withdraw student %s: %s", student_id, e)
                self.unsaved_line.explain(e, "Chưa rút học sinh")
                if shown_by_main_window(e):
                    # The other students would only meet the same problem.
                    not_saved = student_ids[position:]
                    self._unsaved_withdrawal = (set(not_saved), reason)
                    break
                QMessageBox.warning(
                    self, "Withdrawal Error", f"Failed to withdraw student: {str(e)}"
                )

        self._update_lists()
        self._select_students(self.enrolled_list, not_saved)
