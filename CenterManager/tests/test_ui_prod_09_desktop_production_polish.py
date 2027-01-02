# -*- coding: utf-8 -*-
"""Regression contract for UI-PROD-09 Desktop Production Polish."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMainWindow

from centermanager.ui.design_system.desktop import (
    ElidedLabel,
    apply_desktop_window_policy,
    desktop_stylesheet,
)
import centermanager.ui.design_system.desktop as desktop_module
import centermanager.ui.main_window as main_window_module


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance()
    if instance is None:
        instance = QApplication([])
    yield instance


def test_elided_label_preserves_semantic_text_and_tooltip(app):
    full_text = "A deliberately long runtime status that must remain inspectable"
    label = ElidedLabel(full_text)
    label.resize(48, 24)
    label._refresh_display_text()

    assert label.text() == full_text
    assert label.toolTip() == full_text
    assert label.accessibleName() == full_text
    assert label.displayed_text() != full_text


def test_desktop_window_policy_centers_a_first_run_window(app, tmp_path):
    settings = QSettings(str(tmp_path / "desktop.ini"), QSettings.Format.IniFormat)
    window = QMainWindow()
    window.setMinimumSize(640, 480)

    restored = apply_desktop_window_policy(window, settings=settings)

    assert restored is False
    assert window.width() >= 640
    assert window.height() >= 480


def test_desktop_window_policy_restores_saved_geometry(app, tmp_path):
    settings = QSettings(str(tmp_path / "desktop.ini"), QSettings.Format.IniFormat)
    first = QMainWindow()
    first.resize(900, 640)
    settings.setValue("ui/desktop/window_geometry", first.saveGeometry())
    settings.sync()

    restored_window = QMainWindow()
    restored_window.setMinimumSize(640, 480)
    restored = apply_desktop_window_policy(restored_window, settings=settings)

    assert restored is True


def test_desktop_polish_is_token_driven_and_shell_installed():
    desktop_source = Path(desktop_module.__file__).read_text(encoding="utf-8")
    shell_source = Path(main_window_module.__file__).read_text(encoding="utf-8")

    assert "install_desktop_polish(self)" in shell_source
    assert "restoreGeometry" in desktop_source
    assert "saveGeometry" in desktop_source
    assert "QToolTip" in desktop_stylesheet()
    assert "QScrollBar" in desktop_stylesheet()
    assert "QMenu" in desktop_stylesheet()
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b", desktop_source)
