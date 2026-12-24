# -*- coding: utf-8 -*-
"""Entry dialogs of the Employee workspace and when they close.

In the local app such a dialog closes first and its screen saves afterwards.
On the server a save can fail for reasons of the connection, so there the
dialog stays open with what was entered until the server has saved it.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from PySide6.QtWidgets import QDialog, QFormLayout, QMessageBox

from centermanager.ui.edit_access import server_mode
from centermanager.ui.unsaved_line import UnsavedLine

logger = logging.getLogger(__name__)


class SavingDialog(QDialog):
    """A dialog that can save its content itself before it closes."""

    _save: Optional[Callable[[], object]] = None

    def add_unsaved_line(self, form: QFormLayout) -> None:
        self.unsaved_line = UnsavedLine(self)
        form.addRow(self.unsaved_line)

    def save_before_closing(self, save: Callable[[], object]) -> None:
        self._save = save

    def accept(self) -> None:
        if self._save is not None:
            self.unsaved_line.clear()
            try:
                self._save()
            except Exception as exc:
                logger.exception("Could not save the content of %s", type(self).__name__)
                if not self.unsaved_line.explain(exc):
                    QMessageBox.warning(self, self.windowTitle(), str(exc))
                return
        super().accept()


def save_from_dialog(dialog: SavingDialog, save: Callable[[], object]) -> bool:
    """Open the dialog and save what was entered; False if the user cancelled."""
    if server_mode():
        dialog.save_before_closing(save)
        return bool(dialog.exec())
    if not dialog.exec():
        return False
    save()
    return True


__all__ = ["SavingDialog", "save_from_dialog"]
