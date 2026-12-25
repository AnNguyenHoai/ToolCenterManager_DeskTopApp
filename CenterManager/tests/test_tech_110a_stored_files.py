"""TECH-110a (D-019): stored paths and file writes shared by the local app and the server."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import centermanager.models  # noqa: F401
from centermanager.core import stored_files
from centermanager.core.stored_files import (
    StoredFileNotFoundError,
    clean_file_name,
    open_stored_file,
    resolve_stored_path,
    store_file,
)
from centermanager.database.base import Base
from centermanager.models.student import Student
from centermanager.services.student_document_service import StudentDocumentService
from centermanager.services.student_service import StudentService
from centermanager.services.teacher_document_service import TeacherDocumentService


@pytest.fixture
def factory():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine).begin() as session:
        session.add(Student(student_code="HS001", full_name="Student Test", status="ACTIVE"))
    yield sessionmaker(bind=engine)
    engine.dispose()


@pytest.mark.parametrize("stored", [
    "HS001/form.pdf", r"HS001\form.pdf", "Attachment/HS001/form.pdf",
    r"Attachments\HS001\form.pdf", r"ATTACHMENT\HS001/form.pdf", "HS001/../HS001/form.pdf",
])
def test_every_way_an_old_version_wrote_a_path_leads_to_the_file(tmp_path, stored) -> None:
    (tmp_path / "HS001").mkdir()
    (tmp_path / "HS001" / "form.pdf").write_bytes(b"%PDF-")
    assert resolve_stored_path(tmp_path, stored).read_bytes() == b"%PDF-"
    assert open_stored_file(tmp_path, stored, "Đơn.pdf").name == "Đơn.pdf"


@pytest.mark.parametrize("stored", [
    "../x.pdf", r"..\x.pdf", r"HS001\..\..\x.pdf", "Attachment/../../x.pdf", "/etc/passwd",
    "Attachments/..", "", ".", "Attachment",
])
def test_no_path_leads_out_of_the_folder(tmp_path, stored) -> None:
    root = tmp_path / "Attachment"
    root.mkdir()
    (tmp_path / "x.pdf").write_bytes(b"%PDF-")
    with pytest.raises(ValueError):
        resolve_stored_path(root, stored)
    with pytest.raises(StoredFileNotFoundError):
        open_stored_file(root, stored, "x.pdf")


@pytest.mark.parametrize(("sent", "kept"), [
    ("../../Hồ sơ.pdf", "Hồ sơ.pdf"), (r"C:\Users\x\a.pdf", "a.pdf"),
    ("a\r\nb\0.pdf", "ab.pdf"), ("a" * 300 + ".docx", "a" * 250 + ".docx"),
    ("a." + "b" * 300, "." + "b" * 254), ("..", ".."), ("folder/", ""),
])
def test_a_file_name_is_only_a_name(sent, kept) -> None:
    assert clean_file_name(sent) == kept


def test_a_file_is_complete_or_not_there(tmp_path, monkeypatch) -> None:
    source, target = tmp_path / "source", tmp_path / "folder" / "target"
    source.write_bytes(b"new")

    def broken(*_args) -> None:
        raise OSError("broken")

    with monkeypatch.context() as patch:
        patch.setattr(stored_files.os, "fsync", broken)
        with pytest.raises(OSError):
            store_file(source, target)
    assert list(target.parent.iterdir()) == []
    store_file(source, target)
    assert target.read_bytes() == b"new"
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize(
    "service", [StudentService, StudentDocumentService, TeacherDocumentService]
)
def test_the_folder_is_always_given_to_the_service(service) -> None:
    parameter = inspect.signature(service).parameters["attachments_root"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is inspect.Parameter.empty


def test_the_local_app_stores_and_deletes_a_document_as_before(factory, tmp_path) -> None:
    service = StudentDocumentService(factory, attachments_root=tmp_path)
    source = tmp_path / "source.txt"
    # The limits of D-019 are for uploads to the server; the local app has none.
    source.write_bytes(b"any type")
    document = service.upload_document(1, "HS001", str(source), "Ghi chú.txt")
    folder, name = document.file_path.split("/")
    assert folder == "HS001" and name.endswith("_Ghi chú.txt")
    assert (tmp_path / document.file_path).read_bytes() == b"any type"
    service.delete_document(document.id)
    assert not (tmp_path / document.file_path).exists()
    assert service.get_documents_for_student(1) == []


def test_the_local_app_keeps_the_photo_until_its_removal_is_saved(
    factory, tmp_path, monkeypatch
) -> None:
    service = StudentService(factory, attachments_root=tmp_path)
    source = tmp_path / "me.png"
    source.write_bytes(b"photo")
    assert service.set_profile_image(1, source).profile_image_path == "HS001/profile.png"
    photo = tmp_path / "HS001" / "profile.png"

    def fail(*_args, **_kwargs) -> None:
        raise RuntimeError("not saved")

    with monkeypatch.context() as patch:
        patch.setattr(StudentService, "_record_recovery_change", fail)
        with pytest.raises(RuntimeError):
            service.set_profile_image(1, None)
    assert photo.exists()
    service.set_profile_image(1, None)
    assert not photo.exists()
    assert service.get_student(1).profile_image_path is None


def test_the_app_gives_the_services_the_folder_it_always_used() -> None:
    source = (Path(__file__).parents[1] / "src/centermanager/app.py").read_text(encoding="utf-8")
    assert "attachments_root=" in source
    assert "paths.attachment_dir" in source
