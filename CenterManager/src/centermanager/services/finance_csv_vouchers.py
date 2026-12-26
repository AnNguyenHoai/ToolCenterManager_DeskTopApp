"""Read-only finance voucher export, with verified portable ZIP packaging.

CSV contains voucher metadata. ZIP includes the CSV and exact PDF/image bytes.
No local absolute paths, database schema changes or WRITE authority.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import tempfile
from typing import BinaryIO, Optional
import zipfile

from centermanager.core.clock import get_clock
from centermanager.core.paths import get_paths
from centermanager.core.spreadsheet_text import text_cell
from centermanager.core.stored_files import StoredFileError, resolve_stored_path
from centermanager.models.finance_attachment import FinanceAttachment

_BLOCK = 1024 * 1024
_RECORD_NAMES = {
    FinanceAttachment.ENTITY_INCOME: "khoản thu",
    FinanceAttachment.ENTITY_EXPENSE: "khoản chi",
}


class VoucherExportError(StoredFileError):
    """There is no complete ZIP, for example because a voucher is not what was saved."""


class VoucherMissingError(VoucherExportError, FileNotFoundError):
    pass


class VoucherChangedError(VoucherExportError, ValueError):
    pass


@dataclass(frozen=True)
class VoucherExport:
    """The rows of one export as CSV, and the vouchers that the same rows have."""

    entity_type: str
    csv_text: str
    count: int
    vouchers: Mapping[int, Sequence[FinanceAttachment]]

    def size(self) -> int:
        """About how many bytes the ZIP takes; photos and PDFs do not get smaller."""
        return len(self.csv_text) + sum(
            item.size_bytes or 0 for items in self.vouchers.values() for item in items
        )


def _safe_cell(value: str) -> str:
    return text_cell(" ".join(str(value or "").splitlines()).strip())


def voucher_csv_fields(attachments) -> tuple[int, str, str]:
    rows = list(attachments)
    return (
        len(rows),
        " | ".join(_safe_cell(a.original_filename) for a in rows),
        " | ".join(str(a.sha256 or "") for a in rows),
    )


def _voucher_path(item, root: Path) -> Optional[Path]:
    for parent in (root, root.parent / "repository" / "Attachments"):
        try:
            candidate = resolve_stored_path(parent, item.stored_path or "")
        except ValueError:
            return None
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return None


def write_vouchers(
    stream: BinaryIO, export: VoucherExport, root: Path,
    *, before_each: Callable[[], None] = lambda: None,
) -> None:
    """Write the ZIP to an open file; a missing or changed voucher aborts it.

    The vouchers are not compressed: they are photos and PDFs, which stay as large.
    """
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("transactions.csv", "\ufeff" + export.csv_text)
        for entity_id, attachments in sorted(export.vouchers.items()):
            for item in attachments:
                before_each()
                _add_voucher(archive, export.entity_type, entity_id, item, root)


def _add_voucher(
    archive: zipfile.ZipFile, entity_type: str, entity_id: int, item, root: Path
) -> None:
    which = f"“{item.original_filename}” của {_RECORD_NAMES[entity_type]} số {entity_id}"
    filename = Path(str(item.original_filename).replace("\\", "/")).name
    filename = "".join(c if c.isalnum() or c in ".-_" else "_" for c in filename)
    if filename in ("", ".", ".."):
        filename = "voucher"
    digest = hashlib.sha256()
    path = _voucher_path(item, root)
    try:
        if path is None:
            raise FileNotFoundError
        source = path.open("rb")
    except FileNotFoundError:
        raise VoucherMissingError(
            f"Chưa tạo file ZIP: không tìm thấy file chứng từ {which}."
        ) from None
    entry = zipfile.ZipInfo(
        f"vouchers/{entity_type}_{entity_id}/{item.id}_{filename}", get_clock().now().timetuple()[:6]
    )
    entry.external_attr = 0o600 << 16
    with source, archive.open(entry, "w") as target:
        while block := source.read(_BLOCK):
            digest.update(block)
            target.write(block)
    if digest.hexdigest().lower() != str(item.sha256).lower():
        raise VoucherChangedError(
            f"Chưa tạo file ZIP: file chứng từ {which} không còn đúng như khi lưu "
            "(sai checksum SHA-256)."
        )


def write_voucher_zip(destination, csv_text, entity_type, rows_by_id) -> None:
    """Write a complete ZIP atomically; missing/tampered voucher aborts export."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    export = VoucherExport(entity_type, csv_text, len(rows_by_id), rows_by_id)
    fd, temporary = tempfile.mkstemp(prefix=".voucher_export_", suffix=".zip",
                                     dir=str(destination.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            write_vouchers(stream, export, get_paths().attachment_dir)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


__all__ = [
    "VoucherChangedError", "VoucherExport", "VoucherExportError", "VoucherMissingError",
    "voucher_csv_fields", "write_voucher_zip", "write_vouchers",
]
