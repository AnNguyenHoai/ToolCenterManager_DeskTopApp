# -*- coding: utf-8 -*-
"""Shared Finance UI capability/state projection helpers.

UI projection is intentionally non-authoritative. Services remain responsible
for enforcing authorization and domain rules at mutation/read boundaries.
"""
from __future__ import annotations

from PySide6.QtWidgets import QLabel, QMenu, QWidget

from centermanager.core.current_user import get_current_user
from centermanager.services.authorization_service import AuthorizationService
from centermanager.ui.edit_access import UNSUPPORTED_TEXT, lock_local_only, server_mode

PERIOD_CLOSED_TEXT = "Kỳ tài chính này đã chốt sổ"


def has_capability(capability) -> bool:
    user = get_current_user()
    return bool(user and AuthorizationService.allows(user, capability))


def can_mutate(
    *,
    write_enabled: bool,
    capability,
    domain_allowed: bool = True,
) -> bool:
    return bool(
        write_enabled
        and domain_allowed
        and has_capability(capability)
    )


def show_not_loaded(table) -> None:
    """Empty a table whose rows could not be read; the main window says why.

    Rows of the previous filter or period would pass for the ones asked for.
    """
    table.set_server_data([], 0, page=1)
    table.set_error(
        "Danh sách sẽ hiện lại khi kết nối được với máy chủ.", title="Chưa tải được dữ liệu"
    )


def add_locked_vouchers(menu: QMenu) -> None:
    """Server mode shows the voucher action, but locked: files come with TECH-110."""
    if server_mode():
        lock_local_only(menu.addAction("Chứng từ…"))
        menu.setToolTipsVisible(True)


def locked_vouchers_line(parent: QWidget) -> QLabel:
    """What an entry form shows in place of its voucher list in server mode."""
    line = QLabel(f"Chứng từ: {UNSUPPORTED_TEXT}", parent)
    line.setObjectName("LockedVouchersLine")
    line.setEnabled(False)
    return line
