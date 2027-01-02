# -*- coding: utf-8 -*-
"""Desktop production polish helpers for CenterManager.

UI-PROD-09 keeps desktop-only presentation behavior outside business screens:
window placement, geometry persistence, shell-safe text elision, and global
native-widget polish. Visual values continue to come from Design System V2
semantic tokens.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QRect, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPalette, QResizeEvent
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QSizePolicy, QWidget

from centermanager.ui.assets import asset_path

from .tokens import (
    COLORS, COMPONENT_METRICS, CONTROL_SIZES, FONT_FAMILY, FONT_WEIGHTS, RADIUS, SPACING, TYPOGRAPHY,
)
from .vietnamese import speak_vietnamese

_SETTINGS_ORGANIZATION = "AnTechKids"
_SETTINGS_APPLICATION = "CenterManager"
_GEOMETRY_KEY = "ui/desktop/window_geometry"


class ElidedLabel(QLabel):
    """QLabel that visually elides long text while preserving its public text.

    ``text()`` deliberately returns the full semantic value so existing shell
    contracts, accessibility tools, and callers are not coupled to the amount
    of horizontal space currently available on screen.
    """

    def __init__(
        self,
        text: str = "",
        *,
        elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._full_text = ""
        self._elide_mode = elide_mode
        super().__init__("", parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt public API compatibility
        self._full_text = str(text)
        self.updateGeometry()
        self.setToolTip(self._full_text)
        self.setAccessibleName(self._full_text)
        self._refresh_display_text()

    def text(self) -> str:  # noqa: N802 - Qt public API compatibility
        return self._full_text

    def displayed_text(self) -> str:
        """Return the currently rendered (possibly elided) text."""
        return QLabel.text(self)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt public API compatibility
        hint = super().minimumSizeHint()
        return QSize(0, hint.height())

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt public API compatibility
        self.ensurePolished()
        hint = super().sizeHint()
        width = 2 + self.fontMetrics().horizontalAdvance(self._full_text)
        return QSize(width, hint.height())

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._refresh_display_text()

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.updateGeometry()

    def _refresh_display_text(self) -> None:
        available_width = self.contentsRect().width()
        if available_width <= 0:
            rendered = self._full_text
        else:
            rendered = self.fontMetrics().elidedText(
                self._full_text,
                self._elide_mode,
                available_width,
            )
        QLabel.setText(self, rendered)


def desktop_stylesheet() -> str:
    """How the plain widgets of Qt look, so that a page needs no stylesheet of its own.

    A label or button says what it is with the property ``role`` (see ``set_role``).
    """
    line = f"{COMPONENT_METRICS['border_width']}px solid"
    fields = "QLineEdit, QComboBox, QAbstractSpinBox, QPlainTextEdit, QTextEdit"
    return f"""
        QWidget {{
            font-family: {FONT_FAMILY};
            font-size: {TYPOGRAPHY['body']}px;
            color: {COLORS['text_primary']};
        }}
        QDialog, QMessageBox {{ background: {COLORS['surface_page']}; }}
        QLabel {{ background: transparent; }}
        QLabel[role="pageTitle"] {{
            font-size: {TYPOGRAPHY['page_title']}px; font-weight: {FONT_WEIGHTS['bold']};
        }}
        QLabel[role="sectionTitle"] {{
            font-size: {TYPOGRAPHY['card_title']}px; font-weight: {FONT_WEIGHTS['bold']};
        }}
        QLabel[role="strong"] {{ font-weight: {FONT_WEIGHTS['semibold']}; }}
        QLabel[role="bigValue"] {{ font-size: 22px; font-weight: {FONT_WEIGHTS['semibold']}; }}
        QLabel[role="bigDebt"] {{
            font-size: 28px; font-weight: {FONT_WEIGHTS['bold']}; color: {COLORS['state_danger']};
        }}
        QLabel[role="value"] {{
            font-size: {TYPOGRAPHY['stat_value']}px; font-weight: {FONT_WEIGHTS['bold']};
        }}
        QLabel[role="quiet"] {{ color: {COLORS['text_secondary']}; }}
        QLabel[role="caption"] {{
            color: {COLORS['text_secondary']}; font-size: {TYPOGRAPHY['caption']}px;
        }}
        QLabel[role="error"] {{ color: {COLORS['state_danger']}; }}
        QLabel[role="attention"] {{ color: {COLORS['state_warning']}; }}
        QLabel[role="done"] {{ color: {COLORS['state_success']}; }}
        QLabel[role="info"] {{ color: {COLORS['state_info']}; }}
        QLabel[role="note"] {{
            background: {COLORS['blue_50']}; color: {COLORS['text_secondary']};
            border-radius: {RADIUS['md']}px; padding: {SPACING['sm']}px {SPACING['md']}px;
        }}
        QFrame[role="card"] {{
            background: {COLORS['surface_card']};
            border: {line} {COLORS['border_default']};
            border-radius: {RADIUS['lg']}px;
        }}
        QFrame[role="card"] QLabel {{ border: none; }}

        QPushButton {{
            background: {COLORS['surface_card']};
            color: {COLORS['text_primary']};
            border: {line} {COLORS['border_strong']};
            border-radius: {RADIUS['md']}px;
            padding: 0 {SPACING['lg']}px;
            min-height: {CONTROL_SIZES['md']['height'] - 2}px;
            font-weight: {FONT_WEIGHTS['semibold']};
        }}
        QPushButton:hover {{
            background: {COLORS['surface_hover']}; border-color: {COLORS['action_primary']};
        }}
        QPushButton:pressed {{ background: {COLORS['surface_pressed']}; }}
        QPushButton:focus {{ border: 2px solid {COLORS['focus_ring']}; }}
        /* The main button is the rightmost one, as in every dialog of the app. */
        QDialogButtonBox {{ button-layout: 3; }}
        QPushButton[role="primary"], QMessageBox QPushButton:default,
        QDialogButtonBox QPushButton[role="primary"] {{
            background: {COLORS['action_primary']}; color: {COLORS['text_inverse']};
            border-color: {COLORS['action_primary']};
        }}
        QPushButton[role="primary"]:hover, QMessageBox QPushButton:default:hover {{
            background: {COLORS['action_primary_hover']};
        }}
        QPushButton[role="primary"]:focus, QMessageBox QPushButton:default:focus {{
            border: 2px solid {COLORS['focus_on_dark']};
        }}
        QPushButton[role="danger"] {{
            color: {COLORS['state_danger']}; border-color: {COLORS['state_danger']};
        }}
        QPushButton[role="danger"]:hover {{ background: {COLORS['state_danger_hover_bg']}; }}
        QPushButton[role="link"] {{
            background: transparent; color: {COLORS['action_primary']};
            border: {line} transparent; padding: 0 {SPACING['sm']}px;
        }}
        QPushButton[role="link"]:hover {{ background: {COLORS['blue_50']}; }}
        QPushButton[role="link"]:focus {{ border: 2px solid {COLORS['focus_ring']}; }}
        QPushButton:disabled, QPushButton:disabled:hover,
        QPushButton[role="primary"]:disabled, QPushButton[role="danger"]:disabled {{
            background: {COLORS['surface_disabled']}; color: {COLORS['text_disabled']};
            border: {line} {COLORS['border_default']};
        }}
        QPushButton::menu-indicator {{
            image: url("{asset_path('chevron-down.svg')}");
            subcontrol-origin: padding; subcontrol-position: center right;
            width: 12px; height: 12px; right: 8px;
        }}
        QToolButton {{
            background: transparent; border: {line} transparent;
            border-radius: {RADIUS['md']}px; padding: {SPACING['xs']}px {SPACING['sm']}px;
        }}
        QToolButton:hover {{ background: {COLORS['surface_hover']}; }}
        QToolButton:focus {{ border: 2px solid {COLORS['focus_ring']}; }}

        {fields} {{
            background: {COLORS['surface_card']};
            border: {line} {COLORS['border_strong']};
            border-radius: {RADIUS['md']}px;
            padding: 0 {SPACING['sm']}px;
            selection-background-color: {COLORS['action_primary']};
            selection-color: {COLORS['text_inverse']};
        }}
        QLineEdit, QComboBox, QAbstractSpinBox {{
            min-height: {CONTROL_SIZES['md']['height'] - 2}px;
        }}
        QPlainTextEdit, QTextEdit {{ padding: {SPACING['xs']}px; }}
        QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus,
        QPlainTextEdit:focus, QTextEdit:focus {{
            border: 2px solid {COLORS['focus_ring']};
        }}
        QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled,
        QPlainTextEdit:disabled, QTextEdit:disabled,
        QLineEdit:read-only, QPlainTextEdit:read-only, QTextEdit:read-only {{
            background: {COLORS['surface_disabled']};
        }}
        QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled {{
            color: {COLORS['text_secondary']};
        }}
        QAbstractSpinBox QLineEdit, QComboBox QLineEdit {{
            border: none; min-height: 0; padding: 0; background: transparent;
        }}
        QComboBox::drop-down {{ border: none; width: 28px; }}
        QComboBox::down-arrow, QDateEdit::down-arrow, QDateTimeEdit::down-arrow {{
            image: url("{asset_path('chevron-down.svg')}"); width: 12px; height: 12px;
        }}
        QDateEdit::drop-down, QDateTimeEdit::drop-down {{ border: none; width: 28px; }}
        QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
            border: none; width: 22px; background: transparent;
        }}
        QAbstractSpinBox::up-arrow {{
            image: url("{asset_path('chevron-up.svg')}"); width: 10px; height: 10px;
        }}
        QAbstractSpinBox::down-arrow {{
            image: url("{asset_path('chevron-down.svg')}"); width: 10px; height: 10px;
        }}
        QComboBox QAbstractItemView {{
            background: {COLORS['surface_page']};
            border: {line} {COLORS['border_default']};
            selection-background-color: {COLORS['action_primary_selected']};
            selection-color: {COLORS['action_primary_hover']};
        }}
        QCheckBox, QRadioButton {{ spacing: {SPACING['sm']}px; }}
        QCheckBox::indicator, QAbstractItemView::indicator {{
            width: 16px; height: 16px; border-radius: {RADIUS['sm']}px;
            border: {line} {COLORS['gray_500']}; background: {COLORS['surface_card']};
        }}
        QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {{
            background: {COLORS['action_primary']}; border-color: {COLORS['action_primary']};
            image: url("{asset_path('check-white.svg')}");
        }}
        QCheckBox::indicator:disabled {{ background: {COLORS['gray_200']}; }}
        QCheckBox:focus, QRadioButton:focus {{
            color: {COLORS['action_primary_hover']}; text-decoration: underline;
        }}
        QGroupBox {{
            border: {line} {COLORS['border_default']}; border-radius: {RADIUS['lg']}px;
            margin-top: {SPACING['md']}px; padding: {SPACING['md']}px;
            font-weight: {FONT_WEIGHTS['semibold']};
        }}
        QGroupBox::title {{
            subcontrol-origin: margin; left: {SPACING['md']}px; padding: 0 {SPACING['xs']}px;
        }}

        QToolTip {{
            background: {COLORS['gray_900']}; color: {COLORS['text_inverse']}; border: none;
            padding: {SPACING['xs']}px {SPACING['sm']}px;
            font-size: {TYPOGRAPHY['caption']}px;
        }}
        QMenu {{
            background: {COLORS['surface_page']};
            border: {line} {COLORS['border_default']};
            padding: {SPACING['xs']}px;
        }}
        QMenu::item {{
            padding: {SPACING['sm']}px {SPACING['xl']}px {SPACING['sm']}px {SPACING['md']}px;
            border-radius: {RADIUS['sm']}px;
        }}
        QMenu::item:selected {{ background: {COLORS['surface_pressed']}; }}
        QMenu::item:disabled {{ color: {COLORS['text_disabled']}; }}
        QMenu::separator {{
            height: 1px; background: {COLORS['border_subtle']};
            margin: {SPACING['xs']}px {SPACING['sm']}px;
        }}

        QTableView, QTreeView, QListView {{
            background: {COLORS['surface_card']};
            alternate-background-color: {COLORS['surface_card']};
            border: {line} {COLORS['border_default']};
            border-radius: {RADIUS['lg']}px;
            gridline-color: transparent;
            selection-background-color: {COLORS['action_primary_selected']};
            selection-color: {COLORS['text_primary']};
            outline: none;
        }}
        QTableView:focus, QTreeView:focus, QListView:focus {{
            border-color: {COLORS['focus_ring']};
        }}
        QTableView::item {{
            padding: 0 {SPACING['md']}px;
            border-bottom: {line} {COLORS['border_subtle']};
        }}
        QTableView::item:hover, QTreeView::item:hover, QListView::item:hover {{
            background: {COLORS['surface_hover']};
        }}
        QTableView::item:selected, QTreeView::item:selected, QListView::item:selected {{
            background: {COLORS['action_primary_selected']}; color: {COLORS['text_primary']};
        }}
        QHeaderView {{ background: transparent; border: none; }}
        QHeaderView::section {{
            background: {COLORS['surface_app']}; color: {COLORS['text_secondary']};
            border: none; border-bottom: {line} {COLORS['border_default']};
            padding: 0 {SPACING['md']}px;
            font-size: {TYPOGRAPHY['caption']}px; font-weight: {FONT_WEIGHTS['semibold']};
        }}
        QTableCornerButton::section {{ background: {COLORS['surface_app']}; border: none; }}

        QTabWidget::pane {{
            border: none; border-top: {line} {COLORS['border_default']};
        }}
        QTabBar {{ background: transparent; }}
        QTabBar::tab {{
            background: transparent; color: {COLORS['text_secondary']};
            border: none;
            border-bottom: {COMPONENT_METRICS['tab_indicator_width']}px solid transparent;
            padding: 0 {SPACING['lg']}px;
            min-height: {COMPONENT_METRICS['tab_height']}px;
            font-weight: {FONT_WEIGHTS['semibold']};
        }}
        QTabBar::tab:hover {{
            color: {COLORS['text_primary']}; background: {COLORS['surface_hover']};
        }}
        QTabBar::tab:selected {{
            color: {COLORS['action_primary']}; border-bottom-color: {COLORS['action_primary']};
        }}
        QTabBar::tab:focus {{ background: {COLORS['blue_50']}; }}
        QTabBar::tab:disabled {{ color: {COLORS['text_disabled']}; }}

        QProgressBar {{
            background: {COLORS['gray_200']}; border: none; border-radius: {RADIUS['sm']}px;
            text-align: center; min-height: 18px;
        }}
        QProgressBar::chunk {{
            background: {COLORS['brand_blue_300']}; border-radius: {RADIUS['sm']}px;
        }}
        QProgressBar[role="thin"] {{ min-height: 6px; max-height: 6px; border-radius: 3px; }}
        QProgressBar[role="thin"]::chunk {{
            background: {COLORS['action_primary']}; border-radius: 3px;
        }}
        QScrollArea {{ background: transparent; border: none; }}
        QScrollBar:vertical {{ background: transparent; width: {SPACING['md']}px; margin: 0; }}
        QScrollBar:horizontal {{ background: transparent; height: {SPACING['md']}px; margin: 0; }}
        QScrollBar::handle:vertical {{
            background: {COLORS['gray_400']}; min-height: {SPACING['xxl']}px;
            border-radius: 3px; margin: 3px;
        }}
        QScrollBar::handle:horizontal {{
            background: {COLORS['gray_400']}; min-width: {SPACING['xxl']}px;
            border-radius: 3px; margin: 3px;
        }}
        QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: {COLORS['gray_500']}; }}
        QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
            background: transparent; width: 0; height: 0;
        }}
    """


def set_role(widget: QWidget, role: str) -> QWidget:
    """Say what a plain label, button or frame is; the one stylesheet does the rest."""
    if widget.property("role") != role:
        widget.setProperty("role", role)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
    return widget


def use_app_style(app: Optional[QApplication] = None) -> None:
    """Dress every window of the app, dialogs without a parent included; once."""
    app = app or QApplication.instance()
    if app is not None and not app.property("centerManagerStyle"):
        app.setProperty("centerManagerStyle", True)
        app.setStyleSheet(desktop_stylesheet())
        ground = app.palette()
        ground.setColor(QPalette.ColorRole.Window, QColor(COLORS["surface_page"]))
        app.setPalette(ground)
        speak_vietnamese(app)


def _settings() -> QSettings:
    return QSettings(_SETTINGS_ORGANIZATION, _SETTINGS_APPLICATION)


@dataclass(frozen=True)
class WindowPlace:
    """Where a window stands, so that the next one can stand for it."""

    geometry: QRect
    maximized: bool

    @classmethod
    def of(cls, window: QWidget) -> WindowPlace:
        maximized = window.isMaximized()
        return cls(window.normalGeometry() if maximized else window.geometry(), maximized)

    def give_to(self, window: QWidget) -> None:
        """Before or after it is shown."""
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMaximized)
        if self.geometry.isValid():
            window.setGeometry(self.geometry)
        if self.maximized:
            window.setWindowState(window.windowState() | Qt.WindowState.WindowMaximized)


def place_first_window(window: QWidget, *, settings: Optional[QSettings] = None) -> None:
    """As the app was left the last time; the very first time it fills the screen."""
    if not apply_desktop_window_policy(window, settings=settings):
        window.setWindowState(window.windowState() | Qt.WindowState.WindowMaximized)


def _is_window_on_available_screen(window: QWidget) -> bool:
    frame = window.frameGeometry()
    screens = QGuiApplication.screens()
    return any(frame.intersects(screen.availableGeometry()) for screen in screens)


def apply_desktop_window_policy(
    window: QWidget,
    *,
    settings: Optional[QSettings] = None,
) -> bool:
    """Restore valid geometry or choose a centered, screen-aware first size.

    Returns ``True`` when persisted geometry was restored. The default size is
    intentionally derived from the available desktop rather than a second set
    of hard-coded layout constants; MainWindow's existing minimum size remains
    authoritative.
    """
    settings = settings or _settings()
    stored_geometry = settings.value(_GEOMETRY_KEY)
    if stored_geometry and window.restoreGeometry(stored_geometry):
        if _is_window_on_available_screen(window):
            return True

    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return False

    available = screen.availableGeometry()
    minimum = window.minimumSize()
    target_width = max(minimum.width(), int(available.width() * 0.86))
    target_height = max(minimum.height(), int(available.height() * 0.86))
    target_width = min(target_width, available.width()) if available.width() >= minimum.width() else minimum.width()
    target_height = min(target_height, available.height()) if available.height() >= minimum.height() else minimum.height()

    window.resize(target_width, target_height)
    x = max(available.x(), available.x() + (available.width() - target_width) // 2)
    y = max(available.y(), available.y() + (available.height() - target_height) // 2)
    window.move(x, y)
    return False


class DesktopWindowPolisher(QObject):
    """Persist desktop geometry without coupling MainWindow close logic to UI."""

    def __init__(
        self,
        window: QMainWindow,
        *,
        settings: Optional[QSettings] = None,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._settings = settings or _settings()
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(250)
        self._save_timer.timeout.connect(self.save_geometry)
        window.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self._window and event.type() in (
            QEvent.Type.Move,
            QEvent.Type.Resize,
            QEvent.Type.WindowStateChange,
        ):
            if self._window.isVisible() and not self._window.isMinimized():
                self._save_timer.start()
        return super().eventFilter(watched, event)

    def save_geometry(self) -> None:
        if self._window.isMinimized():
            return
        self._settings.setValue(_GEOMETRY_KEY, self._window.saveGeometry())


def install_desktop_polish(window: QWidget) -> Optional[DesktopWindowPolisher]:
    """Install UI-PROD-09 behavior once on an owning QMainWindow."""
    if not isinstance(window, QMainWindow):
        return None

    existing = getattr(window, "_desktop_polish_controller", None)
    if isinstance(existing, DesktopWindowPolisher):
        return existing

    use_app_style()
    apply_desktop_window_policy(window)
    controller = DesktopWindowPolisher(window)
    window._desktop_polish_controller = controller
    return controller


__all__ = [
    "DesktopWindowPolisher",
    "WindowPlace",
    "place_first_window",
    "ElidedLabel",
    "apply_desktop_window_policy",
    "desktop_stylesheet",
    "set_role",
    "use_app_style",
    "install_desktop_polish",
]
