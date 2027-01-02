# -*- coding: utf-8 -*-
"""Regression contracts for archived Class discoverability in Class Workspace."""
from centermanager.ui.class_workspace.class_list_page import _STATUS_FILTERS
from centermanager.ui.words import state_text
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "centermanager" / "ui" / "class_workspace" / "class_list_page.py"


def _source() -> str:
    return PAGE.read_text(encoding="utf-8")


def test_class_list_loads_archived_records_for_local_status_filtering():
    source = _source()

    assert 'self._class_service.list_classes(include_archived=True)' in source
    assert '"options": list(_STATUS_FILTERS)' in source
    assert set(_STATUS_FILTERS.values()) == {"ACTIVE", "INACTIVE", "ARCHIVED"}
    assert 'if status == "ARCHIVED":' in source
    assert 'if class_obj.deleted_at is not None' in source


def test_archived_class_rows_render_archived_status_and_offer_restore():
    source = _source()

    assert 'state = "ARCHIVED" if c.deleted_at is not None else (c.status or "ACTIVE")' in source
    assert 'restore_action = QAction("Khôi phục lớp", self)' in source
    assert 'self._class_service.restore_class(class_id)' in source
    assert '"Bấm “Bắt đầu sửa” trước khi khôi phục lớp."' in source
    assert 'if class_obj.deleted_at is None:' in source
    assert "self.class_selected.emit(class_obj.id)" in source
    # Opening historical detail must not require restoring the class.
    assert "Restore it before opening the class workspace" not in source


def test_active_filter_remains_default_after_archived_support():
    source = _source()

    assert 'self.search_bar.set_filter_value("status", state_text("ACTIVE"))' in source
    assert _STATUS_FILTERS[state_text("ACTIVE")] == "ACTIVE"
    assert 'class_obj.deleted_at is None' in source
