"""TECH-110b: temporary files, names for Windows, and files in the local app."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QDesktopServices, QImage, QMouseEvent
from PySide6.QtWidgets import QFileDialog, QMessageBox
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import centermanager.models  # noqa: F401
from centermanager.core.private_files import (
    PrivateFiles,
    close_private_files,
    private_files,
)
from centermanager.core.stored_files import StoredFileNotFoundError, windows_file_name
from centermanager.database.base import Base
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.models.student import Student
from centermanager.services.finance_attachment_service import FinanceAttachmentService
from centermanager.services.student_document_service import StudentDocumentService
from centermanager.services.student_service import StudentService
from centermanager.ui.finance_workspace.voucher_attachment_widget import VoucherAttachmentWidget
from centermanager.ui.photo_files import MAX_IMAGE_EDGE, shrink_large_photo
from centermanager.ui.student_workspace.documents_widget import DocumentCard, DocumentsWidget
from centermanager.ui.student_workspace.profile_image_dialog import ProfileImageDialog
from centermanager.ui.student_workspace.profile_widget import ProfileWidget

SRC = Path(__file__).resolve().parents[1] / "src"


# --- Names ------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "accepted"), [
    ("Đơn xin học.pdf", "Đơn xin học.pdf"),
    ("CON", "_CON"), ("con.pdf", "_con.pdf"), ("Aux.tar.gz", "_Aux.tar.gz"),
    ("COM1.docx", "_COM1.docx"), ("lpt9", "_lpt9"), ("COM10.pdf", "COM10.pdf"),
    ("CON .pdf", "_CON .pdf"), ("CONOUT$.txt", "_CONOUT$.txt"), ("Console.pdf", "Console.pdf"),
    ("report.pdf. . ", "report.pdf"), ("...", "file"), ("", "file"),
    ('a<b>:"c|d?*.pdf', "a_b___c_d__.pdf"), ("../../etc/x.pdf", "x.pdf"), (r"C:\x\y.pdf", "y.pdf"),
    ("line\nbreak\0.pdf", "linebreak.pdf"),
])
def test_every_stored_name_becomes_one_that_windows_accepts(tmp_path, name, accepted) -> None:
    assert windows_file_name(name) == accepted
    (tmp_path / accepted).write_bytes(b"x")
    assert [path.name for path in tmp_path.iterdir()] == [accepted]


def test_a_long_name_keeps_its_extension() -> None:
    name = windows_file_name("Hồ sơ " * 40 + ".docx")
    assert len(name) == 120 and name.endswith(".docx")
    assert len(windows_file_name("a." + "b" * 240)) <= 120


# --- The temporary folder -----------------------------------------------------------


def _all_files(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.rglob("*") if path.is_file())


def test_files_are_kept_apart_read_only_and_deleted_at_the_end(tmp_path) -> None:
    files = PrivateFiles(tmp_path)
    one, two = files.save("CV.pdf", b"1"), files.save("CV.pdf", b"2")
    assert (one.name, two.name) == ("CV.pdf", "CV.pdf") and one != two
    assert (one.read_bytes(), two.read_bytes()) == (b"1", b"2")
    assert not one.stat().st_mode & 0o222
    files.new_path("photo.jpg").write_bytes(b"3")
    files.close()
    files.close()
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(RuntimeError):  # a download that ends too late
        files.save("late.pdf", b"4")
    assert list(tmp_path.iterdir()) == []


_OTHER_PROCESS = """
import sys
from datetime import datetime
from pathlib import Path
from centermanager.core.private_files import PrivateFiles
files = PrivateFiles(Path(sys.argv[1]))
files.save("other.pdf", b"other")
print("READY", flush=True)
sys.stdin.readline()
files.close()
"""


@pytest.mark.parametrize("killed", [False, True])
def test_a_start_cleans_up_after_a_killed_process_only(tmp_path, killed) -> None:
    other = subprocess.Popen(
        [sys.executable, "-c", _OTHER_PROCESS, str(tmp_path)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        env={**os.environ, "PYTHONPATH": str(SRC)},
    )
    try:
        assert other.stdout.readline().strip() == "READY"
        first = PrivateFiles(tmp_path)
        assert _all_files(tmp_path).count("other.pdf") == 1, "its owner still runs"
        if killed:
            other.kill()
            other.wait(30)
            second = PrivateFiles(tmp_path)
            assert "other.pdf" not in _all_files(tmp_path)
            second.close()
        else:
            other.communicate("close\n", timeout=30)
        first.close()
    finally:
        if other.poll() is None:
            other.kill()
        other.communicate()
    assert list(tmp_path.iterdir()) == []


def test_the_folder_of_the_process_is_made_again_after_it_was_closed() -> None:
    close_private_files()
    first = private_files()
    path = first.save("a.pdf", b"a")
    assert private_files() is first
    close_private_files()
    assert not path.exists()
    assert private_files() is not first
    close_private_files()


# --- The local app --------------------------------------------------------------------


@pytest.fixture
def local(tmp_path, monkeypatch, qtbot):
    """Services on a database of this test, and what the screens open and say."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory.begin() as session:
        session.add(Student(student_code="HS001", full_name="Student Test", status="ACTIVE"))
    root = tmp_path / "Attachment"
    root.mkdir()
    opened, boxes = [], []
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(
        lambda url: opened.append(Path(url.toLocalFile())) or True))
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(
            lambda _parent, title, text, *_args: boxes.append((title, text))))
    yield SimpleNamespace(
        factory=factory, root=root, opened=opened, boxes=boxes, qtbot=qtbot,
        students=StudentService(factory, attachments_root=root),
        documents=StudentDocumentService(factory, attachments_root=root),
    )
    engine.dispose()


