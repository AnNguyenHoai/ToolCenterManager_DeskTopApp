"""When the data was last copied to a place outside the server's computer.

``deploy/cm.sh`` makes the backups and notes them in one small file, the only thing of
them that the server can reach: neither the store nor its key is in its container.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

OVERDUE_AFTER = timedelta(hours=24)
_FILE = "status"
_MOST_BYTES = 4096
# What backup.sh writes as RESULT; any other word gets the general text.
_PROBLEMS = {
    "NO_STORE": "không thấy kho sao lưu (ổ rời chưa cắm, hoặc thư mục trên Google Drive đã bị xóa)",
    "WRONG_KEY": "khóa trên máy chủ không mở được kho sao lưu",
    "NO_ACCESS": "Google không còn cho phép ghi vào Drive",
    "NO_NETWORK": "máy chủ không kết nối được tới nơi lưu bản sao",
    "STORE_FULL": "nơi lưu bản sao đã đầy",
    "LOCAL_FULL": "ổ đĩa của máy chủ sắp đầy",
    "UNFINISHED": "lần nâng cấp, khôi phục hoặc nhập dữ liệu trên máy chủ chưa xong",
    "INTERRUPTED": "lần sao lưu bị ngắt giữa chừng",
}
_OTHER_PROBLEM = "có lỗi trên máy chủ"


class BackupStatusService:
    """Reads the note of the last backups; it cannot start or change one."""

    def __init__(self, folder: Path | None) -> None:
        self._folder = folder

    def get_status(self) -> dict[str, object]:
        """``monitored`` is False where no installation makes backups, as in a trial."""
        if self._folder is None:
            return {
                "monitored": False, "last_success": None, "overdue": False,
                "problem": None, "damaged": False,
            }
        noted = self._read()
        last_success = _time(noted.get("SUCCESS"))
        result = noted.get("RESULT") or "ok"
        return {
            "monitored": True,
            "last_success": last_success,
            "overdue": (
                last_success is None or datetime.now(timezone.utc) - last_success > OVERDUE_AFTER
            ),
            "problem": None if result == "ok" else _PROBLEMS.get(result, _OTHER_PROBLEM),
            "damaged": noted.get("CHECK") == "damaged",
        }

    def _read(self) -> dict[str, str]:
        """An unreadable note counts as no backup, so that somebody looks after it."""
        try:
            with (self._folder / _FILE).open(encoding="ascii") as file:
                lines = file.read(_MOST_BYTES).splitlines()
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("The backup status could not be read: %s", type(exc).__name__)
            return {}
        return {name: value for name, _, value in (line.partition("=") for line in lines)}


def _time(seconds: str | None) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(seconds or ""), timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


__all__ = ["OVERDUE_AFTER", "BackupStatusService"]
