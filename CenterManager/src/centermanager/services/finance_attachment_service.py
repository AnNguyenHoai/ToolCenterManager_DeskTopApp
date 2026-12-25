# -*- coding: utf-8 -*-
"""Accounting vouchers attached to Income/Expense (FEAT-003, PO decision D-009).

* Optional; PDF/PNG/JPG only; at most 5 MB per file and 5 files per record.
* Allowed in closed (settled) periods: a voucher never changes an amount.
* Files are immutable and content-addressed under the runtime attachment
  tree: ``Finance/<yyyy>/<mm>/<sha256>.<ext>``. SQLite stores metadata only.
* Kept forever: removing a voucher hides its metadata; the file stays.
"""
from __future__ import annotations

import hashlib
import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.core.clock import get_clock
from centermanager.core.current_user import get_current_user
from centermanager.core.stored_files import (
    FILE_TYPES,
    MAX_UPLOAD_BYTES,
    StoredFile,
    StoredFileNotFoundError,
    clean_file_name,
    discard_file,
    resolve_stored_path,
    store_file,
)
from centermanager.core.permission_guard import require_any_permission, require_permission
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.repositories.provider import RepositoryProvider, create_default_repository_provider
from centermanager.services.audit_service import AuditService

logger = logging.getLogger(__name__)


class FinanceAttachmentError(Exception):
    pass


class FinanceAttachmentValidationError(FinanceAttachmentError):
    pass


