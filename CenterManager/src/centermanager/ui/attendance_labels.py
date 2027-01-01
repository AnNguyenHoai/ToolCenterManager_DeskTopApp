# -*- coding: utf-8 -*-
"""The words for an attendance status; the same in every table."""
from __future__ import annotations

from centermanager.models.attendance import AttendanceStatus

ATTENDANCE_LABELS = {
    AttendanceStatus.PRESENT.value: "Có mặt",
    AttendanceStatus.LATE.value: "Đi muộn",
    AttendanceStatus.ABSENT.value: "Vắng",
    AttendanceStatus.EXCUSED.value: "Vắng có phép",
    None: "Chưa nhập",
}

__all__ = ["ATTENDANCE_LABELS"]
