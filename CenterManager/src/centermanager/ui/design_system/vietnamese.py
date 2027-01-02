# -*- coding: utf-8 -*-
"""The words Qt itself puts on the screen: standard buttons and edit menus."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QTranslator
from PySide6.QtWidgets import QApplication

_WORDS = {
    "OK": "OK",
    "Save": "Lưu",
    "Save All": "Lưu tất cả",
    "Open": "Mở",
    "Yes": "Có",
    "Yes to All": "Có cho tất cả",
    "No": "Không",
    "No to All": "Không cho tất cả",
    "Abort": "Dừng",
    "Retry": "Thử lại",
    "Ignore": "Bỏ qua",
    "Close": "Đóng",
    "Cancel": "Hủy",
    "Discard": "Bỏ thay đổi",
    "Don't Save": "Không lưu",
    "Help": "Trợ giúp",
    "Apply": "Áp dụng",
    "Reset": "Đặt lại",
    "Restore Defaults": "Về mặc định",
    "Undo": "Hoàn tác",
    "Redo": "Làm lại",
    "Cut": "Cắt",
    "Copy": "Sao chép",
    "Copy Link Location": "Sao chép địa chỉ liên kết",
    "Paste": "Dán",
    "Delete": "Xóa",
    "Select All": "Chọn tất cả",
    "Step up": "Tăng",
    "Step down": "Giảm",
    "Show Details...": "Xem chi tiết…",
    "Hide Details...": "Ẩn chi tiết…",
}


class VietnameseWords(QTranslator):
    """Answers for the few words above; everything else stays as it is."""

    def isEmpty(self) -> bool:  # noqa: N802 - Qt name
        return False

    def translate(self, _context, source_text, _disambiguation=None, _n=-1) -> Optional[str]:
        # An "&" marks the shortcut of a button and would differ between languages.
        # None, not "": Qt takes an empty text for the translation and shows nothing. Its
        # picture readers then even mistake a photo with the wrong ending for another type.
        return _WORDS.get(source_text.replace("&", ""))


def speak_vietnamese(app: QApplication) -> None:
    app.installTranslator(VietnameseWords(app))


__all__ = ["VietnameseWords", "speak_vietnamese"]
