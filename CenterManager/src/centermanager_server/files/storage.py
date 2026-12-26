"""The volume of attached files (``CM_SERVER_FILES_DIR``)."""

from __future__ import annotations

import errno
import shutil
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from centermanager.core.stored_files import (
    MAX_UPLOAD_BYTES,
    MIN_FREE_BYTES,
    FileTooLargeError,
    StorageFullError,
    file_type_of,
)
from centermanager.services.finance_csv_vouchers import (
    VoucherExport,
    VoucherExportError,
    write_vouchers,
)

_BLOCK = 256 * 1024
_NO_SPACE_FOR_ZIP = (
    "Máy chủ không đủ dung lượng trống để tạo file ZIP này. Hãy lọc ít giao dịch hơn, "
    "hoặc báo quản trị viên."
)
_TOO_MANY_FOR_ZIP = (
    "Chưa tạo file ZIP: có quá nhiều chứng từ nên máy chủ không gom kịp. "
    "Hãy lọc khoảng thời gian ngắn hơn và xuất thành nhiều lần."
)
# No upload takes this long, so what is older was left by a server that was killed.
_ABANDONED_SECONDS = 24 * 3600


class FileStorage:
    """Two folders on one volume: the files of the records, and arriving ones.

    The first has the name it has in the local app, so its files can be copied over
    as they are, and what a service looks for beside it stays inside the volume.
    """

    def __init__(self, files_dir: Path) -> None:
        if not files_dir.is_dir():
            raise RuntimeError(f"CM_SERVER_FILES_DIR is not a folder: {files_dir}")
        self._files_dir = files_dir
        self.attachments_root = files_dir / "Attachment"
        self._arriving = files_dir / "arriving"
        # Fails at the start, not at the first upload, if the volume is read-only.
        for folder in (self.attachments_root, self._arriving):
            folder.mkdir(exist_ok=True)
        with tempfile.TemporaryFile(dir=self._arriving):
            pass
        self._delete_abandoned()

    def _delete_abandoned(self) -> None:
        for path in self._arriving.iterdir():
            if path.stat().st_mtime < time.time() - _ABANDONED_SECONDS:
                path.unlink(missing_ok=True)

    def require_space(self) -> None:
        if not self._has_space():
            raise StorageFullError()

    def _has_space(self, size: int = 0) -> bool:
        return shutil.disk_usage(self._files_dir).free >= MIN_FREE_BYTES + size

    def build_vouchers(self, export: VoucherExport, deadline: float) -> BinaryIO:
        """The ZIP of an export, as an open file that is gone once it is closed.

        It is given up when ``time.monotonic()`` has passed ``deadline``.

        It has no name, so nothing is left of it even if the server is killed.
        """
        def require_space(size: int = 0) -> None:
            if not self._has_space(size):
                raise StorageFullError(_NO_SPACE_FOR_ZIP)

        def before_each() -> None:
            if time.monotonic() > deadline:
                raise VoucherExportError(_TOO_MANY_FOR_ZIP)
            # Asked again each time, because uploads and other exports go on.
            require_space()

        require_space(export.size())
        file = tempfile.TemporaryFile(dir=self._arriving)
        try:
            with full_disk_is_reported(_NO_SPACE_FOR_ZIP):
                write_vouchers(file, export, self.attachments_root, before_each=before_each)
                file.seek(0)
            return file
        except BaseException:
            file.close()
            raise

    @contextmanager
    def received(self, content: BinaryIO, name: str) -> Iterator[Path]:
        """The content as a file on the volume, gone when the block ends.

        Of the client's name only a suffix we know is used: the voucher service
        reads the type from it.
        """
        kind = file_type_of(name)
        suffix = "" if kind is None else f".{kind.extension}"
        with full_disk_is_reported(), tempfile.NamedTemporaryFile(
            dir=self._arriving, suffix=suffix
        ) as file:
            size = 0
            while block := content.read(_BLOCK):
                size += len(block)
                if size > MAX_UPLOAD_BYTES:
                    raise FileTooLargeError()
                file.write(block)
            file.flush()
            yield Path(file.name)


@contextmanager
def full_disk_is_reported(message: str | None = None) -> Iterator[None]:
    """Turn a write that found no space into the error for the user."""
    try:
        yield
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            raise (StorageFullError(message) if message else StorageFullError()) from exc
        raise


__all__ = ["FileStorage", "MIN_FREE_BYTES", "full_disk_is_reported"]
