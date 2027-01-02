# -*- coding: utf-8 -*-
"""Open, save and add the files of a record, on this computer or on the server.

With local data a file is opened or copied at once and an error is shown in a box. In
server mode it travels in the background: this line says what is going on, and what
became of it if it failed. There is one line per screen and one transfer at a time.
An export in server mode is a transfer too: its content comes from the server.
"""
from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QWidget,
)

from centermanager.client import WriteOutcomeUnknown
from centermanager.client.progress import watch_progress
from centermanager.core.private_files import private_files
from centermanager.core.stored_files import (
    StorageFullError,
    StoredFile,
    StoredFileError,
    file_type_of,
    store_file,
    windows_file_name,
)
from centermanager.ui.background import run_in_background
from centermanager.ui.design_system.tokens import SPACING, STATES, TYPOGRAPHY
from centermanager.ui.edit_access import server_mode
from centermanager.ui.remote_errors import connection_error_text
from centermanager.ui.unsaved_line import unsaved_text

logger = logging.getLogger(__name__)

SAVE_AS_LABEL = "Lưu thành…"
RETRY_LABEL = "Thử lại"
ONLY_SAVE_TEXT = "Loại file này không mở trực tiếp từ máy chủ được. Hãy bấm Lưu thành…"


class NotOpenedError(Exception):
    """The file is here, but nothing opens it; the text is for the user."""


def opens_directly(file_name: str) -> bool:
    """Whether a file from the server may be handed to Windows.

    Old records can hold any type, also programs. Those are only saved on request.
    """
    return not server_mode() or file_type_of(file_name) is not None


def open_with_system(path: Path) -> None:
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        raise NotOpenedError("Máy này không có ứng dụng để mở loại file này.")


def can_repeat(error: Exception) -> bool:
    """Whether the same request can succeed later without another choice of the user."""
    return isinstance(error, StorageFullError) or connection_error_text(error) is not None


def upload_error_text(error: Exception, what: str, button: str = RETRY_LABEL) -> str:
    if isinstance(error, WriteOutcomeUnknown):
        return (
            f"Chưa chắc đã lưu {what}: mất kết nối khi đang chờ máy chủ trả lời. "
            f"Bấm {button} để gửi lại; file không bị lưu hai lần."
        )
    return error_text(error, f"Chưa tải lên được {what}")


def error_text(error: Exception, action: str) -> str:
    """``action`` says what was not done, for example "Chưa tải lên được …"."""
    if connection_error_text(error) is not None:
        return unsaved_text(error, action)
    return f"{action}: {error}"


