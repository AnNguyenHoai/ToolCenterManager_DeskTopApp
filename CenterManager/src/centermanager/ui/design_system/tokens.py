# -*- coding: utf-8 -*-
"""CenterManager Design System V2 tokens.

This module is the single source of truth for visual constants. Product UI
code may consume semantic tokens from here (preferably through ``theme.py``)
but must not define competing palettes or spacing/type scales.

UI-PROD-01 keeps legacy token names as aliases so existing screens can migrate
incrementally. UI-PROD-02 adds component geometry; UI-PROD-03 adds shell metrics;
UI-PROD-05 adds shared data-heavy interaction metrics.
"""
from __future__ import annotations

TOKEN_SCHEMA_VERSION = 2

# ---------------------------------------------------------------------------
# Color
# ---------------------------------------------------------------------------
COLORS = {
    "brand_blue_300": "#8fbdf0",
    "brand_blue_500": "#1565c0",
    "brand_blue_700": "#1565c0",
    "brand_blue_900": "#0d47a1",
    "brand_orange_300": "#f2b27e",
    "brand_orange_500": "#a84300",
    "brand_orange_700": "#8f3900",
    "gray_50": "#f5f7fa",
    "gray_100": "#f5f7fa",
    "gray_200": "#e9edf2",
    "gray_300": "#dfe4ea",
    "gray_400": "#c9d1da",
    "gray_500": "#8a94a0",
    "gray_600": "#5b6673",
    "gray_700": "#4d5763",
    "gray_800": "#363f4a",
    "gray_900": "#1a1a1a",
    "green_50": "#e3f1e5",
    "green_800": "#1f6023",
    "amber_50": "#fff0dc",
    "amber_800": "#8f3900",
    "red_50": "#fdecea",
    "red_100": "#fadcd9",
    "red_200": "#f5c6c2",
    "red_700": "#b3261e",
    "red_800": "#b3261e",
    "cyan_50": "#dcebfb",
    "cyan_700": "#0d47a1",
    "blue_50": "#eaf2fc",
    "blue_100": "#dcebfb",
    "surface_app": "#f5f7fa",
    "surface_page": "#ffffff",
    "surface_card": "#ffffff",
    "surface_hover": "#f3f8fe",
    "surface_pressed": "#dcebfb",
    "surface_disabled": "#f5f7fa",
    "text_primary": "#1a1a1a",
    "text_secondary": "#4d5763",
    "text_muted": "#4d5763",
    "text_disabled": "#8a94a0",
    "text_inverse": "#ffffff",
    "border_default": "#dfe4ea",
    "border_subtle": "#e9edf2",
    "border_strong": "#c9d1da",
    "focus_ring": "#1565c0",
    "action_primary": "#1565c0",
    "action_primary_hover": "#0d47a1",
    "action_primary_selected": "#dcebfb",
    "action_accent": "#a84300",
    "action_accent_hover": "#8f3900",
    "state_success": "#1f6023",
    "state_success_bg": "#e3f1e5",
    "state_warning": "#8f3900",
    "state_warning_bg": "#fff0dc",
    "state_danger": "#b3261e",
    "state_danger_bg": "#fdecea",
    "state_danger_hover_bg": "#fdecea",
    "state_danger_pressed_bg": "#f5c6c2",
    "state_info": "#0d47a1",
    "state_info_bg": "#dcebfb",
    "shadow_color": "#000000",
    # The menu on the left
    "menu_surface": "#0d47a1",
    "menu_item_active": "#1f5fbd",
    "menu_item_hover": "#1a55ae",
    "menu_text": "#ffffff",
    "menu_text_quiet": "#d3e2f8",
    "menu_line": "#3a6cb8",
    "menu_button_border": "#6f9bdb",
    "focus_on_dark": "#8fbdf0",
    # The sign-in page
    "sign_in_start": "#135eb2",
    "sign_in_end": "#022f7e",
    "sign_in_title": "#022f7e",
    "sign_in_intro": "#fbfcfe",
    "sign_in_glow_orange": "#fdebd3",
    "sign_in_glow_red": "#fbe3e3",
    "sign_in_glow_blue": "#d6e8f6",
}

