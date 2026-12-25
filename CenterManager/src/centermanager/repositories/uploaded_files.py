"""Lookups by stored path for rows that own one uploaded file each."""
from __future__ import annotations

from typing import Any, Optional

from centermanager.repositories.allocation_lock import AllocationLock, lock_text


class UploadedFileRows:
    """Mixin of a BaseRepository; ``_stored_path_column`` names the column."""

    _stored_path_column: str

    def lock_upload(self, upload_id: str) -> None:
        """Wait for another transaction that saves the same upload."""
        lock_text(
            self._session, AllocationLock.UPLOAD, f"{self._model_class.__tablename__}:{upload_id}"
        )

    def find_by_stored_path(self, beginning: str) -> Optional[Any]:
        """The row whose path starts like this, also one that is archived."""
        column = getattr(self._model_class, self._stored_path_column)
        return (
            self._session.query(self._model_class)
            .filter(column.startswith(beginning, autoescape=True))
            .first()
        )

    def stored_path_of(self, row: Any) -> str:
        return getattr(row, self._stored_path_column)