class FileTransfer(QFrame):
    """The line of one screen. Its buttons are locked while ``busy``."""

    busy_changed = Signal(bool)
    _moved = Signal(object, object)  # bytes so far and in all, from the thread of a transfer

    def __init__(self, parent: Optional[QWidget] = None, *, title: str = "Tài liệu") -> None:
        super().__init__(parent)
        self._title = title
        self._again: Optional[Callable[[], None]] = None
        self.busy = False
        self.setObjectName("FileTransfer")
        self._label = QLabel(self)
        self._label.setObjectName("FileTransferText")
        self._label.setWordWrap(True)
        self._progress = QProgressBar(self)
        self._progress.setTextVisible(False)
        self._progress.setFixedSize(120, 8)
        self._percent = QLabel(self)
        self._percent.setObjectName("FileTransferText")
        self._moved.connect(self._show_moved)
        self.retry_button = QPushButton(RETRY_LABEL, self)
        self.retry_button.setAutoDefault(False)
        self.retry_button.clicked.connect(self._try_again)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(*[SPACING["sm"]] * 4)
        layout.setSpacing(SPACING["sm"])
        layout.addWidget(self._label, 1)
        layout.addWidget(self._progress)
        layout.addWidget(self._percent)
        layout.addWidget(self.retry_button)
        self.clear()

    # --- What the line shows ----------------------------------------------------

    def text(self) -> str:
        return self._label.text()

    def clear(self) -> None:
        """Forget how the last transfer ended, for example when another record is shown."""
        if self.busy:
            return
        self._again = None
        self._label.clear()
        self.setMinimumHeight(0)
        self.hide()

    def show_problem(self, text: str, again: Optional[Callable[[], None]] = None) -> None:
        self._again = again
        self._show(text, "danger")

    def show_note(self, text: str) -> None:
        self._again = None
        self._show(text, "info")

    def _show(self, text: str, state: str) -> None:
        colors = STATES[state]
        self.setStyleSheet(
            f"QFrame#FileTransfer {{ background: {colors['background']}; "
            f"border: 1px solid {colors['border']}; border-radius: 4px; }}"
            f"QLabel#FileTransferText {{ color: {colors['foreground']}; background: transparent; "
            f"border: none; font-size: {TYPOGRAPHY['body_small']}px; }}"
        )
        self._label.setText(text)
        self._progress.setVisible(self.busy)
        self._percent.setVisible(self.busy)
        self.retry_button.setVisible(self._again is not None and not self.busy)
        self._keep_readable()
        self.show()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._keep_readable()

    def _keep_readable(self) -> None:
        """A crowded layout would squeeze wrapped text to an unreadable strip."""
        if self.text():
            self.setMinimumHeight(self.heightForWidth(self.width()))

    def _try_again(self) -> None:
        if self._again is not None and not self.busy:
            self._again()

    # --- Transfers ----------------------------------------------------------------

    def run(
        self,
        text: str,
        work: Callable[[], Any],
        done: Callable[[Any], None],
        failed: Callable[[Exception], None],
        *,
        orphaned: Optional[Callable[[Optional[Exception], Any], None]] = None,
    ) -> None:
        """Do ``work`` at once with local data, and in the background in server mode.

        If the user has closed the form by then, ``orphaned`` is called instead, with the
        error or None and the result. Without it the end goes unnoticed.
        """
        if self.busy:
            return
        if not server_mode():
            try:
                result = work()
            except Exception as exc:
                logger.exception("A file could not be handled")
                failed(exc)
            else:
                done(result)
            return

        def finish(error: Optional[Exception], result: Any) -> None:
            self._set_busy(False)
            self.clear()
            if not self.window().isVisible():
                if orphaned is not None:
                    orphaned(error, result)
            elif error is not None:
                failed(error)
            else:
                done(result)

        def tell(moved: int, total: int) -> None:
            try:
                self._moved.emit(moved, total)
            except RuntimeError:
                pass  # The screen was closed; the transfer itself goes on.

        def watched() -> Any:
            with watch_progress(tell):
                return work()

        self._set_busy(True)
        self._show_moved(0, 0)
        self._show(text, "info")
        run_in_background(
            self, watched, lambda result: finish(None, result), lambda error: finish(error, None),
            started_by_user=text, orphaned=orphaned,
        )

    def _show_moved(self, moved: int, total: int) -> None:
        """The part that has moved; the bar only runs while nobody knows it.

        That is so before the first byte, and after the last one until the answer is there.
        """
        known = 0 < moved < total
        self._progress.setRange(0, 100 if known else 0)
        self._progress.setValue(moved * 100 // total if known else 0)
        self._percent.setText(f"{self._progress.value()}%" if known else "")

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.busy_changed.emit(busy)

    def open(self, file_name: str, fetch: Callable[[], StoredFile]) -> None:
        """Open a file with the program that Windows has for it."""
        if not opens_directly(file_name):
            self.show_problem(ONLY_SAVE_TEXT)
            return

        def done(file: StoredFile) -> None:
            try:
                # The name comes from another answer than the one of the list.
                if not opens_directly(file.path.name):
                    raise NotOpenedError(ONLY_SAVE_TEXT)
                open_with_system(file.path)
            except NotOpenedError as exc:
                self._report(exc, f"Chưa mở được “{file_name}”")

        self.run(
            f"Đang tải “{file_name}”…", fetch, done,
            lambda error: self._report(
                error, f"Chưa mở được “{file_name}”", lambda: self.open(file_name, fetch)
            ),
        )

    def save_as(self, file_name: str, fetch: Callable[[], StoredFile]) -> None:
        """Ask where to, then fetch the file and put a copy there."""
        proposed = windows_file_name(file_name)
        suffix = Path(proposed).suffix
        target, _ = QFileDialog.getSaveFileName(
            self, "Lưu thành", proposed, f"Tệp (*{suffix})" if suffix else ""
        )
        if target:
            self._save_to(Path(target), file_name, fetch)

    def _save_to(self, target: Path, file_name: str, fetch: Callable[[], StoredFile]) -> None:
        def copy() -> None:
            source = fetch().path
            try:
                shutil.copyfile(source, target)
            except OSError as exc:
                raise NotOpenedError(f"không ghi được vào “{target}”.") from exc

        self.run(
            f"Đang tải “{file_name}”…", copy,
            lambda _none: self.show_note(f"Đã lưu “{file_name}” vào {target}"),
            lambda error: self._report(
                error, f"Chưa lưu được “{file_name}”",
                lambda: self._save_to(target, file_name, fetch),
            ),
        )

    def export(self, title: str, file_name: str, write: Callable[[Path], None]) -> None:
        """Ask where to, then have the file made. For server mode.

        ``write`` makes it at the given path, in another thread: it may call services
        but no widget, so the screen reads its filters before.
        """
        if self.busy:
            return
        proposed = windows_file_name(file_name)
        suffix = Path(proposed).suffix
        chosen, _ = QFileDialog.getSaveFileName(self, title, proposed, f"Tệp (*{suffix})")
        if chosen:
            target = Path(chosen)
            if target.suffix.lower() != suffix.lower():
                target = target.with_name(target.name + suffix)
            self._export_to(target, write)

    def _export_to(self, target: Path, write: Callable[[Path], None]) -> None:
        def make() -> None:
            # An export that fails must not leave half a file, or replace a whole one.
            try:
                draft = private_files().new_path(target.name)
                try:
                    write(draft)
                    store_file(draft, target)
                finally:
                    draft.unlink(missing_ok=True)
            except StoredFileError:
                raise  # one of them is a FileNotFoundError as well
            except OSError as exc:
                raise NotOpenedError(
                    f"không ghi được vào “{target}”. File có thể đang mở trong chương trình "
                    "khác, hoặc ổ đĩa đã đầy."
                ) from exc

        self.run(
            f"Đang tạo “{target.name}”…", make,
            lambda _none: self.show_note(f"Đã lưu “{target.name}” vào {target}"),
            lambda error: self._report(
                error, f"Chưa xuất được “{target.name}”",
                lambda: self._export_to(target, write),
            ),
        )

    def upload(self, what: str, send: Callable[[], Any], done: Callable[[Any], None]) -> None:
        """Add a file to a record. ``what`` names both, because the page can move on."""

        def failed(error: Exception) -> None:
            if not server_mode():
                QMessageBox.critical(self.window(), self._title, str(error))
                return
            again = (lambda: self.upload(what, send, done)) if can_repeat(error) else None
            self.show_problem(upload_error_text(error, what), again)

        self.run(
            f"Đang tải lên {what}…", send, done, failed,
            orphaned=lambda error, _result: tell_closed_upload(error, what, self._title),
        )

    def _report(
        self, error: Exception, action: str, again: Optional[Callable[[], None]] = None
    ) -> None:
        if not server_mode():
            QMessageBox.warning(self.window(), self._title, f"{action}: {error}")
            return
        self.show_problem(error_text(error, action), again if can_repeat(error) else None)


def tell_closed_upload(error: Optional[Exception], what: str, title: str) -> None:
    """The form of an upload was closed before it failed, so a box has to say it."""
    if error is not None:
        QMessageBox.warning(None, title, upload_error_text(error, what, "Tải lên lần nữa"))


__all__ = [
    "FileTransfer", "NotOpenedError", "ONLY_SAVE_TEXT", "RETRY_LABEL", "SAVE_AS_LABEL", "can_repeat",
    "error_text", "open_with_system", "opens_directly", "tell_closed_upload", "upload_error_text",
]
