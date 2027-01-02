# -*- coding: utf-8 -*-
"""The frame around every page: menu, head of the page, edit strip (UI-PROD-03, FEAT-023).

FEAT-023 replaced the brand frame, the painted background and the second menu column. This
file took over what the tests of those surfaces proved about editing and its words:
test_application_header_v3_pr_c, test_header_information_architecture_phase2f and
test_hero_header_ambient_background_phase2e.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QGraphicsEffect, QHBoxLayout, QWidget

import centermanager.ui as ui_package
from centermanager.ui.application_shell import ApplicationTopBar, in_words
from centermanager.ui.assets import LOGO, LOGO_MARK, asset_path
from centermanager.ui.design_system.desktop import ElidedLabel, WindowPlace, use_app_style
from centermanager.ui.design_system.tokens import COMPONENT_METRICS, TYPOGRAPHY
from centermanager.ui.global_navigation import MENU_ITEMS, GlobalSidebar, sync_text
from centermanager.ui.workspace_header import WorkspaceHeader
from centermanager.ui.workspace_navigation import NavItem, WorkspaceNavigation

UI = Path(ui_package.__file__).parent


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    use_app_style(instance)
    yield instance


def _pages(*ids: str) -> WorkspaceNavigation:
    return WorkspaceNavigation("Học sinh", [{"id": name, "label": name.title()} for name in ids])


# ----- Menu -----

def test_menu_holds_every_part_and_says_which_was_chosen(app):
    menu = GlobalSidebar(user_name="Nguyễn An")
    chosen = []
    menu.navigation_requested.connect(chosen.append)
    for item_id, label in MENU_ITEMS:
        assert menu._items[item_id].text() == label
        menu._items[item_id].click()
    assert chosen == [item_id for item_id, _label in MENU_ITEMS]
    assert menu.width() == COMPONENT_METRICS["menu_width"] == 216
    menu.set_active("finance")
    assert menu.active_item() == "finance"


def test_pages_stand_under_the_open_part_only(app):
    menu = GlobalSidebar(user_name="An")
    student, finance = _pages("dashboard", "students"), _pages("income", "expense")
    menu.hold_pages("student", student)
    menu.hold_pages("finance", finance)
    menu.set_active("student")
    assert not student.isHidden() and finance.isHidden()
    menu.set_active("finance")
    assert student.isHidden() and not finance.isHidden()
    menu.set_active("home")
    assert student.isHidden() and finance.isHidden()


def test_page_of_a_part_is_text_first_and_keeps_its_signal(app):
    navigation = _pages("dashboard", "students")
    assert all(isinstance(button, NavItem) for button in navigation._buttons)
    observed = []
    navigation.page_selected.connect(observed.append)
    navigation._buttons[1].click()
    assert observed == ["students"]
    navigation.set_active_page("dashboard")
    assert navigation._buttons[0].isChecked() and navigation.active_page() == "dashboard"


def test_menu_items_are_large_enough_to_hit(app):
    menu = GlobalSidebar(user_name="An")
    pages = _pages("income")
    menu.hold_pages("finance", pages)
    menu.foot.use_server_mode("app.example.com")
    menu.set_active("finance")
    menu.resize(216, 700)
    menu.show()
    app.processEvents()
    assert menu._items["home"].height() == 40
    assert pages._buttons[0].height() == 34
    assert menu.foot.sign_out_button.height() >= 44
    menu.close()


@pytest.mark.parametrize("server", [True, False])
def test_foot_shows_the_user_and_signs_out_only_in_server_mode(app, server):
    menu = GlobalSidebar(user_name="Nguyễn Hoài An với một tên rất dài", role_name="Quản trị viên")
    foot = menu.foot
    foot.set_version("1.2.3-rc4")
    foot.set_state(sync_text("idle"))
    assert foot.state_label.text() == "Đã đồng bộ · rc4"
    for label in (foot.user_label, foot.state_label):
        assert isinstance(label, ElidedLabel) and label.minimumSizeHint().width() == 0
    if server:
        foot.use_server_mode("app.example.com")
    asked = []
    foot.sign_out_requested.connect(lambda: asked.append("out"))
    assert foot.sign_out_button.isHidden() is not server
    if server:
        foot.sign_out_button.click()
        assert asked == ["out"]


# ----- Head of a page -----

def test_page_head_is_one_line_with_the_name_of_the_page(app):
    header = WorkspaceHeader("Học sinh", "Tổng quan")
    assert header.page_title_label.text() == "Tổng quan"
    header.set_context("Học sinh", "Danh sách")
    assert header.page_title_label.text() == "Danh sách"
    assert header.height() == COMPONENT_METRICS["page_header_height"] <= 90
    assert TYPOGRAPHY["page_title"] > TYPOGRAPHY["section_title"]


def test_title_is_not_cut_when_there_is_room(app):
    holder = QWidget()
    header = WorkspaceHeader("Lớp học", "Danh sách lớp", holder)
    QHBoxLayout(holder).addWidget(header)
    holder.resize(900, 60)
    holder.show()
    app.processEvents()
    assert header.page_title_label.displayed_text() == "Danh sách lớp"
    holder.close()


# ----- Edit strip of the local app -----

def test_edit_strip_says_the_state_in_the_words_of_the_app(app):
    strip = ApplicationTopBar()
    assert strip.edit_strip.height() == COMPONENT_METRICS["edit_strip_height"]
    strip.set_mode("WRITE", "success")
    strip.set_editor_state("You are editing", "success")
    strip.set_transaction_text("Editing")
    assert strip.mode_badge.text() == "Đang sửa"
    assert strip.waiting_indicator.text() == "Bạn đang sửa"
    assert strip.tx_state_label.text() == "Đang sửa"


@pytest.mark.parametrize("text, words", [
    ("✏️ You are editing", "Bạn đang sửa"),
    ("🔒 Lan is editing", "Lan đang sửa"),
    ("Waiting (pos 2) - Lan", "Đang chờ (thứ 2) - Lan"),
    ("something new", "something new"),
])
def test_states_lose_their_emoji_but_never_their_meaning(text, words):
    assert in_words(text) == words


def test_edit_buttons_ask_and_do_not_open_a_feedback_row(app, monkeypatch):
    strip = ApplicationTopBar()
    rows, observed = [], []
    monkeypatch.setattr(strip, "begin_operation", lambda *_a, **_k: rows.append("begin"))
    monkeypatch.setattr(strip, "finish_operation", lambda *_a, **_k: rows.append("finish"))
    strip.start_edit_requested.connect(lambda: observed.append("start"))
    strip.finish_edit_requested.connect(lambda: observed.append("finish"))
    strip.cancel_edit_requested.connect(lambda: observed.append("cancel"))
    for button in (strip.start_edit_btn, strip.finish_edit_btn, strip.cancel_btn):
        button.setVisible(True)
        button.click()
    assert observed == ["start", "finish", "cancel"] and rows == []
    for notify in (strip.notify_success, strip.notify_warning, strip.notify_error):
        assert callable(notify)


def test_guidance_follows_mode_and_transaction(app):
    strip = ApplicationTopBar()
    guidance = strip.guidance_label
    assert "Bắt đầu sửa" in guidance.text()
    strip.set_mode("WRITE", "success")
    strip.set_transaction_text("Editing")
    assert "Kết thúc sửa" in guidance.text()

    # WAITING is not proof that another editor holds the lock.
    strip.set_transaction_text("Waiting (pos 2) - Other user")
    assert "Chưa thấy ai đang sửa" in guidance.text()
    strip.set_editor_state("Other user is editing")
    assert "đang chờ" in guidance.text() and "Chưa thấy ai" not in guidance.text()

    strip.set_mode("CONFLICT", "danger")
    strip.set_transaction_text("Data changed on another computer")
    assert "tải lại" in guidance.text()


def test_waiting_without_editor_does_not_claim_another_active_session(app):
    strip = ApplicationTopBar()
    strip.set_editor_state("No active editor")
    strip.set_transaction_text("Waiting (pos 1) - GIT_LOCK_ACQUISITION_FAILED")
    assert strip._editor_text == "No active editor"
    assert "Chưa thấy ai đang sửa" in strip.guidance_label.text()


def test_server_mode_has_no_edit_strip(app):
    strip = ApplicationTopBar()
    strip.use_server_mode()
    assert strip.edit_strip.isHidden()


def test_strip_stacks_no_graphics_effects(app):
    strip = ApplicationTopBar()
    strip.set_mode("WRITE", "success")
    assert strip.findChildren(QGraphicsEffect) == []


# ----- Frame as a whole -----

def test_shell_source_has_no_raw_hex_colors():
    for name in (
        "application_shell.py", "workspace_header.py", "workspace_navigation.py",
        "global_navigation.py", "main_window.py", "sign_in_page.py", "login_dialog.py",
        "remote_login_dialog.py", "remote_server_dialog.py", "waiting_screen.py",
        "change_password_dialog.py",
    ):
        source = (UI / name).read_text(encoding="utf-8")
        assert re.findall(r"#[0-9a-fA-F]{3,8}\b", source) == [], name


def test_brand_frame_and_painted_background_are_gone():
    assert not (UI / "shared" / "ambient_background.py").exists()
    main = (UI / "main_window.py").read_text(encoding="utf-8")
    assert "AmbientBackground" not in main
    assert "self.central_stack = QStackedWidget(root)" in main


def test_logo_is_part_of_the_app_not_of_the_documents():
    docs = UI.parents[2] / "docs" / "design" / "ui-2027"
    for name in (LOGO, LOGO_MARK):
        assert Path(asset_path(name)).read_bytes() == (docs / name).read_bytes()
        assert UI in Path(asset_path(name)).parents


def test_a_window_takes_the_place_of_the_one_before(app):
    first, second = QWidget(), QWidget()
    first.setGeometry(40, 50, 700, 500)
    first.show()
    WindowPlace.of(first).give_to(second)
    second.show()
    app.processEvents()
    assert second.geometry() == first.geometry() and not second.isMaximized()

    first.showMaximized()
    app.processEvents()
    WindowPlace.of(first).give_to(second)
    app.processEvents()
    assert second.isMaximized()
    second.setWindowState(Qt.WindowState.WindowNoState)
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    first.close()
    second.close()
