from __future__ import annotations
from pathlib import Path
import shutil, uuid
import os
import hashlib
import logging
from sqlalchemy.orm import sessionmaker
from centermanager.core.stored_files import (
    StoredFile,
    StoredFileNotFoundError,
    Upload,
    open_stored_file,
    path_below_folder,
    resolve_stored_path,
    undo_upload_on_error,
)
from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.models.employee_document import EmployeeDocument
from centermanager.repositories.provider import RepositoryProvider, SqlAlchemyRepositoryProvider

logger = logging.getLogger(__name__)


class EmployeeDocumentService:
    def __init__(self, session_factory: sessionmaker, attachments_root: Path, repository_provider: RepositoryProvider | None = None):
        self._sf = session_factory

        # Runtime contract A2/A4.6 uses singular ``Attachment``. Older call
        # sites and persisted document metadata used ``Attachments``. Normalize
        # the runtime root here so old binaries/configuration cannot recreate a
        # second plural runtime tree.
        requested_root = Path(attachments_root)
        if requested_root.name.lower() == "attachments":
            requested_root = requested_root.with_name("Attachment")
        self._attachments_root = requested_root

        self._root = self._attachments_root / "Employees"
        self._runtime_root = self._attachments_root.parent
        self._repository_provider = repository_provider or SqlAlchemyRepositoryProvider()

    def resolve_document_path(self, document: EmployeeDocument) -> Path:
        """Resolve stored metadata into the canonical runtime Attachment tree.

        Both historical ``Attachments/...`` metadata and canonical
        ``Attachment/...`` metadata are accepted. The returned path always
        remains below the singular runtime ``Attachment`` directory.
        """
        try:
            return resolve_stored_path(self._attachments_root, document.relative_path).resolve()
        except ValueError as exc:
            raise ValueError("Employee document path is outside the managed attachments directory.") from exc

    def openable_path(self, document_id: int) -> Path:
        with self._sf() as s:
            repo = self._repository_provider.employee_documents(s)
            document = repo.get_by_id(document_id)
            if document is None:
                raise FileNotFoundError(f"Employee document {document_id} not found.")
            path = self.resolve_document_path(document)
        if not path.is_file():
            raise FileNotFoundError(f"Employee document file not found: {path}")
        return path

    def open_document(self, employee_id: int, document_id: int) -> StoredFile:
        """A document of this employee, for the caller who has checked the profile."""
        with self._sf() as s:
            document = self._repository_provider.employee_documents(s).get_by_id(document_id)
            if document is None or document.employee_id != employee_id:
                raise StoredFileNotFoundError()
            return open_stored_file(
                self._attachments_root, document.relative_path, document.original_filename
            )

    def list_documents(self, employee_id):
        with self._sf() as s:
            return self._repository_provider.employee_documents(s).list_for_employee(employee_id)

    def get_runtime_employee_root(self, employee_code: str) -> Path:
        """Return the canonical local storage root for an employee's documents."""
        return self._root / employee_code

    def get_repository_employee_root(self, employee_code: str) -> Path:
        """Return the canonical repository mirror root for an employee's documents."""
        return self._runtime_root / "repository" / "Attachments" / "Employees" / employee_code

    def get_repository_relative_path(self, document: EmployeeDocument) -> Path:
        """Map runtime document metadata to the repository Attachments tree.

        Runtime naming is singular (``Attachment``), while the repository data
        contract intentionally remains plural (``Attachments``). Historical
        plural metadata is therefore normalized to the same repository path.
        """
        relative = path_below_folder(document.relative_path)
        if relative.is_absolute():
            raise ValueError("Employee document paths must be relative.")

        return Path("Attachments") / relative

    def document_sync_locations(self, document: EmployeeDocument) -> dict:
        """Describe local and repository locations for diagnostics/UI."""
        runtime_path = self.resolve_document_path(document)
        repo_path = (self._runtime_root / "repository" / self.get_repository_relative_path(document)).resolve()
        repo_root = (self._runtime_root / "repository").resolve()
        try:
            repo_path.relative_to(repo_root)
        except ValueError as exc:
            raise ValueError("Employee document repository path escapes the repository root.") from exc
        runtime_exists = runtime_path.is_file()
        repository_exists = repo_path.is_file()
        checksum_match = False
        if runtime_exists and repository_exists:
            try:
                checksum_match = self.file_sha256(runtime_path) == self.file_sha256(repo_path)
            except OSError:
                checksum_match = False

        return {
            "runtime_path": runtime_path,
            "repository_path": repo_path,
            "runtime_exists": runtime_exists,
            "repository_exists": repository_exists,
            "checksum_match": checksum_match,
            "synced": runtime_exists and repository_exists and checksum_match,
        }

    def file_sha256(self, path: Path) -> str:
        """Return a deterministic checksum for document sync diagnostics."""
        digest = hashlib.sha256()
        with Path(path).open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def verify_repository_sync(self, document: EmployeeDocument) -> dict:
        """Return a deterministic sync diagnostic for a document.

        A document is considered synchronized only when both the local runtime
        materialization and the repository copy exist and have identical SHA-256
        content. This makes cross-machine verification explicit.
        """
        result = self.document_sync_locations(document)
        logger.info(
            "Employee document sync check: document_id=%s runtime=%s repository=%s "
            "runtime_exists=%s repository_exists=%s checksum_match=%s synced=%s",
            getattr(document, "id", None),
            result["runtime_path"],
            result["repository_path"],
            result["runtime_exists"],
            result["repository_exists"],
            result["checksum_match"],
            result["synced"],
        )
        return result

    def upload(
        self, employee, source_path, document_type="CV", notes=None,
        *, file_name: str | None = None, upload_id: str | None = None,
    ):
        """Store a file and its record.

        The server passes ``upload_id``: it names the file on the disk, and a
        repetition returns the record of the first try. ``file_name`` is then the
        name the user knows, because the source is a temporary file.
        """
        src = Path(source_path).resolve()
        if not src.is_file():
            raise FileNotFoundError(src)
        original_name = file_name or src.name

        upload = None
        if upload_id is not None:
            upload = Upload("Employees", upload_id, src, original_name)
            rel = upload.stored_path
        else:
            folder = self.get_runtime_employee_root(employee.employee_code) / document_type
            folder.mkdir(parents=True, exist_ok=True)

            name = f"{uuid.uuid4().hex}_{src.name}"
            dst = (folder / name).resolve()

            allowed = self._attachments_root.resolve()
            try:
                dst.relative_to(allowed)
            except ValueError as exc:
                raise ValueError("Employee document destination is outside managed attachments.") from exc

            shutil.copy2(src, dst)

            rel = str(dst.relative_to(self._runtime_root.resolve()))
        with undo_upload_on_error(
            upload, self._sf, self._repository_provider.employee_documents, self._attachments_root
        ), self._sf() as s:
            repo = self._repository_provider.employee_documents(s)
            if upload is not None:
                earlier = upload.earlier_row(
                    repo, self._attachments_root,
                    same_owner=lambda row: row.employee_id == employee.id,
                )
                if earlier is not None:
                    return earlier
                upload.store(self._attachments_root)
            d = EmployeeDocument(
                employee_id=employee.id,
                document_type=document_type,
                original_filename=original_name,
                relative_path=rel,
                notes=notes,
            )
            repo.add(d)
            record_for_active_write(
                s, module="attachment", action="UPLOAD",
                entity_type="EmployeeDocument", entity_id=d.id,
                entity_object=d, summary_args={"employee_id": d.employee_id},
            )
            s.commit()
            mirror_after_successful_commit(s)
            repo.refresh(d)

        # No file name or path: they can name a person or an illness.
        logger.info("Employee document uploaded: employee_id=%s document_id=%s", employee.id, d.id)
        return d
