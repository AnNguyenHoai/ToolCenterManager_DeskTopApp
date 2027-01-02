"""FEAT-023 part 1: the frame around the pages and the large sign-in page."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

from centermanager.ui.change_password_dialog import ChangePasswordDialog
from centermanager.ui.design_system.desktop import use_app_style
from centermanager.ui.design_system.tokens import COLORS, COMPONENT_METRICS
from centermanager.ui.remote_login_dialog import RemoteLoginDialog
from centermanager.ui.remote_server_dialog import RemoteServerDialog

STUDENT = ["students", "dashboard", "analytics", "overview"]
CLASS = ["dashboard", "overview", "classes", "monthly_attendance"]
TEACHER = ["dashboard", "teachers"]
FINANCE = [
    "dashboard", "income", "expense", "wallet_transfer", "outstanding", "settlement",
    "diagnostics",
]
# What each role reached before FEAT-023, read from the menus of version 1.0.0-rc3.
PAGES = {
    "admin": {
        "home": [], "student": STUDENT, "class": CLASS, "finance": FINANCE, "teacher": TEACHER,
        "employee": ["employees", "registrations"], "reports": [],
        "settings": ["users", "roles", "audit", "settings"],
    },
    "manager": {
        "home": [], "student": STUDENT, "class": CLASS, "finance": FINANCE, "teacher": TEACHER,
        "employee": ["employees", "registrations"], "reports": [],
    },
    "teacher": {
        "home": [], "student": STUDENT, "class": CLASS, "teacher": TEACHER,
        "employee": ["profile", "registration"], "reports": [],
    },
    "finance": {"home": [], "finance": FINANCE, "employee": ["profile"]},
    "reception": {
        "home": [], "student": STUDENT, "class": CLASS, "teacher": TEACHER,
        "employee": ["profile"], "reports": [],
    },
}
# 1366 x 768 and what Windows leaves of it at 125 %, without the task bar and the title.
LARGE, SCALED = (1366, 690), (1093, 580)


def _menu(window) -> dict[str, list[str]]:
    menu = window.global_sidebar
    return {
        name: [
            button._page_id for button in getattr(menu._pages.get(name), "_buttons", ())
            if not button.isHidden()
        ]
        for name, item in menu._items.items() if not item.isHidden()
    }


def _inside(widget: QWidget, window: QWidget) -> bool:
    top_left = widget.mapTo(window, QPoint(0, 0))
    return window.rect().contains(widget.rect().translated(top_left))


def _every_page(window):
    """Open each page the way a user does, by clicking the menu."""
    menu = window.global_sidebar
    for name, pages in _menu(window).items():
        menu._items[name].click()
        QApplication.processEvents()
        yield name, None
        for page_id in pages:
            next(b for b in menu._pages[name]._buttons if b._page_id == page_id).click()
            QApplication.processEvents()
            yield name, page_id


@pytest.mark.parametrize("role", PAGES)
def test_every_page_of_before_is_reached_by_the_menu(desktop, role) -> None:
    window = desktop(role).window
    assert _menu(window) == PAGES[role]
    window.resize(*LARGE)
    foot = window.global_sidebar.foot
    for name, page_id in _every_page(window):
        assert window.global_sidebar.active_item() == name
        if page_id is not None:
            assert window.global_sidebar._pages[name].active_page() == page_id
        assert foot.sign_out_button.isVisible() and _inside(foot.sign_out_button, window)


@pytest.mark.parametrize("size", (LARGE, SCALED))
def test_pages_have_the_room_of_the_window(desktop, size) -> None:
    window = desktop("admin").window
    window.resize(*size)
    too_wide = []
    for name, page_id in _every_page(window):
        stack = window.central_stack
        assert (stack.width(), stack.height()) == (
            size[0] - COMPONENT_METRICS["menu_width"], size[1]
        ), (name, page_id)
        head = getattr(stack.currentWidget(), "header", None)
        if head is not None:
            assert head.mapTo(window, QPoint(0, head.height())).y() <= 90
        for area in stack.currentWidget().findChildren(QScrollArea):
            if area.isVisible() and area.horizontalScrollBar().maximum() > 0:
                too_wide.append((name, page_id, area.horizontalScrollBar().maximum()))
    assert too_wide == []
    if size == LARGE:
        assert window.central_stack.width() >= 1130


def test_sign_out_stays_with_the_finance_menu_open_in_the_lowest_window(desktop) -> None:
    window = desktop("admin").window
    window.resize(window.minimumSize())
    window.global_sidebar._items["finance"].click()
    QApplication.processEvents()
    foot = window.global_sidebar.foot
    assert window.global_sidebar._pages["finance"].isVisible()
    assert foot.sign_out_button.isVisible() and _inside(foot.sign_out_button, window)
    assert foot.sign_out_button.height() >= 44
    assert foot.user_label.text() and "rc" in foot.state_label.text()
    # The entry that is open can be seen, and the list above scrolls to the others.
    chosen = window.global_sidebar._pages["finance"]._buttons[0]
    assert _inside(chosen, window)


def test_the_foot_says_when_the_connection_is_lost(broken) -> None:
    foot = broken.window.global_sidebar.foot
    assert foot.state_label.text().startswith("Đã kết nối")
    broken.lose_connection()
    broken.window._on_workspace_selected("student")
    QTest.qWait(50)
    assert foot.state_label.text().startswith("Mất kết nối")


def test_the_password_is_changed_from_the_foot(desktop, monkeypatch) -> None:
    seen = []
    monkeypatch.setattr(ChangePasswordDialog, "exec", lambda dialog: seen.append(dialog) or 0)
    window = desktop("teacher").window
    window.global_sidebar.foot.change_password_action.trigger()
    (dialog,) = seen
    assert dialog.parent() is window and "Lần đăng nhập sau" in "".join(
        label.text() for label in dialog.findChildren(type(dialog.error_label)))


# ----- Sign-in page -----


@pytest.mark.parametrize("size, introduced", (
    ((1366, 690), True), ((1920, 1010), True), ((1093, 580), True), ((800, 560), False),
))
def test_the_sign_in_page_at_every_size(qapp, size, introduced) -> None:
    use_app_style(qapp)
    dialog = RemoteLoginDialog(None, server_name="app.example.com")
    dialog.resize(*size)
    dialog.show()
    qapp.processEvents()
    card = dialog.page.card
    assert dialog.size().toTuple() == size
    assert card.width() == COMPONENT_METRICS["sign_in_card_width"]
    for widget in (
        card, dialog.username_edit, dialog.login_btn, dialog.server_label,
        dialog.change_server_button, dialog.page.version_label,
    ):
        assert widget.isVisible() and _inside(widget, dialog)
    assert dialog.page.introduction.isVisible() is introduced
    if introduced:
        assert _inside(dialog.page.introduction.logo, dialog)
        assert not dialog.page.introduction.logo.pixmap().isNull()

    # Nothing moves when a message comes, or while the server is asked.
    places = lambda: [  # noqa: E731
        w.mapTo(dialog, QPoint(0, 0)) for w in (card, dialog.username_edit, dialog.login_btn)
    ]
    before = places()
    dialog.login_btn.click()
    qapp.processEvents()
    assert dialog.error_label.isVisible() and places() == before
    dialog._set_waiting(True)
    qapp.processEvents()
    assert dialog.cancel_btn.isVisible() and places() == before
    dialog._set_waiting(False)
    dialog.close()


def test_the_keyboard_signs_in(qapp, monkeypatch) -> None:
    asked = []
    monkeypatch.setattr(RemoteLoginDialog, "_sign_in", lambda self: asked.append("sign in"))
    dialog = RemoteLoginDialog(None, server_name="app.example.com")
    dialog.show()
    QApplication.setActiveWindow(dialog)
    order = [
        dialog.username_edit, dialog.password_edit, dialog.show_password_button,
        dialog.login_btn, dialog.change_server_button,
    ]
    dialog.username_edit.setFocus()
    for widget in order:
        assert dialog.focusWidget() is widget
        QTest.keyClick(widget, Qt.Key.Key_Tab)
    for field in (dialog.username_edit, dialog.password_edit):
        asked.clear()
        QTest.keyClick(field, Qt.Key.Key_Return)
        assert asked == ["sign in"]
    dialog.show_password_button.click()
    assert dialog.password_edit.echoMode() == dialog.password_edit.EchoMode.Normal
    assert dialog.show_password_button.text() == "Ẩn"
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.isVisible(), "a key pressed by chance does not close the app"
    dialog.close()


def test_the_first_address_is_asked_on_the_same_page(qapp) -> None:
    dialog = RemoteServerDialog()
    dialog.resize(1366, 690)
    dialog.show()
    qapp.processEvents()
    assert _inside(dialog.check_button, dialog) and dialog.page.introduction.isVisible()
    assert dialog.continue_button.isHidden() and not dialog.page.server_label.isVisible()
    dialog.close()


def test_signing_in_again_stands_over_the_open_page(desktop) -> None:
    window = desktop("teacher").window
    bright = window.grab().toImage().pixelColor(700, 400).lightness()
    dialog = RemoteLoginDialog(None, username="teacher", parent=window)
    dialog.show()
    QApplication.processEvents()
    assert dialog.width() == COMPONENT_METRICS["sign_in_card_width"] < window.width()
    assert dialog.cancel_btn.isVisible() and dialog.username_edit.isReadOnly()
    shown = window.grab().toImage().pixelColor(1200, 800)
    assert shown.lightness() < bright
    dialog.reject()
    QApplication.processEvents()
    assert window.grab().toImage().pixelColor(1200, 800).name() == COLORS["surface_page"].lower()
