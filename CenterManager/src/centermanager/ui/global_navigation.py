# -*- coding: utf-8 -*-
"""The one menu of the app, at the left: parts, their pages, and the user."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from centermanager.ui.app_icon import icon_pixmap
from centermanager.ui.assets import LOGO_MARK, asset_path
from centermanager.ui.design_system.desktop import ElidedLabel
from centermanager.ui.design_system.tokens import (
    COLORS, COMPONENT_METRICS, FONT_FAMILY, FONT_WEIGHTS, RADIUS, SPACING, TYPOGRAPHY,
)
from centermanager.ui.workspace_navigation import WorkspaceNavigation

MENU_ITEMS = (
    ("home", "Trang chủ"),
    ("student", "Học sinh"),
    ("class", "Lớp học"),
    ("finance", "Tài chính"),
    ("teacher", "Giáo viên"),
    ("employee", "Nhân viên"),
    ("reports", "Báo cáo"),
    ("settings", "Quản trị"),
)


_SYNC_TEXTS = {
    "idle": "Đã đồng bộ",
    "synced": "Đã đồng bộ",
    "ready": "Đã đồng bộ",
    "syncing": "Đang đồng bộ",
    "pending": "Chờ đồng bộ",
    "failed": "Đồng bộ lỗi",
    "error": "Đồng bộ lỗi",
    "offline": "Không có mạng",
    "disabled": "Chưa bật đồng bộ",
}


def sync_text(status: str) -> str:
    """How the local app's copying to the other computers goes."""
    return _SYNC_TEXTS.get(str(status).lower(), str(status))


