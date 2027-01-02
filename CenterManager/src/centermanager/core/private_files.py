# -*- coding: utf-8 -*-
"""Files that this process shows to its user and that must not stay on the disk.

What is opened from the server is personal data, so it lies in one temporary folder
that is deleted when the app exits. A process that was killed, or a program that still
had a file open, leaves something behind; the next start deletes that.
"""
from __future__ import annotations

import atexit
import logging
import os
import shutil
import stat
import tempfile
import threading
import uuid
from pathlib import Path
from typing import BinaryIO, Optional

from centermanager.core.stored_files import windows_file_name

logger = logging.getLogger(__name__)

_ROOT = "CenterManager-files"
_LOCK_SUFFIX = ".lock"


class PrivateFiles:
    """The temporary folder of one process.

    Beside the folder lies a file that the process keeps locked. The operating system
    releases the lock however the process ends, so a folder whose lock is free belongs
    to nobody, and two windows on one computer leave each other's files alone.
    """

    def __init__(self, root: Optional[Path] = None) -> None:
        self._root = Path(root or Path(tempfile.gettempdir()) / _ROOT)
        self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._delete_leftovers()
        self._guard = threading.Lock()
        self._closed = False
        self._lock_path, self._lock = self._take_new_lock()
        self._folder = self._lock_path.with_suffix("")
        self._folder.mkdir(mode=0o700)

    def new_path(self, name: str) -> Path:
        """Where a file of this name can be written, away from all others."""
        with self._guard:
            return self._new_path(name)

    def save(self, name: str, content: bytes) -> Path:
        """Keep a file from the server until the app exits.

        It is read-only: what the user changes in it would be lost.
        """
        with self._guard:
            path = self._new_path(name)
            path.write_bytes(content)
            path.chmod(stat.S_IREAD)
            return path

    def keep(self, name: str, draft: Path) -> Path:
        """Like ``save``, for content that was written to a ``new_path`` while it came."""
        with self._guard:
            path = draft.replace(draft.with_name(windows_file_name(name)))
            path.chmod(stat.S_IREAD)
            return path

    def drop(self, draft: Path) -> None:
        """Delete what came of a file that did not arrive."""
        with self._guard:
            _delete_folder(draft.parent)

    def _new_path(self, name: str) -> Path:
        if self._closed:
            # A download can end after the app has cleaned up.
            raise RuntimeError("The temporary folder is closed.")
        return Path(tempfile.mkdtemp(dir=self._folder)) / windows_file_name(name)

    def close(self) -> None:
        """Delete all files; what is still open in another program stays for the next start."""
        with self._guard:
            if self._closed:
                return
            self._closed = True
            if _delete_folder(self._folder):
                _release(self._lock_path, self._lock)
            else:
                self._lock.close()

    def _take_new_lock(self) -> tuple[Path, BinaryIO]:
        while True:
            path = self._root / f"{uuid.uuid4().hex}{_LOCK_SUFFIX}"
            lock = path.open("wb")
            # Another process that is starting may take the file for a leftover.
            if _try_lock(lock) and path.exists():
                return path, lock
            lock.close()

    def _delete_leftovers(self) -> None:
        for path in self._root.glob(f"*{_LOCK_SUFFIX}"):
            try:
                lock = path.open("r+b")
            except OSError:
                continue
            if _try_lock(lock) and _delete_folder(path.with_suffix("")):
                _release(path, lock)
            else:
                lock.close()


def _delete_folder(folder: Path) -> bool:
    if folder.exists():
        for path in folder.rglob("*"):
            try:
                path.chmod(stat.S_IRWXU)  # Windows does not delete a read-only file
            except OSError:
                pass
        shutil.rmtree(folder, ignore_errors=True)
    if folder.exists():
        logger.warning("Some temporary files are still in use; the next start deletes them")
        return False
    return True


def _release(path: Path, lock: BinaryIO) -> None:
    if os.name != "nt":
        path.unlink(missing_ok=True)
        lock.close()
        return
    # Windows does not delete a file that is open.
    lock.close()
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass  # another process has just opened it to clean up


if os.name == "nt":
    import msvcrt

    def _try_lock(file: BinaryIO) -> bool:
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
else:
    import fcntl

    def _try_lock(file: BinaryIO) -> bool:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True


_files: Optional[PrivateFiles] = None


def private_files() -> PrivateFiles:
    """The folder of this process, made at the first call."""
    global _files
    if _files is None:
        _files = PrivateFiles()
        atexit.register(close_private_files)
    return _files


def close_private_files() -> None:
    global _files
    if _files is not None:
        _files.close()
        _files = None


__all__ = ["PrivateFiles", "close_private_files", "private_files"]
