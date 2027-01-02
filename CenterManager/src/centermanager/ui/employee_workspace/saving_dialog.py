# -*- coding: utf-8 -*-
"""Entry dialogs of the Employee workspace and when they close.

In the local app such a dialog closes first and its screen saves afterwards.
On the server a save can fail for reasons of the connection, so there the
dialog stays open with what was entered until the server has saved it.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QComboBox,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QMessageBox,
)

from centermanager.ui.find_widgets import widgets_in
from centermanager.ui.design_system.foundation import AppDialog
from centermanager.ui.background_action import in_background
from centermanager.ui.edit_access import server_mode
from centermanager.ui.unsaved_line import UnsavedLine, found

logger = logging.getLogger(__name__)


class SavingDialog(AppDialog):
    """A dialog that can save its content itself before it closes."""

    # The saved row that the dialog shows, None for a new one.
    entry: Optional[object] = None
    _save: Optional[Callable[[], object]] = None
    _read: Optional[Callable[[], object]] = None

    def add_unsaved_line(self, form: QFormLayout) -> None:
        self.unsaved_line = UnsavedLine(self, reload=self._reload)
        form.addRow(self.unsaved_line)

    def show_entry(self, entry) -> None:
        """Fill the dialog with a saved row, for a dialog that can edit one."""
        raise NotImplementedError

    def show_only(self, title: str) -> None:
        """Show the saved row to a user who may not change it."""
        self.setWindowTitle(f"{title} (chỉ xem)")
        for kind in (QAbstractSpinBox, QComboBox, QAbstractButton):
            for field in widgets_in(self, kind):
                field.setEnabled(False)
        for field in widgets_in(self, QLineEdit):
            field.setReadOnly(True)
            field.setPlaceholderText("")
        self.findChild(QDialogButtonBox).setStandardButtons(QDialogButtonBox.StandardButton.Close)
        self.exec()

    def save_before_closing(
        self, save: Callable[[], object], read: Optional[Callable[[], object]] = None
    ) -> None:
        self._save, self._read = save, read

    def _reload(self) -> None:
        self.show_entry(found(self._read()))

    @in_background("Đang lưu…", done="Đã lưu")
    def accept(self) -> None:
        if self._save is not None:
            self.unsaved_line.clear()
            try:
                yield self._save
            except Exception as exc:
                logger.exception("Could not save the content of %s", type(self).__name__)
                if not self.unsaved_line.explain(exc):
                    QMessageBox.warning(self, self.windowTitle(), str(exc))
                return
        super().accept()


def save_from_dialog(
    dialog: SavingDialog,
    save: Callable[[], object],
    read: Optional[Callable[[], object]] = None,
) -> bool:
    """Open the dialog and save what was entered; False if the user cancelled.

    ``read`` returns the edited row as it is stored now, or None if it is gone.
    """
    if server_mode():
        dialog.save_before_closing(save, read)
        return bool(dialog.exec())
    if not dialog.exec():
        return False
    save()
    return True


__all__ = ["SavingDialog", "save_from_dialog"]
