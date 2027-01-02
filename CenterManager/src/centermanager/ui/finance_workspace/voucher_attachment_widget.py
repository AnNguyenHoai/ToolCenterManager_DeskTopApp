# -*- coding: utf-8 -*-
"""Optional accounting vouchers for Income/Expense (FEAT-004, PO decision D-009)."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, List, Optional

from PySide6.QtWidgets import (
    QFileDialog, QGroupBox, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)
from PySide6.QtCore import Qt

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog, button_row
from centermanager.ui.background_action import fill_when_read, in_background
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.file_transfer import (
    SAVE_AS_LABEL, FileTransfer, NotOpenedError, can_repeat,
    open_with_system, opens_directly, upload_error_text,
)
from centermanager.ui.photo_files import shrink_large_photo
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.unsaved_line import unsaved_text

logger = logging.getLogger(__name__)

_HINT = "PDF, PNG, JPG · tối đa 5 MB/file · tối đa 5 file."
FILE_FILTER = "Chứng từ (*.pdf *.png *.jpg *.jpeg)"


class VoucherAttachmentWidget(QGroupBox):
    """List/add/open/hide vouchers for one Income or Expense.

    ``entity_id is None`` (new record): selected files are kept as pending and
    uploaded by :meth:`commit_pending` after the record has been saved.
    """

    def __init__(
        self,
        attachment_service,
        entity_type: str,
        entity_id: Optional[int] = None,
        can_modify: bool = True,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("Chứng từ kế toán (tùy chọn)", parent)
        self._service = attachment_service
        self._entity_type = entity_type
        self._entity_id = entity_id
        self._can_modify = can_modify
        self._pending: List[tuple[str, str]] = []  # (prepared path, original name)
        self._attachments = []

        layout = QVBoxLayout(self)
        self.hint = QLabel(_HINT, self)
        set_role(self.hint, "quiet")
        layout.addWidget(self.hint)
        self.list_widget = QListWidget(self)
        self.list_widget.setMaximumHeight(92)
        self.list_widget.itemDoubleClicked.connect(lambda _item: self._open_selected())
        layout.addWidget(self.list_widget)

        buttons = QHBoxLayout()
        self.add_btn = QPushButton("Thêm chứng từ…", self)
        self.open_btn = QPushButton("Mở", self)
        self.save_as_btn = QPushButton(SAVE_AS_LABEL, self)
        self.save_as_btn.setVisible(server_mode())
        self.remove_btn = QPushButton("Ẩn", self)
        for button in (self.add_btn, self.open_btn, self.save_as_btn, self.remove_btn):
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.transfer = FileTransfer(self, title="Chứng từ")
        self.transfer.busy_changed.connect(lambda _busy: self._set_buttons())
        layout.addWidget(self.transfer)
        self.add_btn.clicked.connect(self._choose_files)
        self.open_btn.clicked.connect(self._open_selected)
        self.save_as_btn.clicked.connect(self._save_selected_as)
        self.remove_btn.clicked.connect(self._remove_selected)
        self.list_widget.currentItemChanged.connect(lambda *_items: self._set_buttons())
        self.reload()

    # ---- state -------------------------------------------------------------

    def has_pending(self) -> bool:
        return bool(self._pending)

    def _count(self) -> int:
        return len(self._attachments) + len(self._pending)

    def reload(self) -> None:
        attachments, hint = [], _HINT
        if self._entity_id is not None:
            try:
                attachments = list(self._service.list_attachments(self._entity_type, self._entity_id))
            except Exception as exc:
                logger.exception("Failed to load vouchers")
                reason = unsaved_text(exc, "Không tải được chứng từ") if (
                    shown_by_main_window(exc)
                ) else f"Không tải được chứng từ: {exc}"
                hint = reason
        self._attachments = attachments
        self.hint.setText(hint)
        self._show_list()

    def _show_list(self) -> None:
        self.list_widget.clear()
        for attachment in self._attachments:
            item = QListWidgetItem(f"{attachment.original_filename}  ({attachment.size_bytes / 1024:.0f} KB)")
            item.setData(Qt.ItemDataRole.UserRole, ("saved", attachment))
            self.list_widget.addItem(item)
        for path, name in self._pending:
            item = QListWidgetItem(f"{name}  (chờ lưu)")
            item.setData(Qt.ItemDataRole.UserRole, ("pending", path))
            self.list_widget.addItem(item)
        self.list_widget.setVisible(self._count() > 0)
        self._set_buttons()

    def _set_buttons(self) -> None:
        free = not self.transfer.busy
        self.add_btn.setEnabled(
            free and self._can_modify and self._count() < self._service.MAX_FILES_PER_RECORD
        )
        self.remove_btn.setEnabled(free and self._can_modify and self._count() > 0)
        self.open_btn.setEnabled(free and self._count() > 0)
        if not server_mode():
            return
        kind, value = self._selected() or (None, None)
        self.save_as_btn.setEnabled(free and kind == "saved")
        if kind == "saved":
            restrict(self.remove_btn, "FinanceAttachmentService.remove_attachment")
            self.open_btn.setEnabled(free and opens_directly(value.original_filename))

    # ---- actions -----------------------------------------------------------

    def _choose_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Chọn chứng từ", "", FILE_FILTER)
        if paths:
            self.add_files(paths)

    def add_files(self, paths) -> List[str]:
        """Validate and add files; returns user-facing error messages.

        In server mode the files of a saved record are pending until they are sent.
        """
        errors = []
        pending = self._entity_id is None or server_mode()
        for path in paths:
            name = Path(path).name
            if self._count() >= self._service.MAX_FILES_PER_RECORD:
                errors.append(f"{name}: mỗi khoản tối đa 5 chứng từ.")
                continue
            prepared = shrink_large_photo(path)
            try:
                self._service.inspect_file(prepared)
                if pending:
                    self._pending.append((prepared, name))
                else:
                    self._service.add_attachment(self._entity_type, self._entity_id, prepared, original_filename=name)
            except Exception as exc:
                errors.append(f"{name}: {exc}")
            self._show_list() if pending else self.reload()
        if errors:
            QMessageBox.warning(self, "Chứng từ", "\n".join(errors))
        if self._entity_id is not None and self._pending:
            self.send_pending(self._entity_id)
        return errors

    def send_pending(
        self, entity_id: int, *, saved: str = "", on_complete: Optional[Callable[[], None]] = None
    ) -> None:
        """Send the pending files to the server in the background, one after the other.

        Those that could not be sent stay pending; the line says which and why, after
        ``saved``. A form whose record is saved is closed by ``on_complete``.
        """
        self._entity_id = entity_id
        waiting = list(self._pending)
        service, entity_type = self._service, self._entity_type

        def send() -> List[tuple[tuple[str, str], Optional[Exception]]]:
            """The files that are not sent, with the error or None if not tried."""
            unsent = []
            for index, (path, name) in enumerate(waiting):
                try:
                    service.add_attachment(entity_type, entity_id, path, original_filename=name)
                except Exception as exc:
                    unsent.append(((path, name), exc))
                    if can_repeat(exc):  # the next file would meet the same problem
                        unsent.extend((file, None) for file in waiting[index + 1:])
                        break
            return unsent

        def done(unsent) -> None:
            # A form keeps a refused file for the user to decide. Here nobody saves again.
            repeatable = [file for file, error in unsent if error is None or can_repeat(error)]
            self._pending = (
                repeatable if on_complete is None else [file for file, _error in unsent]
            )
            if not unsent and on_complete is not None:
                on_complete()
                return
            fill_when_read(self, self.reload)
            if not unsent:
                return
            self.transfer.show_problem(
                "\n".join(filter(None, (saved, _unsent_text(unsent)))),
                (lambda: self.send_pending(entity_id, saved=saved, on_complete=on_complete))
                if repeatable else None,
            )

        def closed(_error, unsent) -> None:
            if unsent:
                QMessageBox.warning(None, "Chứng từ", "\n".join(filter(None, (
                    saved, _unsent_text(unsent), "Mở lại chứng từ của khoản này để thêm file còn thiếu."
                ))))

        self.transfer.run(
            f"Đang tải lên {len(waiting)} chứng từ…", send, done, lambda _error: None,
            orphaned=closed,
        )

    def commit_pending(self, entity_id: int) -> List[str]:
        """Attach pending files with local data after the record was saved."""
        self._entity_id = entity_id
        errors = []
        failed = []
        for path, name in list(self._pending):
            try:
                self._service.add_attachment(
                    self._entity_type, entity_id, path, original_filename=name
                )
            except Exception as exc:
                errors.append(f"{name}: {exc}")
                failed.append((path, name))
        # FIN-04: never silently discard failed vouchers. A retry resumes
        # the original Income/Expense command using its stable submission key
        # and attempts only the remaining files.
        self._pending = failed
        self.reload()
        return errors

    def _selected(self):
        item = self.list_widget.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _open_selected(self) -> None:
        selected = self._selected()
        if selected is None:
            return
        kind, value = selected
        if kind == "saved":
            self.transfer.open(value.original_filename, self._fetch(value))
            return
        try:
            open_with_system(Path(value))
        except NotOpenedError as exc:
            QMessageBox.warning(self, "Chứng từ", str(exc))

    def _save_selected_as(self) -> None:
        kind, value = self._selected() or (None, None)
        if kind == "saved":
            self.transfer.save_as(value.original_filename, self._fetch(value))

    def _fetch(self, attachment):
        return lambda: self._service.open_attachment(self._entity_type, attachment.id)

    @in_background("Đang xóa…", done="Đã xóa")
    def _remove_selected(self) -> None:
        selected = self._selected()
        if selected is None:
            return
        kind, value = selected
        if kind == "pending":
            self._pending = [(path, name) for path, name in self._pending if path != value]
            self._show_list()
            return
        answer = QMessageBox.question(
            self, "Ẩn chứng từ",
            "Ẩn chứng từ này khỏi khoản? File vẫn được lưu trữ để đối soát.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            yield lambda: self._service.remove_attachment(value.id)
        except Exception as exc:
            if shown_by_main_window(exc):
                self.transfer.show_problem(unsaved_text(exc, "Chưa ẩn được chứng từ"))
            else:
                QMessageBox.warning(self, "Chứng từ", str(exc))
        yield self.reload


def _unsent_text(unsent) -> str:
    lines = [upload_error_text(error, f"“{name}”") for (_, name), error in unsent if error]
    untried = [f"“{name}”" for (_, name), error in unsent if error is None]
    if untried:
        lines.append(f"Chưa gửi: {', '.join(untried)}.")
    return "\n".join(lines)


class VoucherAttachmentDialog(AppDialog):
    """Stand-alone voucher manager (also for settled periods, D-009)."""

    def __init__(self, attachment_service, entity_type: str, entity_id: int,
                 title: str = "Chứng từ", can_modify: bool = True,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        self.widget = VoucherAttachmentWidget(
            attachment_service, entity_type, entity_id, can_modify=can_modify, parent=self
        )
        layout.addWidget(self.widget)
        close_btn = QPushButton("Đóng", self)
        close_btn.clicked.connect(self.accept)
        layout.addLayout(button_row(close_btn))
