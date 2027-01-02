# -*- coding: utf-8 -*-
"""Product-level content-state patterns for Design System V2.

UI-PROD-07 does not replace the foundation state primitives. It gives common
product situations stable copy and semantics so workspaces do not invent
different empty/search/permission states during UI-PROD-08 migration.
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtWidgets import QWidget

from .foundation import EmptyState, StateView
from .foundation import BadgeTone


class EmptySearchState(EmptyState):
    """Canonical state when a search/filter combination returns no results."""

    def __init__(
        self,
        *,
        query: str = "",
        clear_text: Optional[str] = "Xóa từ tìm",
        clear_callback: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        query = query.strip()
        description = (
            f"Không có dòng nào khớp với “{query}”. Hãy thử từ khác hoặc xóa bộ lọc."
            if query
            else "Không có dòng nào khớp với từ tìm hoặc bộ lọc."
        )
        super().__init__(
            icon="⌕",
            title="Không tìm thấy",
            description=description,
            action_text=clear_text,
            action_callback=clear_callback,
            parent=parent,
        )


class PermissionState(StateView):
    """Canonical non-error state for content the current user cannot access."""

    def __init__(
        self,
        *,
        title: str = "Bạn không có quyền xem",
        description: str = (
            "Vai trò của bạn không được mở phần này. "
            "Hãy báo quản trị viên nếu bạn cần."
        ),
        action_text: Optional[str] = None,
        action_callback: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(
            title,
            description,
            tone=BadgeTone.WARNING,
            symbol="!",
            action_text=action_text,
            action_callback=action_callback,
            parent=parent,
        )


__all__ = ["EmptySearchState", "PermissionState"]
