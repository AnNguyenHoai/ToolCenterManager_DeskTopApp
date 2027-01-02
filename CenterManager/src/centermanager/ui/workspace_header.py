# -*- coding: utf-8 -*-
"""The head of a workspace page that does not have a ``PageHead`` of its own."""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import QWidget

from centermanager.ui.design_system.page import PageHead
from centermanager.ui.design_system.tokens import COMPONENT_METRICS, SPACING


class WorkspaceHeader(PageHead):
    """One line with the name of the open page."""

    def __init__(
        self,
        workspace_name: str,
        current_page_label: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(current_page_label or workspace_name, parent=parent)
        side = COMPONENT_METRICS["page_margin"]
        self.layout().setContentsMargins(side, SPACING["md"], side, SPACING["xs"])
        self.setFixedHeight(COMPONENT_METRICS["page_header_height"])
        self.page_title_label = self.title_label

    def set_context(self, workspace_name: str, page_label: str) -> None:
        self.set_title(page_label or workspace_name)


__all__ = ["WorkspaceHeader"]
