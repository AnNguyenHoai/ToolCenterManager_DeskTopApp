# -*- coding: utf-8 -*-
"""UI-PROD-01 Design System V2 contract tests."""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage, QPixmap

from centermanager.ui.design_system.tokens import (
    BADGE_COLORS,
    BORDER_RADIUS,
    COLORS,
    ELEVATION,
    FONT_FAMILY,
    RADIUS,
    SPACING,
    STATES,
    TOKEN_SCHEMA_VERSION,
    TYPOGRAPHY,
)
from centermanager.ui.design_system.theme import DEFAULT_THEME
import centermanager.ui as ui_package
from centermanager.ui.design_system.vietnamese import VietnameseWords


def test_semantic_token_contract_is_complete() -> None:
    assert TOKEN_SCHEMA_VERSION == 2

    for name in (
        "surface_app",
        "surface_page",
        "surface_card",
        "text_primary",
        "text_secondary",
        "text_muted",
        "border_default",
        "border_subtle",
        "action_primary",
        "action_primary_hover",
        "action_accent",
        "state_success",
        "state_warning",
        "state_danger",
        "state_info",
    ):
        assert name in COLORS

    assert {"page_title", "section_title", "body", "caption"} <= TYPOGRAPHY.keys()
    assert {"xs", "sm", "md", "lg", "xl", "xxl"} <= SPACING.keys()
    assert {"sm", "md", "lg", "xl", "pill"} <= RADIUS.keys()
    assert {"none", "sm", "md", "lg"} <= ELEVATION.keys()
    assert {
        "default", "hover", "pressed", "selected", "disabled",
        "success", "warning", "danger", "info",
    } <= STATES.keys()


def test_theme_facade_references_canonical_tokens() -> None:
    assert DEFAULT_THEME.colors is COLORS
    assert DEFAULT_THEME.typography is TYPOGRAPHY
    assert DEFAULT_THEME.spacing is SPACING
    assert DEFAULT_THEME.radius is RADIUS
    assert DEFAULT_THEME.elevation is ELEVATION
    assert DEFAULT_THEME.states is STATES
    assert DEFAULT_THEME.font_family == FONT_FAMILY


def test_legacy_style_module_is_gone() -> None:
    """It only repeated the tokens, and nothing used it any more."""
    assert not (Path(ui_package.__file__).parent / "styles.py").exists()


def test_legacy_token_aliases_resolve_to_v2_semantics() -> None:
    assert COLORS["primary"] == COLORS["action_primary"]
    assert COLORS["primary_dark"] == COLORS["action_primary_hover"]
    assert COLORS["success"] == COLORS["state_success"]
    assert COLORS["warning"] == COLORS["state_warning"]
    assert COLORS["danger"] == COLORS["state_danger"]
    assert COLORS["background"] == COLORS["surface_app"]
    assert COLORS["surface"] == COLORS["surface_card"]
    assert COLORS["border"] == COLORS["border_default"]
    assert BORDER_RADIUS is RADIUS


def test_badge_colors_are_derived_from_canonical_palette() -> None:
    palette_values = set(COLORS.values())
    assert BADGE_COLORS
    for badge in BADGE_COLORS.values():
        assert badge["bg"] in palette_values
        assert badge["text"] in palette_values


def test_qt_keeps_the_texts_that_have_no_vietnamese(qapp, tmp_path) -> None:
    """An empty answer would blank them, and a photo with a wrong ending could not be read."""
    words = VietnameseWords(qapp)
    qapp.installTranslator(words)
    try:
        assert QCoreApplication.translate("QPlatformTheme", "Cancel") == "Hủy"
        assert QCoreApplication.translate("QImageReader", "Unknown error") == "Unknown error"
        image = QImage(120, 120, QImage.Format.Format_RGB32)
        image.fill("red")
        photo = tmp_path / "photo.jpg"
        assert image.save(str(photo))
        assert not QPixmap(str(photo.rename(tmp_path / "photo.png"))).isNull()
    finally:
        qapp.removeTranslator(words)