def test_a_document_is_opened_where_it_is(local, tmp_path) -> None:
    source = tmp_path / "Ghi chú.txt"
    source.write_text("any type")
    widget = DocumentsWidget(local.documents)
    local.qtbot.addWidget(widget)
    document = local.documents.upload_document(1, "HS001", source, source.name)
    widget.set_student(1, "HS001")
    card = widget.findChild(DocumentCard)
    assert card.save_as_btn.isHidden()
    card.mouseDoubleClickEvent(QMouseEvent(
        QEvent.Type.MouseButtonDblClick, QPointF(1, 1), QPointF(1, 1),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    assert local.opened == [local.root / document.file_path] and local.boxes == []
    assert widget.transfer.isHidden()

    (local.root / document.file_path).unlink()
    widget._open_document(document)
    assert len(local.boxes) == 1 and "Không tìm thấy" in local.boxes[0][1]


def test_an_upload_that_fails_says_so_in_a_box(local, tmp_path) -> None:
    widget = DocumentsWidget(local.documents)
    local.qtbot.addWidget(widget)
    widget.set_student(1, "HS001")
    widget.transfer.upload("x", lambda: (_ for _ in ()).throw(OSError("disk")), lambda _row: None)
    assert local.boxes == [("Documents", "disk")] and widget.transfer.isHidden()


def _photo(path: Path, color: str, size: int = 200) -> Path:
    image = QImage(size, size, QImage.Format.Format_RGB32)
    image.fill(color)
    assert image.save(str(path))
    return path


def test_a_new_photo_under_the_old_name_is_shown(local, tmp_path) -> None:
    """The local app stores every photo of a student as profile.png."""
    widget = ProfileWidget(local.students)
    local.qtbot.addWidget(widget)
    seen = []
    for color in ("red", "blue"):
        local.students.set_profile_image(1, _photo(tmp_path / f"{color}.png", color))
        widget.set_student(local.students.get_student(1))
        seen.append(widget.image_label.pixmap().toImage().pixelColor(5, 5).name())
    assert seen == ["#ff0000", "#0000ff"]
    (local.root / "HS001" / "profile.png").unlink()
    widget.set_student(local.students.get_student(1))
    assert widget.image_label.text() == "ST"


def test_the_photo_dialog_stores_the_chosen_file_itself(local, tmp_path, monkeypatch) -> None:
    chosen = _photo(tmp_path / "large.png", "red", MAX_IMAGE_EDGE + 10)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(
        lambda *_args: (str(chosen), "")))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(
        lambda *_args: QMessageBox.StandardButton.Yes))
    dialog = ProfileImageDialog(local.students, local.students.get_student(1))
    local.qtbot.addWidget(dialog)
    changes = []
    dialog.photo_changed.connect(lambda: changes.append(1))
    dialog.upload_btn.click()
    assert (local.root / "HS001" / "profile.png").read_bytes() == chosen.read_bytes()
    assert local.boxes == [("Success", "Profile image updated.")] and changes == [1]
    dialog.remove_btn.click()
    assert local.students.get_student(1).profile_image_path is None and changes == [1, 1]


def test_a_voucher_of_another_computer_is_opened_from_the_repository_copy(local) -> None:
    service = FinanceAttachmentService(local.factory, local.root)
    with local.factory.begin() as session:
        for number, name in enumerate(("here.pdf", "gone.pdf"), start=1):
            session.add(FinanceAttachment(
                id=number, entity_type="INCOME", entity_id=1, original_filename=name,
                stored_path=f"Finance/2026/12/{number}.pdf", mime_type="application/pdf",
                size_bytes=1, sha256=str(number) * 64, uploaded_at=datetime(2026, 12, 1),
            ))
    copy = service.repository_root / "Finance/2026/12/1.pdf"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(b"%PDF-")
    opening = service.open_attachment.__wrapped__  # the permission has tests of its own
    file = opening(service, "INCOME", 1)
    assert (file.path, file.name) == (copy, "here.pdf")
    with pytest.raises(StoredFileNotFoundError, match="đồng bộ"):
        opening(service, "INCOME", 2)

    service.list_attachments = lambda *_args: []
    widget = VoucherAttachmentWidget(service, "INCOME", 1)
    local.qtbot.addWidget(widget)
    assert widget.save_as_btn.isHidden()


def test_large_photos_are_made_smaller_in_the_temporary_folder(tmp_path, qtbot) -> None:
    source = _photo(tmp_path / "phone.png", "red", MAX_IMAGE_EDGE + 400)
    # Noise, because a plain picture is smaller as a PNG.
    image = QImage(os.urandom(2000 * 2000 * 3), 2000, 2000, 6000, QImage.Format.Format_RGB888)
    assert image.save(str(source))
    smaller = Path(shrink_large_photo(str(source)))
    assert smaller.name == "phone.jpg" and smaller.stat().st_size < source.stat().st_size
    assert QImage(str(smaller)).width() == MAX_IMAGE_EDGE
    close_private_files()
    assert not smaller.exists() and source.exists()