COLORS.update({
    "primary": COLORS["action_primary"],
    "primary_light": COLORS["brand_blue_300"],
    "primary_dark": COLORS["action_primary_hover"],
    "primary_hover": COLORS["blue_50"],
    "primary_selected": COLORS["action_primary_selected"],
    "success": COLORS["state_success"],
    "success_bg": COLORS["state_success_bg"],
    "warning": COLORS["state_warning"],
    "warning_bg": COLORS["state_warning_bg"],
    "danger": COLORS["state_danger"],
    "danger_bg": COLORS["state_danger_bg"],
    "info": COLORS["state_info"],
    "info_bg": COLORS["state_info_bg"],
    "background": COLORS["surface_app"],
    "surface": COLORS["surface_card"],
    "border": COLORS["border_default"],
    "border_light": COLORS["border_subtle"],
    "muted": COLORS["text_disabled"],
    "muted_light": COLORS["gray_400"],
    "text_white": COLORS["text_inverse"],
})

# ---------------------------------------------------------------------------
# Typography
# ---------------------------------------------------------------------------
FONT_FAMILY = "Segoe UI, Roboto, Arial, sans-serif"
FONT_WEIGHTS = {
    "regular": 400,
    "medium": 600,
    "semibold": 600,
    "bold": 700,
}
TYPOGRAPHY = {
    "display": 32,
    "page_title": 24,
    "section_title": 18,
    "card_title": 16,
    "body_large": 15,
    "body": 14,
    "body_small": 13,
    "caption": 12,
    "badge": 12,
    "stat_value": 24,
    "stat_value_large": 32,
    "icon": 18,
    "icon_large": 40,
    "icon_small": 16,
}

# ---------------------------------------------------------------------------
# Spacing
# ---------------------------------------------------------------------------
SPACING = {
    "none": 0,
    "xs": 4,
    "sm": 8,
    "md": 12,
    "lg": 16,
    "xl": 24,
    "xxl": 32,
    "xxxl": 48,
}

# ---------------------------------------------------------------------------
# Radius
# ---------------------------------------------------------------------------
RADIUS = {
    "none": 0,
    "sm": 4,
    "md": 8,
    "lg": 10,
    "xl": 20,
    "pill": 999,
    "circle": 999,
}
BORDER_RADIUS = RADIUS

# ---------------------------------------------------------------------------
# Elevation
# ---------------------------------------------------------------------------
ELEVATION = {
    "none": {"blur_radius": 0, "x_offset": 0, "y_offset": 0, "alpha": 0},
    "sm": {"blur_radius": 8, "x_offset": 0, "y_offset": 1, "alpha": 20},
    "md": {"blur_radius": 16, "x_offset": 0, "y_offset": 3, "alpha": 28},
    "lg": {"blur_radius": 28, "x_offset": 0, "y_offset": 6, "alpha": 36},
}
SHADOWS = {
    "sm": "0 1px 3px rgba(0,0,0,0.08)",
    "md": "0 2px 8px rgba(0,0,0,0.10)",
    "lg": "0 4px 16px rgba(0,0,0,0.12)",
}

# ---------------------------------------------------------------------------
# Interaction / status state
# ---------------------------------------------------------------------------
STATES = {
    "default": {"background": COLORS["surface_card"], "foreground": COLORS["text_primary"], "border": COLORS["border_default"]},
    "hover": {"background": COLORS["surface_hover"], "foreground": COLORS["text_primary"], "border": COLORS["border_strong"]},
    "pressed": {"background": COLORS["surface_pressed"], "foreground": COLORS["text_primary"], "border": COLORS["border_strong"]},
    "selected": {"background": COLORS["action_primary_selected"], "foreground": COLORS["action_primary_hover"], "border": COLORS["action_primary"]},
    "disabled": {"background": COLORS["surface_disabled"], "foreground": COLORS["text_disabled"], "border": COLORS["border_default"]},
    "success": {"background": COLORS["state_success_bg"], "foreground": COLORS["state_success"], "border": COLORS["state_success"]},
    "warning": {"background": COLORS["state_warning_bg"], "foreground": COLORS["state_warning"], "border": COLORS["state_warning"]},
    "danger": {"background": COLORS["state_danger_bg"], "foreground": COLORS["state_danger"], "border": COLORS["state_danger"]},
    "info": {"background": COLORS["state_info_bg"], "foreground": COLORS["state_info"], "border": COLORS["state_info"]},
}

