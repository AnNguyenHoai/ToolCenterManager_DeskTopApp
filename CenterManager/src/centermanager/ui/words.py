# -*- coding: utf-8 -*-
"""Vietnamese words for values the database keeps in English (docs/design/ui-2027).

Only for the screen: the stored values, and the columns of CSV and Excel files, stay.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Optional, Union

from centermanager.ui.design_system.foundation import BadgeTone

_STATES = {
    "ACTIVE": ("Đang học", BadgeTone.SUCCESS),
    "COMPLETED": ("Đã hoàn thành", BadgeTone.SUCCESS),
    "WITHDRAWN": ("Đã nghỉ", BadgeTone.NEUTRAL),
    "ARCHIVED": ("Đã lưu trữ", BadgeTone.NEUTRAL),
    "INACTIVE": ("Tạm ngưng", BadgeTone.NEUTRAL),
    "SCHEDULED": ("Đã lên lịch", BadgeTone.NEUTRAL),
    "CANCELLED": ("Đã hủy", BadgeTone.DANGER),
    "POSTPONED": ("Đã hoãn", BadgeTone.WARNING),
}

_TITLES = {
    "Assessment Created": "Thêm đánh giá",
    "Assessment Deleted": "Xóa đánh giá",
    "Assessment Updated": "Sửa đánh giá",
    "Class Archived": "Lưu trữ lớp",
    "Class Created": "Tạo lớp",
    "Class Restored": "Khôi phục lớp",
    "Class Updated": "Sửa lớp",
    "Document Deleted": "Xóa tài liệu",
    "Document Uploaded": "Thêm tài liệu",
    "Enrollment Restored": "Khôi phục ghi danh",
    "Income Recorded": "Ghi thu",
    "Parent Added": "Thêm phụ huynh",
    "Parent Deleted": "Xóa phụ huynh",
    "Parent Updated": "Sửa phụ huynh",
    "Student Activated": "Cho học lại",
    "Student Archived": "Lưu trữ học sinh",
    "Student Created": "Thêm học sinh",
    "Student Deleted": "Xóa học sinh",
    "Student Enrolled": "Ghi danh",
    "Student Restored": "Khôi phục học sinh",
    "Student Updated": "Sửa học sinh",
    "Student Withdrawn": "Cho nghỉ",
    "Teacher Archived": "Lưu trữ giáo viên",
    "Teacher Assigned": "Phân công giáo viên",
    "Teacher Assigned to Class": "Phân công vào lớp",
    "Teacher Created": "Thêm giáo viên",
    "Teacher Removed": "Gỡ giáo viên",
    "Teacher Restored": "Khôi phục giáo viên",
    "Teacher Unassigned from Class": "Gỡ khỏi lớp",
    "Teacher Updated": "Sửa giáo viên",
}

# What the services write below a title. A sentence that is not here is shown as it is.
_SENTENCES = [
    (re.compile(pattern, re.DOTALL), text) for pattern, text in (
        (r"(.+) assigned to class\.", r"Phân công \1."),
        (r"(.+) removed from class\.", r"Gỡ \1."),
        (r"(.+) enrolled in class\.", r"\1 vào lớp."),
        (r"(.+) restored to class\.", r"\1 học lại."),
        (r"Missing parent information", r"Chưa có phụ huynh"),
        (r"No assessment recorded", r"Chưa có đánh giá"),
        (r"Birthday in 0 days", r"Sinh nhật hôm nay"),
        (r"Birthday in (\d+) days", r"Sinh nhật sau \1 ngày"),
        (r"Session: (.+) \((.+)\)", r"Buổi học “\1”, lớp \2"),
        (r"Student withdrawn from class\.", r"Học sinh nghỉ lớp."),
        (r"Assigned to (.+)", r"Dạy lớp \1"),
        (r"Unassigned from (.+)", r"Thôi dạy lớp \1"),
        (r"(.+) was (?:created|added)\.", r"Đã thêm \1."),
        (r"(.+) was restored\.", r"Đã khôi phục \1."),
        (r"(.+) was activated\.", r"\1 học lại."),
        (r"(.+) was soft-deleted\.", r"Đã xóa \1."),
        (r"Session '(.*)' was cancelled\.", r"Đã hủy buổi “\1”."),
        (r"Title: (.*), Date: (\S+)", r"Buổi “\1”, ngày \2"),
        (r"Uploaded (.+)", r"Đã thêm \1"),
        (r"Deleted guardian", r"Đã xóa phụ huynh"),
        (r"Deleted (.+)", r"Đã xóa \1"),
        (r"(.+) was archived\. Ended enrollments: (.+)", r"Đã lưu trữ \1. Kết thúc ghi danh: \2"),
        (r"(\S.*) was archived\. Historical teacher assignments.*",
         r"Đã lưu trữ \1. Phân công, buổi học và điểm danh cũ được giữ; "
         r"học sinh đang học được cho nghỉ, học phí còn nợ vẫn phải thu."),
        (r"(.+) was archived\.", r"Đã lưu trữ \1."),
    )
]


def state_text(state: Optional[str]) -> str:
    """The word for the status of a student, class, enrollment or session."""
    known = _STATES.get((state or "").upper())
    return known[0] if known else (state or "")


def state_tone(state: Optional[str]) -> BadgeTone:
    known = _STATES.get((state or "").upper())
    return known[1] if known else BadgeTone.NEUTRAL


def dates_text(start: Optional[date], end: Optional[date]) -> str:
    if start and end:
        return f"{start:%d/%m/%Y} – {end:%d/%m/%Y}"
    return f"Từ {start:%d/%m/%Y}" if start else f"Đến {end:%d/%m/%Y}" if end else "—"


def event_title(title: Optional[str]) -> str:
    return _TITLES.get(title or "", title or "")


def event_sentence(text: Optional[str]) -> str:
    for pattern, translated in _SENTENCES:
        found = pattern.fullmatch(text or "")
        if found:
            return found.expand(translated)
    return text or ""


# The word on the screen and the value in the database, for select boxes.
INCOME_TYPES = (
    ("Học phí", "Tuition"), ("Sách", "Book"), ("Bộ robot", "Robot Kit"),
    ("Dụng cụ học tập", "Material"), ("Khác", "Other"),
)
EXPENSE_CATEGORIES = (
    ("Lương giáo viên", "Teacher Salary"), ("Thuê mặt bằng", "Office Rent"),
    ("Tiền điện", "Electricity"), ("Tiền nước", "Water"), ("Internet", "Internet"),
    ("Thiết bị", "Equipment"), ("Quảng cáo", "Marketing"), ("Văn phòng phẩm", "Office Supply"),
    ("Bảo trì", "Maintenance"), ("Đi lại", "Transportation"), ("Khác", "Other"),
)
WALLETS = (("Tiền mặt", "CASH"), ("Ngân hàng", "BANK"))
NOTE_TYPES = (
    ("Chung", "General"), ("Hành vi", "Behavior"), ("Sức khỏe", "Medical"), ("Học tập", "Learning"),
)
RELATIONS = (
    ("", ""), ("Bố", "Father"), ("Mẹ", "Mother"), ("Người giám hộ", "Guardian"),
    ("Ông bà", "Grandparent"), ("Liên hệ khẩn cấp", "Emergency Contact"), ("Khác", "Other"),
)
ASSESSMENT_TYPES = (
    ("Hàng tháng", "Monthly"), ("Hàng quý", "Quarterly"), ("Cuối khóa", "Final"),
    ("Khác", "Custom"),
)
GENDERS = (("", ""), ("Nam", "Male"), ("Nữ", "Female"), ("Khác", "Other"))


def choice_text(choices: tuple, value: Optional[str]) -> str:
    """The word for a stored value; an old value that is no choice any more stays."""
    return next((text for text, known in choices if known == value), value or "")


WEEKDAYS = ("Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "Chủ nhật")
SHORT_WEEKDAYS = ("T2", "T3", "T4", "T5", "T6", "T7", "CN")

def money_text(value: Union[Decimal, int, None], exact: bool = False) -> str:
    """``1.200.000 đ``; a dash for an amount that the server withheld.

    ``exact`` also shows the part below one đồng, if there is any.
    """
    if value is None:
        return "—"
    amount = Decimal(value)
    decimals = 2 if exact and amount != amount.to_integral_value() else 0
    text = f"{amount:,.{decimals}f}"
    if not text.strip("-0.,"):
        text = text.lstrip("-")
    return text.translate(str.maketrans(",.", ".,")) + " đ"


def amount_text(value: Union[Decimal, int, None], exact: bool = False) -> str:
    """Like ``money_text``, for a column whose every cell is an amount."""
    return money_text(value, exact).removesuffix(" đ")


_AMOUNT = re.compile(r"(-?)([1-9]\d{0,2}(?:[.,]\d{3})+|\d+)(?:[.,](\d{1,2}))?")


def parse_money(text: str) -> Optional[Decimal]:
    """What the user typed, ``1.200.000``, ``1,200,000`` or ``1200000,5``; None if nothing.

    Three digits after a separator are thousands, one or two at the end are a fraction.
    """
    bare = re.sub(r"đ|₫|VND|\s", "", text or "")
    if not bare:
        return None
    found = _AMOUNT.fullmatch(bare)
    if not found:
        raise ValueError("Số tiền chưa đúng. Ví dụ: 1.200.000")
    sign, whole, fraction = found.groups()
    return Decimal(f"{sign}{re.sub('[.,]', '', whole)}.{fraction or 0}").normalize() + 0


def wallet_text(method: Optional[str]) -> str:
    """“Tiền mặt” or “Ngân hàng”; an old way of paying stays as it was written."""
    known = choice_text(WALLETS, (method or "").upper())
    return known if known != (method or "").upper() else (method or "")


__all__ = [
    "ASSESSMENT_TYPES",
    "EXPENSE_CATEGORIES",
    "GENDERS",
    "INCOME_TYPES",
    "NOTE_TYPES",
    "RELATIONS",
    "SHORT_WEEKDAYS",
    "WALLETS",
    "WEEKDAYS",
    "amount_text",
    "choice_text",
    "dates_text",
    "event_sentence",
    "event_title",
    "money_text",
    "parse_money",
    "state_text",
    "state_tone",
    "wallet_text",
]