class GlobalNavItem(QPushButton):
    """One part of the app."""

    selected = Signal(str)

    def __init__(self, item_id: str, label: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(label, parent)
        self.item_id = item_id
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(COMPONENT_METRICS["menu_item_height"])
        self.setAccessibleName(label)
        self.setStyleSheet(
            f"""
            QPushButton {{
                text-align: left;
                min-height: {COMPONENT_METRICS['menu_item_height'] - 4}px;
                padding: 0 {SPACING['md'] - 2}px;
                border: 2px solid transparent;
                border-radius: {RADIUS['md']}px;
                background: transparent;
                color: {COLORS['menu_text']};
                font-family: {FONT_FAMILY};
                font-size: {TYPOGRAPHY['body']}px;
                font-weight: {FONT_WEIGHTS['regular']};
            }}
            QPushButton:hover {{ background: {COLORS['menu_item_hover']}; }}
            QPushButton:pressed, QPushButton:checked {{
                background: {COLORS['menu_item_active']};
            }}
            QPushButton:checked {{ font-weight: {FONT_WEIGHTS['semibold']}; }}
            QPushButton:focus {{ border-color: {COLORS['focus_on_dark']}; }}
            """
        )
        self.clicked.connect(lambda: self.selected.emit(self.item_id))


class MenuFoot(QWidget):
    """Who is signed in, whether the server answers, the version, and the way out."""

    sign_out_requested = Signal()
    password_change_requested = Signal()

    def __init__(self, user_name: str, role_name: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("MenuFoot")
        self._version = ""
        self._state = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, SPACING["sm"], 0, 0)
        layout.setSpacing(SPACING["sm"])

        # The whole line is the button; the labels on it let the clicks through.
        self.user_button = QPushButton(self)
        self.user_button.setObjectName("MenuUserButton")
        self.user_button.setFixedHeight(48)
        self.user_button.setAccessibleName(f"Tài khoản {user_name}")
        line = QHBoxLayout(self.user_button)
        line.setContentsMargins(SPACING["sm"], 0, SPACING["sm"], 0)
        line.setSpacing(SPACING["sm"])
        size = COMPONENT_METRICS["menu_avatar_size"]
        words = (user_name or "?").split()
        initials = words[0][:1] + (words[-1][:1] if len(words) > 1 else "")
        self.user_avatar = QLabel(initials.upper(), self.user_button)
        self.user_avatar.setObjectName("MenuUserAvatar")
        self.user_avatar.setFixedSize(size, size)
        self.user_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        line.addWidget(self.user_avatar)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addStretch()
        self.user_label = ElidedLabel(user_name, parent=self.user_button)
        self.user_label.setObjectName("MenuUserName")
        names.addWidget(self.user_label)
        self.state_label = ElidedLabel("", parent=self.user_button)
        self.state_label.setObjectName("MenuState")
        names.addWidget(self.state_label)
        names.addStretch()
        line.addLayout(names, 1)
        for label in (self.user_avatar, self.user_label, self.state_label):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.user_button)
        self.set_role_name(role_name)

        self.sign_out_button = QPushButton(" Đăng xuất", self)
        self.sign_out_button.setObjectName("MenuSignOut")
        self.sign_out_button.setFixedHeight(COMPONENT_METRICS["sign_out_height"])
        self.sign_out_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sign_out_button.setAccessibleName("Đăng xuất")
        self.sign_out_button.setIcon(QIcon(icon_pixmap("sign_out", 18, COLORS["menu_text"])))
        self.sign_out_button.setIconSize(QSize(18, 18))
        self.sign_out_button.clicked.connect(lambda: self.sign_out_requested.emit())
        self.sign_out_button.hide()
        layout.addWidget(self.sign_out_button)
        self.setStyleSheet(
            f"""
            QPushButton#MenuUserButton, QPushButton#MenuSignOut {{
                min-height: 44px;
                color: {COLORS['menu_text']};
                background: transparent;
                border: 2px solid transparent;
                border-radius: {RADIUS['md']}px;
                font-family: {FONT_FAMILY};
            }}
            QPushButton#MenuUserButton::menu-indicator {{ image: none; width: 0; }}
            QPushButton#MenuSignOut {{
                border: 1px solid {COLORS['menu_button_border']};
                min-height: {COMPONENT_METRICS['sign_out_height'] - 2}px;
                padding: 0 {SPACING['lg']}px;
                text-align: left;
                font-size: {TYPOGRAPHY['body']}px;
                font-weight: {FONT_WEIGHTS['semibold']};
            }}
            QPushButton#MenuUserButton:hover, QPushButton#MenuSignOut:hover {{
                background: {COLORS['menu_item_hover']};
            }}
            QPushButton#MenuUserButton:pressed, QPushButton#MenuSignOut:pressed {{
                background: {COLORS['menu_item_active']};
            }}
            QPushButton#MenuUserButton:focus, QPushButton#MenuSignOut:focus {{
                border: 2px solid {COLORS['focus_on_dark']};
            }}
            QPushButton#MenuSignOut:focus {{
                min-height: {COMPONENT_METRICS['sign_out_height'] - 4}px;
            }}
            QPushButton#MenuUserButton:disabled {{
                background: transparent; border: 2px solid transparent;
            }}
            QLabel#MenuUserAvatar {{
                background: {COLORS['menu_text']};
                color: {COLORS['menu_surface']};
                border-radius: {size // 2}px;
                font-size: {TYPOGRAPHY['caption']}px;
                font-weight: {FONT_WEIGHTS['bold']};
            }}
            QLabel#MenuUserName {{
                color: {COLORS['menu_text']};
                font-size: {TYPOGRAPHY['body_small']}px;
                font-weight: {FONT_WEIGHTS['semibold']};
            }}
            QLabel#MenuState {{
                color: {COLORS['menu_text_quiet']};
                font-size: {TYPOGRAPHY['caption']}px;
            }}
            """
        )

    def set_role_name(self, role_name: str) -> None:
        self.role_name = role_name
        self._explain()

    def set_version(self, version: str) -> None:
        self._version = version
        self._explain()

    def set_state(self, state: str) -> None:
        """Connected or not; in the local app how the copying to other computers goes."""
        self._state = state
        self._explain()

    def _explain(self) -> None:
        # The short form fits the menu; the tooltip has everything.
        short = self._version.rpartition("-")[2] if "-" in self._version else self._version
        self.state_label.setText(" · ".join(part for part in (self._state, short) if part))
        lines = [f"{self.user_label.text()} ({self.role_name})" if self.role_name
                 else self.user_label.text()]
        if self._version:
            lines.append(f"Phiên bản {self._version}")
        if self._state:
            lines.append(self._state)
        self.user_button.setToolTip("\n".join(lines))

    def use_server_mode(self, server_name: str) -> None:
        """There is a session to leave, and a password that can be changed here."""
        self.server_name = server_name
        self.user_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.user_menu = QMenu(self.user_button)
        about = self.user_menu.addAction(f"Máy chủ: {server_name}")
        about.setEnabled(False)
        self.change_password_action = self.user_menu.addAction("Đổi mật khẩu")
        self.change_password_action.triggered.connect(
            lambda _checked=False: self.password_change_requested.emit()
        )
        self.user_button.setMenu(self.user_menu)
        self.sign_out_button.show()


