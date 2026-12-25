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
    FileTooLargeError,
    StorageFullError,
    file_type_of,
)

# The database, the logs and the backups may share the disk.
MIN_FREE_BYTES = 1024**3
_BLOCK = 256 * 1024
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
        if shutil.disk_usage(self._files_dir).free < MIN_FREE_BYTES:
            raise StorageFullError()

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
def full_disk_is_reported() -> Iterator[None]:
    """Turn a write that found no space into the error for the user."""
    try:
        yield
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            raise StorageFullError() from exc
        raise


__all__ = ["FileStorage", "MIN_FREE_BYTES", "full_disk_is_reported"]
