# -*- coding: utf-8 -*-
"""
StudentDocumentService - business logic for Document entity.
"""
import shutil
from pathlib import Path
from typing import List, Optional

from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import get_clock
from centermanager.core.stored_files import (
    StoredFile,
    StoredFileNotFoundError,
    Upload,
    open_stored_file,
    resolve_stored_path,
    undo_upload_on_error,
)
from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.models.document import Document
from centermanager.models.timeline_event import TimelineEventType
from centermanager.repositories.provider import RepositoryProvider, create_default_repository_provider
from centermanager.services.timeline_service import TimelineService


class StudentDocumentService:
    """Application service for student document lifecycle and file handling."""

    def __init__(
        self,
        session_factory: sessionmaker,
        timeline_service: Optional[TimelineService] = None,
        repository_provider: Optional[RepositoryProvider] = None,
        *,
        attachments_root: Path,
    ):
        self._session_factory = session_factory
        self._attachments_root = Path(attachments_root)
        self._timeline_service = timeline_service
        self._repository_provider = repository_provider or create_default_repository_provider()

    def _normalize_text(self, text: Optional[str]) -> Optional[str]:
        if text is None:
            return None
        stripped = text.strip()
        return stripped if stripped else None

    def upload_document(
        self,
        student_id: int,
        student_code: str,
        source_path: Path,
        file_name: str,
        document_type: Optional[str] = None,
        description: Optional[str] = None,
        upload_id: Optional[str] = None,
    ) -> Document:
        """Store a file and its record.

        The server passes ``upload_id``: it names the file on the disk, and a
        repetition returns the record of the first try.
        """
        upload = None
        if upload_id is not None:
            upload = Upload("Students", upload_id, Path(source_path), file_name)
            relative_path = upload.stored_path
        else:
            student_folder = self._attachments_root / student_code
            student_folder.mkdir(parents=True, exist_ok=True)

            timestamp = get_clock().now().strftime("%Y%m%d_%H%M%S")
            safe_name = f"{timestamp}_{file_name}"
            dest_path = student_folder / safe_name

            shutil.copy2(source_path, dest_path)
            relative_path = f"{student_code}/{safe_name}"

        with undo_upload_on_error(
            upload, self._session_factory, self._repository_provider.documents, self._attachments_root
        ), self._session_factory() as session:
            repo = self._repository_provider.documents(session)
            if upload is not None:
                earlier = upload.earlier_row(
                    repo, self._attachments_root,
                    same_owner=lambda row: row.student_id == student_id,
                )
                if earlier is not None:
                    return earlier
                upload.store(self._attachments_root)
            doc = Document(
                student_id=student_id,
                file_name=file_name,
                file_path=relative_path,
                document_type=self._normalize_text(document_type),
                description=self._normalize_text(description),
            )
            repo.add(doc)
            record_for_active_write(
                session, module="attachment", action="UPLOAD",
                entity_type="StudentDocument", entity_id=doc.id,
                entity_object=doc, summary_args={"student_id": doc.student_id},
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(doc)

            if self._timeline_service:
                self._timeline_service.log_event(
                    student_id=student_id,
                    event_type=TimelineEventType.DOCUMENT_UPLOADED,
                    title="Document Uploaded",
                    description=f"Uploaded {file_name}",
                    metadata={"document_id": doc.id, "document_type": document_type},
                )
            return doc

    def open_document(self, document_id: int) -> StoredFile:
        with self._session_factory() as session:
            doc = self._repository_provider.documents(session).get_by_id(document_id)
            if doc is None:
                raise StoredFileNotFoundError()
            return open_stored_file(self._attachments_root, doc.file_path, doc.file_name)

    def get_documents_for_student(self, student_id: int) -> List[Document]:
        with self._session_factory() as session:
            repo = self._repository_provider.documents(session)
            return repo.get_by_student(student_id)

    def delete_document(self, document_id: int) -> None:
        with self._session_factory() as session:
            repo = self._repository_provider.documents(session)
            doc = repo.get_by_id(document_id)
            if doc is None:
                raise StoredFileNotFoundError(f"Document with id {document_id} not found.")
            try:
                file_path = resolve_stored_path(self._attachments_root, doc.file_path)
            except ValueError:
                file_path = None  # outside the folder: not ours to delete
            # DB commit first: a failed commit must not leave a document row
            # pointing to a prematurely deleted physical attachment.
            repo.delete(doc)
            record_for_active_write(
                session, module="attachment", action="DELETE",
                entity_type="StudentDocument", entity_id=doc.id,
                entity_object=doc, summary_args={"student_id": doc.student_id},
            )
            session.commit()
            mirror_after_successful_commit(session)

        # Filesystem cleanup is best effort after the SQLCipher transaction.
        # Retained orphan bytes are safer than a committed reference to a
        # missing attachment; Recovery provenance can reconcile orphans.
        try:
            if file_path is not None and file_path.exists():
                file_path.unlink()
        except OSError as exc:
            import logging
            # Without the text of the error, which quotes the file name.
            logging.getLogger(__name__).error(
                "Student document metadata deleted but file cleanup failed "
                "(document_id=%s, %s)", document_id, type(exc).__name__
            )