class GlobalSidebar(QFrame):
    """The menu. The open part shows its pages right below its item."""

    navigation_requested = Signal(str)

    def __init__(
        self, parent: Optional[QWidget] = None, *, user_name: str = "", role_name: str = ""
    ) -> None:
        super().__init__(parent)
        self.setObjectName("GlobalSidebar")
        self.setAccessibleName("Menu chính")
        self.setFixedWidth(COMPONENT_METRICS["menu_width"])
        self._items: dict[str, GlobalNavItem] = {}
        self._pages: dict[str, WorkspaceNavigation] = {}
        self.setStyleSheet(
            f"""
            QFrame#GlobalSidebar {{ background: {COLORS['menu_surface']}; border: none; }}
            QScrollArea#MenuScroll, QWidget#MenuItems {{ background: transparent; border: none; }}
            QLabel#MenuCenterName {{
                color: {COLORS['menu_text']};
                font-family: {FONT_FAMILY};
                font-size: {TYPOGRAPHY['card_title']}px;
                font-weight: {FONT_WEIGHTS['bold']};
            }}
            QFrame#MenuLine {{ background: {COLORS['menu_line']}; border: none; }}
            """
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, SPACING["lg"], 10, SPACING["md"])
        layout.setSpacing(0)

        top = QHBoxLayout()
        top.setContentsMargins(10, 2, 10, 18)
        top.setSpacing(10)
        mark = QLabel(self)
        mark.setObjectName("MenuLogo")
        mark.setFixedSize(32, 32)
        mark.setScaledContents(True)
        mark.setPixmap(QPixmap(asset_path(LOGO_MARK)))
        top.addWidget(mark)
        name = QLabel("AnTechKids", self)
        name.setObjectName("MenuCenterName")
        top.addWidget(name, 1)
        layout.addLayout(top)

        # Scrolls in a low window, so that the foot can always be seen.
        self._list = QWidget()
        self._list.setObjectName("MenuItems")
        items = QVBoxLayout(self._list)
        items.setContentsMargins(0, 0, 0, 0)
        items.setSpacing(2)
        for item_id, label in MENU_ITEMS:
            item = GlobalNavItem(item_id, label, self._list)
            item.selected.connect(self.navigation_requested.emit)
            items.addWidget(item)
            self._items[item_id] = item
        items.addStretch()
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("MenuScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._list)
        layout.addWidget(self._scroll, 1)

        line = QFrame(self)
        line.setObjectName("MenuLine")
        line.setFixedHeight(1)
        layout.addWidget(line)
        self.foot = MenuFoot(user_name, role_name, self)
        layout.addWidget(self.foot)
        self.set_active("home")

    def hold_pages(self, item_id: str, pages: WorkspaceNavigation) -> None:
        """Show the pages of a workspace below its item while that is open."""
        items = self._list.layout()
        items.insertWidget(items.indexOf(self._items[item_id]) + 1, pages)
        self._pages[item_id] = pages
        pages.setVisible(self.active_item() == item_id)

    def active_item(self) -> str:
        return next((name for name, item in self._items.items() if item.isChecked()), "home")

    def set_active(self, item_id: str) -> None:
        item = self._items.get(item_id)
        if item is None:
            return
        item.setChecked(True)
        for name, pages in self._pages.items():
            pages.setVisible(name == item_id)
        self._list.layout().activate()
        self._scroll.ensureWidgetVisible(self._pages.get(item_id, item))

    def set_item_visible(self, item_id: str, visible: bool) -> None:
        item = self._items.get(item_id)
        if item is not None:
            item.setVisible(bool(visible))


__all__ = ["GlobalNavItem", "GlobalSidebar", "MENU_ITEMS", "MenuFoot", "sync_text"]
