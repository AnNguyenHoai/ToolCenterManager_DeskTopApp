# -*- coding: utf-8 -*-
"""What the services say about a refused sign-in or password, in the words of the app."""
from __future__ import annotations

import re

_WORDS = {
    "Invalid username or password.": "Sai tên đăng nhập hoặc mật khẩu.",
    "Account is deactivated.": "Tài khoản đã ngừng hoạt động. Hãy báo quản trị viên.",
    "Account is locked. Please try again later.": "Tài khoản đang bị khóa. Hãy thử lại sau.",
    "Account locked due to too many failed attempts.":
        "Tài khoản đã bị khóa vì nhập sai quá nhiều lần. Hãy thử lại sau.",
    "Current password is incorrect.": "Mật khẩu hiện tại không đúng.",
    "New password must be at least 6 characters.": "Mật khẩu mới phải có ít nhất 6 ký tự.",
    "New password must be different from current password.":
        "Mật khẩu mới phải khác mật khẩu hiện tại.",
    "You can only change your own password.": "Bạn chỉ đổi được mật khẩu của chính mình.",
    "Current or new password is missing or too long.":
        "Mật khẩu hiện tại hoặc mật khẩu mới còn trống hoặc quá dài.",
}
_REMAINING = re.compile(r"Invalid username or password\. (\d+) attempts? remaining")


def sign_in_words(error: Exception) -> str:
    """Unknown texts stay as they are, so that no reason gets lost."""
    text = str(error)
    remaining = _REMAINING.match(text)
    if remaining:
        return f"Sai tên đăng nhập hoặc mật khẩu. Còn {remaining[1]} lần thử."
    return _WORDS.get(text, text)


__all__ = ["sign_in_words"]
