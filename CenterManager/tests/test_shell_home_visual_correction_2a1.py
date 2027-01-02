# -*- coding: utf-8 -*-
"""Regression contracts for UI Phase 2A.1 shell/home visual correction."""
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "src" / "centermanager" / "ui"


def _source(relative: str) -> str:
    return (UI / relative).read_text(encoding="utf-8")


def test_vector_icon_system_does_not_depend_on_emoji_font_fallback():
    source = _source("app_icon.py")

    assert "from PySide6.QtSvg import QSvgRenderer" in source
    assert 'class AppIcon(QLabel)' in source
    assert '"home":' in source
    assert '"student":' in source
    assert '"teacher":' in source
    assert '"class":' in source
    assert '"finance":' in source
    assert '"employee":' in source
    assert '"settings":' in source
    assert '"reports":' in source
    assert "def set_color" in source


def test_home_workspace_cards_have_one_density_and_one_cta():
    source = _source("home/workspace_card.py")

    assert source.count("QPushButton(") == 1
    assert 'self.action_btn = set_role(QPushButton("Mở"' in source
    assert "AppIcon(icon" in source
    assert "variant" not in source
    assert 'min_height = 230' not in source


def test_home_grid_uses_equal_columns_without_featured_row_spans():
    source = _source("home/home_page.py")

    assert "for column in range(3):" in source
    assert "self.workspace_grid.setColumnStretch(column, 1)" in source
    assert '"student": (0, 0, 2, 1, "featured")' not in source
    assert "self.workspace_grid.addWidget(card, index // 3, index % 3)" in source


def test_home_internal_labels_explicitly_stay_transparent():
    """Labels take their look from the roles of the app style, which leaves them transparent."""
    home, card = _source("home/home_page.py"), _source("home/workspace_card.py")
    desktop = _source("design_system/desktop.py")

    assert "setStyleSheet(" not in home
    assert "QFrame#HomeWorkspaceCard {{" in card and "QLabel" not in card.split("setStyleSheet(", 1)[1]
    assert "QLabel {{" in desktop and "background: transparent" in desktop
