# -*- coding: utf-8 -*-
"""The head of a workspace page that does not have a ``PageHead`` of its own."""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import QStackedWidget, QWidget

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

    def follow(self, pages: QStackedWidget) -> None:
        """Show what the page in front puts here (``head_bar``).

        A page with a head of its own says so with ``HAS_OWN_HEAD``.
        """
        bars = {}

        def show_bar(_index: int = -1) -> None:
            page = pages.currentWidget()
            # Looked up when the page comes in front: a shell may make its pages late.
            bar = getattr(page, "head_bar", None)
            if bar is not None and page not in bars:
                bars[page] = bar
                self._row.addWidget(bar, 1)
            for other, shown in bars.items():
                shown.setVisible(other is page)
            self.bar.setVisible(bar is None)
            self.setVisible(not getattr(page, "HAS_OWN_HEAD", False))

        pages.currentChanged.connect(show_bar)
        show_bar()


__all__ = ["WorkspaceHeader"]