# ---------------------------------------------------------------------------
# Component scale
# ---------------------------------------------------------------------------
CONTROL_SIZES = {
    "sm": {"height": 32, "padding_x": SPACING["sm"], "font_size": TYPOGRAPHY["body_small"]},
    "md": {"height": 38, "padding_x": SPACING["md"], "font_size": TYPOGRAPHY["body"]},
    "lg": {"height": 44, "padding_x": SPACING["lg"], "font_size": TYPOGRAPHY["body_large"]},
}

COMPONENT_METRICS = {
    "border_width": 1,
    "badge_height": 22,
    "toolbar_height": 48,
    "tab_height": 38,
    "tab_min_width": 80,
    "tab_indicator_width": 2,
    "dialog_min_width": 480,
    "state_max_width": 520,
    "state_symbol_size": 40,
    "loading_width": 160,
    "loading_height": 8,
    "skeleton_row_height": 48,
    # The frame of the window
    "menu_width": 216,
    "menu_item_height": 40,
    "menu_page_height": 34,
    "menu_avatar_size": 32,
    "sign_out_height": 44,
    "edit_strip_height": 44,
    "page_header_height": 54,
    "page_margin": 24,
    # The sign-in page
    "sign_in_card_width": 400,
    "sign_in_card_height": 452,
    "sign_in_narrow_breakpoint": 900,
    # Data-heavy UX V2
    "data_table_header_height": 36,
    "data_table_row_height_compact": 34,
    "data_table_row_height_comfortable": 42,
    "data_table_footer_height": 42,
    "data_table_min_column_width": 88,
    "data_bulk_bar_height": 44,
    "data_filter_min_width": 116,
    "data_search_min_width": 240,
}

BADGE_COLORS = {
    "ACTIVE": {"bg": STATES["success"]["background"], "text": STATES["success"]["foreground"]},
    "INACTIVE": {"bg": STATES["danger"]["background"], "text": COLORS["red_800"]},
    "ARCHIVED": {"bg": COLORS["gray_100"], "text": COLORS["gray_700"]},
    "SCHEDULED": {"bg": COLORS["blue_50"], "text": COLORS["brand_blue_900"]},
    "COMPLETED": {"bg": STATES["success"]["background"], "text": STATES["success"]["foreground"]},
    "CANCELLED": {"bg": STATES["danger"]["background"], "text": COLORS["red_800"]},
    "POSTPONED": {"bg": STATES["warning"]["background"], "text": COLORS["brand_orange_700"]},
    "EXCELLENT": {"bg": STATES["success"]["background"], "text": STATES["success"]["foreground"]},
    "GOOD": {"bg": COLORS["blue_50"], "text": COLORS["brand_blue_900"]},
    "NORMAL": {"bg": STATES["warning"]["background"], "text": COLORS["brand_orange_700"]},
    "NEED_IMPROVEMENT": {"bg": STATES["danger"]["background"], "text": COLORS["red_800"]},
    "WARNING": {"bg": STATES["warning"]["background"], "text": COLORS["brand_orange_700"]},
}

__all__ = [
    "TOKEN_SCHEMA_VERSION",
    "COLORS",
    "FONT_FAMILY",
    "FONT_WEIGHTS",
    "TYPOGRAPHY",
    "SPACING",
    "RADIUS",
    "BORDER_RADIUS",
    "ELEVATION",
    "SHADOWS",
    "STATES",
    "CONTROL_SIZES",
    "COMPONENT_METRICS",
    "BADGE_COLORS",
]