class FinanceAttachmentService:
    MAX_FILE_BYTES = MAX_UPLOAD_BYTES
    MAX_FILES_PER_RECORD = 5
    ALLOWED_TYPES = {
        suffix: FILE_TYPES[suffix] for suffix in (".pdf", ".png", ".jpg", ".jpeg")
    }
    _MUTATION_CAPABILITIES = {
        FinanceAttachment.ENTITY_INCOME: ["finance.income.create", "finance.income.update"],
        FinanceAttachment.ENTITY_EXPENSE: ["finance.expense.create", "finance.expense.update"],
    }

    def __init__(
        self,
        session_factory: Any,
        attachments_root: Path,
        repository_provider: Optional[RepositoryProvider] = None,
        audit_service: Optional[AuditService] = None,
        event_bus=None,
    ) -> None:
        self._session_factory = session_factory
        self._attachments_root = Path(attachments_root)
        self._repository_provider = repository_provider or create_default_repository_provider()
        self._audit_service = audit_service or AuditService(
            session_factory, repository_provider=self._repository_provider
        )
        self._event_bus = event_bus

    def set_event_bus(self, event_bus) -> None:
        self._event_bus = event_bus

    # ---- paths -------------------------------------------------------------

    @property
    def repository_root(self) -> Path:
        """Repository mirror of the runtime attachment tree (plural ``Attachments``)."""
        return self._attachments_root.parent / "repository" / "Attachments"

    def resolve_path(self, attachment: FinanceAttachment) -> Path:
        """Local file for viewing; falls back to the pulled repository copy."""
        try:
            runtime = resolve_stored_path(self._attachments_root, attachment.stored_path)
            if runtime.is_file():
                return runtime
            repository = resolve_stored_path(self.repository_root, attachment.stored_path)
        except ValueError as exc:
            raise FinanceAttachmentError("Invalid voucher path.") from exc
        if repository.is_file():
            return repository
        raise FinanceAttachmentError(
            "Không tìm thấy file chứng từ trên máy này. Hãy đồng bộ dữ liệu rồi thử lại."
        )

    # ---- validation --------------------------------------------------------

    @classmethod
    def _validate_entity_type(cls, entity_type: str) -> str:
        if entity_type not in cls._MUTATION_CAPABILITIES:
            raise FinanceAttachmentValidationError(f"Unsupported voucher target: {entity_type}")
        return entity_type

    def _require_mutation(self, entity_type: str) -> None:
        @require_any_permission(self._MUTATION_CAPABILITIES[entity_type])
        def _check(_self):
            return None
        _check(self)

    @classmethod
    def inspect_file(cls, source_path) -> Dict[str, Any]:
        """Validate a candidate file and return its type, size and SHA-256."""
        source = Path(source_path)
        if not source.is_file():
            raise FinanceAttachmentValidationError(f"Không tìm thấy file: {source}")
        suffix = source.suffix.lower()
        if suffix not in cls.ALLOWED_TYPES:
            raise FinanceAttachmentValidationError("Chỉ chấp nhận chứng từ PDF, PNG hoặc JPG.")
        kind = cls.ALLOWED_TYPES[suffix]
        size = source.stat().st_size
        if size <= 0:
            raise FinanceAttachmentValidationError("File chứng từ rỗng.")
        if size > cls.MAX_FILE_BYTES:
            raise FinanceAttachmentValidationError("Mỗi chứng từ tối đa 5 MB.")
        digest = hashlib.sha256()
        with source.open("rb") as stream:
            head = stream.read(16)
            digest.update(head)
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        if not any(head.startswith(signature) for signature in kind.signatures):
            raise FinanceAttachmentValidationError(
                "Nội dung file không khớp định dạng PDF/PNG/JPG."
            )
        return {
            "mime_type": kind.mime, "extension": kind.extension,
            "size_bytes": size, "sha256": digest.hexdigest(),
        }

    # ---- storage -----------------------------------------------------------

    @staticmethod
    def _path_for(sha256: str, extension: str) -> str:
        today = get_clock().today()
        return f"Finance/{today:%Y}/{today:%m}/{sha256}.{extension}"

    @contextmanager
    def _new_files(self) -> Iterator[List[str]]:
        """Collects the paths written in the block; an error deletes them again.

        A path that a voucher names stays: that of another record with the same
        content, or this one if its commit succeeded although the answer was lost.
        Enter it before the session, so that the session is closed when it ends.
        """
        written: List[str] = []
        try:
            yield written
        except Exception:
            for stored_path in written:
                self._discard_unless_used(stored_path)
            raise

    def _discard_unless_used(self, stored_path: str) -> None:
        try:
            with self._session_factory() as session:
                repo = self._repository_provider.finance_attachments(session)
                repo.lock_file(stored_path)
                if not repo.is_file_used(stored_path):
                    discard_file(self._attachments_root, stored_path)
        except Exception as exc:
            logger.warning("The file of a failed voucher was kept: %s", type(exc).__name__)

    def _entity_exists(self, session, entity_type: str, entity_id: int) -> bool:
        if entity_type == FinanceAttachment.ENTITY_INCOME:
            return self._repository_provider.incomes(session).get_by_id(entity_id) is not None
        return self._repository_provider.expenses(session).get_by_id(entity_id) is not None

    def _publish(self, action: str, attachment_id: int) -> None:
        if self._event_bus is None:
            return
        try:
            from centermanager.events.finance_events import FinanceDataChanged
            self._event_bus.publish(
                FinanceDataChanged(entity="finance_attachment", action=action, entity_id=attachment_id)
            )
        except Exception:
            logger.exception("Voucher %s committed but FinanceDataChanged publish failed", attachment_id)

    # ---- commands ----------------------------------------------------------

    def add_attachment(
        self,
        entity_type: str,
        entity_id: int,
        source_path,
        original_filename: Optional[str] = None,
    ) -> FinanceAttachment:
        entity_type = self._validate_entity_type(entity_type)
        self._require_mutation(entity_type)
        info = self.inspect_file(source_path)
        name = (original_filename or Path(source_path).name).strip()[:255] or f"voucher.{info['extension']}"
        with self._new_files() as new_files, self._session_factory() as session:
            if not self._entity_exists(session, entity_type, entity_id):
                raise FinanceAttachmentValidationError("Khoản thu/chi không tồn tại hoặc đã bị xóa.")
            repo = self._repository_provider.finance_attachments(session)
            # Before the reads below: two people may add to one record at once.
            repo.lock_record(entity_type, entity_id)
            # FIN-04: if the previous upload committed but UI lost its
            # acknowledgement, return the exact existing voucher instead of
            # creating duplicate metadata. Ensure runtime content is staged
            # for the next Git publication before claiming retry success.
            existing = repo.find_active_sha(entity_type, entity_id, info["sha256"])
            if existing is not None:
                # Do not silently recreate a missing Git artifact. Such a
                # repair needs its own authorized WRITE publication, otherwise
                # a DB-identical retry could be considered 'clean' and omit
                # the file from MAIN. Keep the voucher pending for explicit
                # recovery instead of returning false success.
                try:
                    self.resolve_path(existing)
                except FinanceAttachmentError as exc:
                    raise FinanceAttachmentValidationError(
                        "Previously attached voucher content is missing; "
                        "synchronize/recover the repository before retrying"
                    ) from exc
                return existing
            if repo.count_active(entity_type, entity_id) >= self.MAX_FILES_PER_RECORD:
                raise FinanceAttachmentValidationError("Mỗi khoản tối đa 5 chứng từ.")
            stored_path = self._path_for(info["sha256"], info["extension"])
            repo.lock_file(stored_path)
            target = resolve_stored_path(self._attachments_root, stored_path)
            if not target.exists():
                new_files.append(stored_path)
                store_file(Path(source_path), target)
            user = get_current_user()
            attachment = FinanceAttachment(
                entity_type=entity_type,
                entity_id=entity_id,
                original_filename=name,
                stored_path=stored_path,
                mime_type=info["mime_type"],
                size_bytes=info["size_bytes"],
                sha256=info["sha256"],
                uploaded_by=getattr(user, "username", None),
                uploaded_at=get_clock().now(),
            )
            repo.add(attachment)
            repo.flush()
            self._audit_service.record_in_session(
                session,
                action="ATTACH_VOUCHER",
                module="finance",
                target_type=entity_type.lower(),
                target_id=entity_id,
                target_name=name[:200],  # the length of the column
                details={"attachment_id": attachment.id, "sha256": info["sha256"],
                         "size_bytes": info["size_bytes"], "stored_path": stored_path},
                actor=user,
                entity_type="FinanceAttachment",
                entity_id=attachment.id,
                summary=f"ATTACH_VOUCHER: {entity_type}#{entity_id}",
            )
            record_for_active_write(
                session, module="attachment", action="ATTACH",
                entity_type="FinanceAttachment", entity_id=attachment.id,
                entity_object=attachment, summary_args={"attachment_id": attachment.id},
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(attachment)
        self._publish("created", attachment.id)
        return attachment

    def remove_attachment(self, attachment_id: int) -> None:
        """Hide a voucher (metadata soft delete). The file is kept forever."""
        with self._session_factory() as session:
            repo = self._repository_provider.finance_attachments(session)
            attachment = repo.get_by_id(attachment_id)
            if attachment is None:
                raise FinanceAttachmentValidationError("Chứng từ không tồn tại hoặc đã bị ẩn.")
            self._require_mutation(attachment.entity_type)
            repo.soft_delete(attachment, get_clock().now())
            self._audit_service.record_in_session(
                session,
                action="REMOVE_VOUCHER",
                module="finance",
                target_type=attachment.entity_type.lower(),
                target_id=attachment.entity_id,
                target_name=attachment.original_filename[:200],
                details={"attachment_id": attachment.id, "sha256": attachment.sha256},
                actor=get_current_user(),
                entity_type="FinanceAttachment",
                entity_id=attachment.id,
                summary=f"REMOVE_VOUCHER: {attachment.entity_type}#{attachment.entity_id}",
            )
            record_for_active_write(
                session, module="attachment", action="REMOVE",
                entity_type="FinanceAttachment", entity_id=attachment.id,
                entity_object=attachment, summary_args={"attachment_id": attachment.id},
            )
            session.commit()
            mirror_after_successful_commit(session)
        self._publish("deleted", attachment_id)

    # ---- queries -----------------------------------------------------------

    @require_permission("finance.view")
    def open_attachment(self, entity_type: str, attachment_id: int) -> StoredFile:
        entity_type = self._validate_entity_type(entity_type)
        with self._session_factory() as session:
            attachment = self._repository_provider.finance_attachments(session).get_by_id(attachment_id)
            if attachment is None or attachment.entity_type != entity_type:
                raise StoredFileNotFoundError()
            try:
                path = self.resolve_path(attachment)
            except FinanceAttachmentError as exc:
                raise StoredFileNotFoundError(str(exc)) from exc
            return StoredFile(path, clean_file_name(attachment.original_filename) or path.name)

    @require_permission("finance.view")
    def list_attachments(self, entity_type: str, entity_id: int) -> List[FinanceAttachment]:
        entity_type = self._validate_entity_type(entity_type)
        with self._session_factory() as session:
            return self._repository_provider.finance_attachments(session).list_active(entity_type, entity_id)

    @require_permission("finance.view")
    def count_for(self, entity_type: str, entity_ids: Iterable[int]) -> Dict[int, int]:
        entity_type = self._validate_entity_type(entity_type)
        with self._session_factory() as session:
            return self._repository_provider.finance_attachments(session).count_active_for(entity_type, entity_ids)
