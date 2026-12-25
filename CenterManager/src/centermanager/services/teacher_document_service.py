# -*- coding: utf-8 -*-
"""
TeacherDocumentService - manage teacher documents.
"""
import shutil
import uuid
from pathlib import Path
from typing import Optional, List

from sqlalchemy.orm import sessionmaker

from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.models.teacher_document import TeacherDocument
from centermanager.models.teacher_timeline_event import TeacherTimelineEventType
from centermanager.repositories.provider import RepositoryProvider
from centermanager.services.teacher_timeline_service import TeacherTimelineService
from centermanager.core.stored_files import (
    StoredFile,
    StoredFileNotFoundError,
    Upload,
    is_upload_path,
    open_stored_file,
    resolve_stored_path,
    undo_upload_on_error,
)
from centermanager.events.dispatcher import EventDispatcherProtocol
from centermanager.events.teacher_events import TeacherDocumentChanged


class TeacherDocumentService:
    def __init__(
        self,
        session_factory: sessionmaker,
        timeline_service: TeacherTimelineService,
        event_bus: EventDispatcherProtocol | None = None,
        repository_provider: Optional[RepositoryProvider] = None,
        *,
        attachments_root: Path,
    ) -> None:
        self._session_factory = session_factory
        self._attachments_root = Path(attachments_root)
        self._timeline_service = timeline_service
        self._event_bus = event_bus
        if repository_provider is None:
            # The application composition root historically constructs the
            # timeline service before this service. Reuse its already-injected
            # repository provider rather than constructing infrastructure here.
            repository_provider = getattr(timeline_service, "_repository_provider", None)
        if repository_provider is None:
            raise ValueError("repository_provider is required")
        self._repository_provider = repository_provider

    def _normalize_text(self, text: Optional[str]) -> Optional[str]:
        if text is None:
            return None
        stripped = text.strip()
        return stripped if stripped else None

    def get_teacher_code(self, teacher_id: int) -> str:
        with self._session_factory() as session:
            teacher = self._repository_provider.teachers(session).get_by_id(teacher_id)
            if teacher is None or teacher.deleted_at is not None:
                raise ValueError(f"Teacher {teacher_id} not found.")
            return teacher.teacher_code

    def upload_document(
        self,
        teacher_id: int,
        teacher_code: str,
        source_path: Path,
        file_name: str,
        document_type: Optional[str] = None,
        description: Optional[str] = None,
        upload_id: Optional[str] = None,
    ) -> TeacherDocument:
        """Store a file and its record.

        The server passes ``upload_id``: it names the file on the disk, and a
        repetition returns the record of the first try.
        """
        source_path = Path(source_path)
        if not source_path.is_file():
            raise ValueError(f"Document source does not exist: {source_path}")

        upload = None
        if upload_id is not None:
            upload = Upload("Teachers", upload_id, source_path, file_name)
            relative_path = upload.stored_path
        else:
            teacher_folder = self._attachments_root / "teachers" / teacher_code
            teacher_folder.mkdir(parents=True, exist_ok=True)

            # A UUID avoids same-second collisions while preserving the original name in DB.
            safe_name = f"{uuid.uuid4().hex}_{source_path.name}"
            dest_path = teacher_folder / safe_name
            relative_path = f"teachers/{teacher_code}/{safe_name}"

            shutil.copy2(source_path, dest_path)

        try:
            with undo_upload_on_error(
                upload, self._session_factory, self._repository_provider.teacher_documents,
                self._attachments_root,
            ), self._session_factory() as session:
                repo = self._repository_provider.teacher_documents(session)
                if upload is not None:
                    earlier = upload.earlier_row(
                        repo, self._attachments_root,
                        same_owner=lambda row: row.teacher_id == teacher_id,
                    )
                    if earlier is not None:
                        return earlier
                    upload.store(self._attachments_root)
                doc = TeacherDocument(
                    teacher_id=teacher_id,
                    file_name=file_name,
                    file_path=relative_path,
                    document_type=self._normalize_text(document_type),
                    description=self._normalize_text(description),
                )
                repo.add(doc)
                record_for_active_write(
                    session, module="attachment", action="UPLOAD",
                    entity_type="TeacherDocument", entity_id=doc.id,
                    entity_object=doc, summary_args={"teacher_id": doc.teacher_id},
                )
                session.commit()
                mirror_after_successful_commit(session)
                repo.refresh(doc)
        except Exception:
            if upload is not None:
                raise
            # Compensate the physical side effect when DB persistence fails.
            try:
                if dest_path.exists():
                    dest_path.unlink()
                if teacher_folder.exists() and not any(teacher_folder.iterdir()):
                    teacher_folder.rmdir()
            except OSError:
                pass
            raise

        self._timeline_service.log_event(
            teacher_id=teacher_id,
            event_type=TeacherTimelineEventType.DOCUMENT_UPLOADED,
            title="Document Uploaded",
            description=f"Uploaded {file_name}",
            metadata={"document_id": doc.id, "document_type": document_type}
        )
        if self._event_bus:
            self._event_bus.publish(TeacherDocumentChanged(
                teacher_id=teacher_id,
                document_id=doc.id,
                action="uploaded",
            ))
        return doc

    def open_document(self, document_id: int) -> StoredFile:
        with self._session_factory() as session:
            doc = self._repository_provider.teacher_documents(session).get_by_id(document_id)
            if doc is None:
                raise StoredFileNotFoundError()
            return open_stored_file(self._attachments_root, doc.file_path, doc.file_name)

    def get_documents_for_teacher(self, teacher_id: int) -> List[TeacherDocument]:
        with self._session_factory() as session:
            repo = self._repository_provider.teacher_documents(session)
            return repo.get_by_teacher(teacher_id)

    def delete_document(self, document_id: int) -> None:
        # Keep the physical file until the DB delete has committed. If the DB
        # transaction fails, the DB record still points to a valid file.
        with self._session_factory() as session:
            repo = self._repository_provider.teacher_documents(session)
            doc = repo.get_by_id(document_id)
            if doc is None:
                raise StoredFileNotFoundError(f"Document {document_id} not found.")

            teacher_id = doc.teacher_id
            file_name = doc.file_name
            is_upload = is_upload_path(doc.file_path)
            try:
                file_path = resolve_stored_path(self._attachments_root, doc.file_path)
            except ValueError:
                file_path = None  # outside the folder: not ours to delete

            repo.delete(doc)
            record_for_active_write(
                session, module="attachment", action="DELETE",
                entity_type="TeacherDocument", entity_id=doc.id,
                entity_object=doc, summary_args={"teacher_id": doc.teacher_id},
            )
            session.commit()
            mirror_after_successful_commit(session)

        # Post-commit cleanup is intentionally best-effort. A failed physical
        # delete cannot corrupt DB consistency; the file becomes an orphan that
        # can be handled by runtime cleanup.
        try:
            if file_path is not None:
                if file_path.exists():
                    file_path.unlink()
                    parent = file_path.parent
                    # The folder of uploads is shared: another one may be writing to it.
                    if not is_upload and parent.exists() and not any(parent.iterdir()):
                        parent.rmdir()
        except OSError:
            pass

        if self._event_bus:
            self._event_bus.publish(TeacherDocumentChanged(
                teacher_id=teacher_id,
                document_id=document_id,
                action="deleted",
            ))

        self._timeline_service.log_event(
            teacher_id=teacher_id,
            event_type=TeacherTimelineEventType.DOCUMENT_DELETED,
            title="Document Deleted",
            description=f"Deleted {file_name}",
        )
