# -*- coding: utf-8 -*-
"""UI/UX interaction hardening contracts.

These tests intentionally protect presentation/accessibility behavior only.
They must not introduce DB, migration, or business-rule dependencies.
"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from centermanager.ui.home.workspace_card import WorkspaceCard


ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "src" / "centermanager" / "ui"


def _source(relative: str) -> str:
    return (UI / relative).read_text(encoding="utf-8")


def test_canonical_controls_have_strong_focus_ring():
    foundation = _source("design_system/foundation.py")

    assert 'QPushButton:focus {{' in foundation
    assert 'QLineEdit:focus {{' in foundation
    assert 'QComboBox:focus {{' in foundation
    # Buttons take it from their palette, since a dark button needs another ring.
    assert foundation.count('border: 2px solid {COLORS["focus_ring"]};') >= 2
    assert 'border: 2px solid {palette["focus"]};' in foundation


def test_workspace_card_is_keyboard_focusable_and_activates_with_enter_or_space():
    # FEAT-023: the button of the card takes the keyboard, so one press of Tab a card.
    app = QApplication.instance() or QApplication([])
    card = WorkspaceCard(workspace_id="class", name="", summary_text="2 classes")
    opened = []
    card.clicked.connect(opened.append)
    for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
        QTest.keyClick(card.action_btn, key)
    assert opened == ["class"] * 3
    assert card.action_btn.focusPolicy() & Qt.FocusPolicy.TabFocus
    card.deleteLater()
    app.processEvents()


def test_desktop_polish_covers_native_interaction_surfaces():
    desktop = _source("design_system/desktop.py")

    required = (
        "QMenu::item:selected",
        "QTableView::item:hover",
        "QTableView::item:selected",
        "QTreeView::item:hover",
        "QListView::item:selected",
        "QHeaderView::section",
        "QTabBar::tab:hover",
        "QTabBar::tab:selected",
        "QScrollBar::handle:vertical:hover",
        "QScrollBar::handle:horizontal:hover",
    )
    for selector in required:
        assert selector in desktop
    assert "border: 2px solid {COLORS['focus_ring']};" in desktop


def test_student_toolbar_clear_is_atomic_and_advanced_filter_is_visible():
    page = _source("student_workspace/student_list_page.py")

    assert "clicked.disconnect(self.search_bar.clear)" in page
    assert "clicked.connect(self._clear_filters)" in page
    clear = page.split("def _clear_filters", 1)[1].split(
        "def _on_sort", 1
    )[0]
    assert "blockSignals(True)" in clear
    assert clear.count("self._show_first_page()") == 1

    assert 'self.filter_btn.setText(f"Lọc thêm ({count})" if count else "Lọc thêm")' in page


def test_student_refresh_preserves_current_list_context():
    page = _source("student_workspace/student_list_page.py")
    refresh = page.split("def refresh", 1)[1].split("def _offer_classes", 1)[0]

    assert "self._current_page = 1" not in refresh
    assert "self._page_request()" in refresh
