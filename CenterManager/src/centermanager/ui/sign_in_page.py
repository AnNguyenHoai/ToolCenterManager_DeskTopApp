# -*- coding: utf-8 -*-
"""The large page before anybody is signed in: the center at the left, one card at the right.

Signing in, loading and the address of the server all take place in the same card.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy,
    QStackedLayout, QVBoxLayout, QWidget,
)

from centermanager.core.application_identity import DOWNLOAD_PAGE
from centermanager.core.version import APPLICATION_VERSION
from centermanager.ui.assets import LOGO, asset_path
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.motion import Spinner
from centermanager.ui.design_system.tokens import (
    COLORS, COMPONENT_METRICS, FONT_FAMILY, FONT_WEIGHTS, RADIUS, SPACING, TYPOGRAPHY,
)

SIGN_IN_TEXT = "Đăng nhập"
SIGNING_IN_TEXT = "Đang đăng nhập…"
FORGOTTEN_TEXT = "Quên mật khẩu? Hãy báo quản trị viên của trung tâm để được cấp lại."
_LOGO_SIZE = QSize(340, 195)
# A dialog that stands like a window of its own.
LARGE_WINDOW_FLAGS = (
    Qt.WindowType.Window | Qt.WindowType.WindowTitleHint
    | Qt.WindowType.WindowSystemMenuHint | Qt.WindowType.WindowMinMaxButtonsHint
    | Qt.WindowType.WindowCloseButtonHint
)
LARGE_WINDOW_MINIMUM = (480, 560)


def _shadow(widget: QWidget, blur: int, down: int, alpha: int) -> None:
    effect = QGraphicsDropShadowEffect(widget)
    color = QColor(COLORS["sign_in_end"])
    color.setAlpha(alpha)
    effect.setColor(color)
    effect.setBlurRadius(blur)
    effect.setOffset(0, down)
    widget.setGraphicsEffect(effect)


class _Introduction(QWidget):
    """Logo, the name of the app and one sentence on a light ground."""

    _GLOWS = (
        (0.12, 0.18, 0.32, "sign_in_glow_orange"),
        (0.84, 0.12, 0.30, "sign_in_glow_red"),
        (0.88, 0.84, 0.42, "sign_in_glow_blue"),
    )

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(64, 32, 48, 32)
        layout.setSpacing(SPACING["lg"])
        layout.addStretch()
        frame = QWidget(self)
        frame.setObjectName("SignInLogoFrame")
        frame.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        inside = QHBoxLayout(frame)
        inside.setContentsMargins(16, 12, 16, 12)
        self.logo = QLabel(frame)
        self.logo.setAccessibleName("AnTechKids – Chạm công nghệ, mở tương lai")
        self.logo.setFixedSize(_LOGO_SIZE)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scale = self.devicePixelRatioF()
        picture = QPixmap(asset_path(LOGO)).scaled(
            _LOGO_SIZE * scale, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        picture.setDevicePixelRatio(scale)
        self.logo.setPixmap(picture)
        inside.addWidget(self.logo)
        _shadow(frame, 24, 6, 26)
        layout.addWidget(frame, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addSpacing(SPACING["sm"])
        for name, text in (
            ("SignInApp", "ANTECHKIDS · QUẢN LÝ TRUNG TÂM"),
            ("SignInClaim", "Cả trung tâm\ntrong một ứng dụng."),
            ("SignInWords",
             "Học sinh, lớp học, điểm danh và học phí, luôn cập nhật cho cả trung tâm."),
        ):
            label = QLabel(text, self)
            label.setObjectName(name)
            label.setWordWrap(True)
            label.setMaximumWidth(460 if name == "SignInWords" else 560)
            layout.addWidget(label)
        layout.addStretch()
        self.setStyleSheet(
            f"""
            QWidget#SignInLogoFrame {{
                background: {COLORS['surface_page']}; border-radius: {RADIUS['xl']}px;
            }}
            QLabel {{ font-family: {FONT_FAMILY}; background: transparent; }}
            QLabel#SignInApp {{
                color: {COLORS['action_primary_hover']};
                font-size: {TYPOGRAPHY['body_small']}px; font-weight: {FONT_WEIGHTS['bold']};
                letter-spacing: 1px;
            }}
            QLabel#SignInClaim {{
                color: {COLORS['sign_in_title']}; font-size: 38px;
                font-weight: {FONT_WEIGHTS['bold']};
            }}
            QLabel#SignInWords {{
                color: {COLORS['text_secondary']}; font-size: {TYPOGRAPHY['card_title']}px;
            }}
            """
        )

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        area = QRectF(self.rect())
        painter.fillRect(area, QColor(COLORS["sign_in_intro"]))
        for x, y, reach, name in self._GLOWS:
            center = QPointF(area.width() * x, area.height() * y)
            glow = QRadialGradient(center, max(area.width(), area.height()) * reach)
            color = QColor(COLORS[name])
            glow.setColorAt(0, color)
            color.setAlpha(0)
            glow.setColorAt(1, color)
            painter.fillRect(area, glow)
        painter.end()


class _CardSide(QWidget):
    """The blue ground behind the card."""

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        ground = QLinearGradient(0, 0, 0, self.height())
        ground.setColorAt(0, QColor(COLORS["sign_in_start"]))
        ground.setColorAt(1, QColor(COLORS["sign_in_end"]))
        painter.fillRect(self.rect(), ground)
        painter.end()


class SignInPage(QWidget):
    """Fills a window; ``add`` puts what the card shows one after the other into it."""

    change_server_clicked = Signal()

    def __init__(
        self, parent: Optional[QWidget] = None, *, server_name: Optional[str] = None
    ) -> None:
        """With ``server_name`` the page names the server and offers to change it."""
        super().__init__(parent)
        self.introduction = _Introduction(self)
        side = _CardSide(self)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        for widget, share in ((self.introduction, 55), (side, 45)):
            policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            policy.setHorizontalStretch(share)
            widget.setSizePolicy(policy)
            row.addWidget(widget)

        self.card = QWidget(side)
        self.card.setObjectName("SignInCard")
        self.card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.card.setMaximumWidth(COMPONENT_METRICS["sign_in_card_width"])
        self.card.setMaximumHeight(COMPONENT_METRICS["sign_in_card_height"])
        self.card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._shown = QStackedLayout(self.card)
        self._shown.setContentsMargins(0, 0, 0, 0)
        _shadow(self.card, 40, 16, 90)

        foot = QHBoxLayout()
        foot.setSpacing(SPACING["xs"])
        foot.addStretch()
        self.server_label = QLabel(side)
        between = QLabel("·", side)
        between.hide()
        between.setStyleSheet(f"color: {COLORS['text_inverse']};")
        self.server_label.setTextFormat(Qt.TextFormat.PlainText)
        self.change_server_button = QPushButton("Đổi máy chủ", side)
        self.change_server_button.setAutoDefault(False)  # Enter signs in
        self.change_server_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.change_server_button.clicked.connect(lambda: self.change_server_clicked.emit())
        self.version_label = QLabel(f"Phiên bản {APPLICATION_VERSION}", side)
        if server_name is None:
            self.server_label.hide()
            self.change_server_button.hide()
        else:
            self.server_label.setText(f"Máy chủ: {server_name}")
            between.show()
            self.version_label.setText(f"· {self.version_label.text()}")
        for widget in (self.server_label, between, self.change_server_button, self.version_label):
            foot.addWidget(widget)
        foot.addStretch()

        column = QVBoxLayout(side)
        column.setContentsMargins(SPACING["xl"], SPACING["lg"], SPACING["xl"], SPACING["md"])
        column.setSpacing(SPACING["md"])
        middle = QVBoxLayout()
        middle.addStretch(1)
        across = QHBoxLayout()
        across.addStretch(1)
        across.addWidget(self.card, 1000)
        across.addStretch(1)
        middle.addLayout(across, 1000)
        middle.addStretch(1)
        column.addLayout(middle, 1)
        column.addLayout(foot)
        side.setStyleSheet(
            f"""
            QWidget#SignInCard {{
                background: {COLORS['surface_page']}; border-radius: {RADIUS['xl']}px;
            }}
            """
        )
        self.server_label.setStyleSheet(f"color: {COLORS['text_inverse']};")
        self.version_label.setStyleSheet(f"color: {COLORS['text_inverse']};")
        self.change_server_button.setStyleSheet(
            f"""
            QPushButton {{
                min-height: 24px; padding: 0 {SPACING['xs']}px; color: {COLORS['text_inverse']};
                background: transparent; border: 2px solid transparent;
                font-weight: {FONT_WEIGHTS['semibold']}; text-decoration: underline;
            }}
            QPushButton:hover {{ background: {COLORS['menu_item_active']}; }}
            QPushButton:focus {{ border-color: {COLORS['focus_on_dark']}; }}
            QPushButton:disabled {{ color: {COLORS['menu_text_quiet']}; background: transparent;
                border: 2px solid transparent; }}
            """
        )

    def add(self, content: QWidget) -> None:
        self._shown.addWidget(content)

    def show_in_card(self, content: QWidget) -> None:
        self._shown.setCurrentWidget(content)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.introduction.setVisible(
            self.width() >= COMPONENT_METRICS["sign_in_narrow_breakpoint"]
        )


def card_layout(content: QWidget) -> QVBoxLayout:
    layout = QVBoxLayout(content)
    layout.setContentsMargins(*[SPACING["xxl"]] * 4)
    layout.setSpacing(SPACING["sm"])
    return layout


def card_title(text: str, parent: QWidget) -> QLabel:
    title = QLabel(text, parent)
    title.setStyleSheet(
        f"color: {COLORS['sign_in_title']}; font-size: 26px; font-weight: {FONT_WEIGHTS['bold']};"
    )
    return title


FIELD_STYLE = (
    f"QLineEdit {{ min-height: 40px; padding: 0 {SPACING['md']}px; "
    f"font-size: {TYPOGRAPHY['body_large']}px; border-radius: {RADIUS['lg']}px; }}"
)


class BusyButton(QPushButton):
    """The one button of the card; says what goes on while it waits."""

    def __init__(self, text: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self._idle_text = text
        set_role(self, "primary")
        self.spinner = Spinner(18, self, on_dark=True)
        self.spinner.hide()
        self.setMinimumHeight(46)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            f"QPushButton {{ font-size: {TYPOGRAPHY['body_large']}px; "
            f"border-radius: {RADIUS['lg']}px; }}"
            f"QPushButton[busy=\"true\"]:disabled {{ background: {COLORS['text_secondary']}; "
            f"color: {COLORS['text_inverse']}; border-color: {COLORS['text_secondary']}; }}"
        )

    def set_busy(self, text: Optional[str]) -> None:
        """``text`` says what goes on; None ends it."""
        self.setText(text or self._idle_text)
        self.setEnabled(text is None)
        self.setProperty("busy", text is not None)
        self.style().unpolish(self)
        self.style().polish(self)
        self.spinner.setVisible(text is not None)
        self._place_spinner()

    def _place_spinner(self) -> None:
        words = self.fontMetrics().horizontalAdvance(self.text())
        self.spinner.move(
            (self.width() - words) // 2 - self.spinner.width() - SPACING["sm"],
            (self.height() - self.spinner.height()) // 2,
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_spinner()


class SignInForm(QWidget):
    """User name, password and what went wrong. Nothing moves when a message appears."""

    def __init__(self, parent: Optional[QWidget] = None, *, title: str = SIGN_IN_TEXT,
                 subtitle: str = "Dành cho quản lý, giáo viên và nhân viên.") -> None:
        super().__init__(parent)
        layout = card_layout(self)
        layout.addWidget(card_title(title, self))
        layout.addWidget(set_role(QLabel(subtitle, self), "quiet"))
        layout.addSpacing(SPACING["xs"])

        self.username_edit = self._field(layout, "Tên đăng nhập", "Nhập tên đăng nhập")
        self.password_edit = self._field(layout, "Mật khẩu", "Nhập mật khẩu")
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setTextMargins(0, 0, 62, 0)
        self.show_password_button = QPushButton("Hiện", self.password_edit)
        set_role(self.show_password_button, "link")
        self.show_password_button.setStyleSheet("QPushButton { min-height: 28px; }")
        self.show_password_button.setAutoDefault(False)
        self.show_password_button.setAccessibleName("Hiện mật khẩu")
        self.show_password_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_password_button.clicked.connect(self._show_or_hide_password)
        inside = QHBoxLayout(self.password_edit)
        inside.setContentsMargins(0, 0, 4, 0)
        inside.addStretch()
        inside.addWidget(self.show_password_button)

        self.error_label = set_role(QLabel(self), "error")
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        self._keep_place(self.error_label)
        # Two lines, so the card keeps its shape.
        self.error_label.setMinimumHeight(self.fontMetrics().lineSpacing() * 2 + 4)
        layout.addWidget(self.error_label)

        self.login_btn = BusyButton(SIGN_IN_TEXT, self)
        self.login_btn.setDefault(True)  # Enter in a field presses it
        layout.addWidget(self.login_btn)

        # One place for what belongs to the moment: giving up, or help.
        below = QWidget(self)
        self._below = QStackedLayout(below)
        self.hint_label = set_role(QLabel(FORGOTTEN_TEXT, below), "note")
        self.hint_label.setWordWrap(True)
        self.cancel_btn = QPushButton("Hủy", below)
        set_role(self.cancel_btn, "link")
        self.cancel_btn.setAutoDefault(False)
        self.download_label = QLabel(f'<a href="{DOWNLOAD_PAGE}">Mở trang tải bản mới</a>', below)
        self.download_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.download_label.setOpenExternalLinks(True)
        for widget in (self.hint_label, self.cancel_btn, self.download_label):
            self._below.addWidget(widget)
        below.setMinimumHeight(62)
        layout.addWidget(below)
        layout.addStretch()
        QWidget.setTabOrder(self.username_edit, self.password_edit)
        QWidget.setTabOrder(self.password_edit, self.show_password_button)
        QWidget.setTabOrder(self.show_password_button, self.login_btn)
        QWidget.setTabOrder(self.login_btn, self.cancel_btn)

    @staticmethod
    def _keep_place(widget: QWidget) -> None:
        policy = widget.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        widget.setSizePolicy(policy)

    def _field(self, layout: QVBoxLayout, label: str, placeholder: str) -> QLineEdit:
        name = set_role(QLabel(label, self), "strong")
        edit = QLineEdit(self)
        edit.setPlaceholderText(placeholder)
        edit.setAccessibleName(label)
        edit.setStyleSheet(FIELD_STYLE)
        name.setBuddy(edit)
        layout.addWidget(name)
        layout.addWidget(edit)
        return edit

    def _show_or_hide_password(self) -> None:
        hidden = self.password_edit.echoMode() == QLineEdit.EchoMode.Password
        self.password_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if hidden else QLineEdit.EchoMode.Password
        )
        self.show_password_button.setText("Ẩn" if hidden else "Hiện")
        self.show_password_button.setAccessibleName("Ẩn mật khẩu" if hidden else "Hiện mật khẩu")
        self.password_edit.setFocus()

    def set_waiting(self, waiting: bool) -> None:
        if waiting:
            self.error_label.setVisible(False)
        for field in (self.username_edit, self.password_edit, self.show_password_button):
            field.setEnabled(not waiting)
        self.login_btn.set_busy(SIGNING_IN_TEXT if waiting else None)
        self._below.setCurrentWidget(self.cancel_btn if waiting else self.resting_widget())

    def resting_widget(self) -> QWidget:
        """What stands below the button while nothing goes on."""
        return self.hint_label

    def show_error(self, message: str, *, offer_download: bool = False) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)
        self._below.setCurrentWidget(
            self.download_label if offer_download else self.resting_widget()
        )


__all__ = [
    "BusyButton", "FIELD_STYLE", "FORGOTTEN_TEXT", "LARGE_WINDOW_FLAGS", "LARGE_WINDOW_MINIMUM", "SIGNING_IN_TEXT", "SIGN_IN_TEXT", "SignInForm",
    "SignInPage", "card_layout", "card_title",
]
