"""TECH-114 (a): the window that takes the data out of the old app."""
from __future__ import annotations

import base64
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).resolve().parents[1])]
import export_old_data
import old_app

from centermanager_migrate import export, old_installation, transfer_file
from centermanager_migrate.old_installation import SyncState


@pytest.fixture
def app(tmp_path):
    return old_app.make(tmp_path / "Trung tâm cũ")


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "centermanager.database.encryption.unprotect_secret",
        lambda bundle: base64.b64encode(old_app.KEY).decode(),
    )
    window = export_old_data.ExportWindow()
    window.sync = SyncState(True, None)
    monkeypatch.setattr(export_old_data, "prepare_export", lambda folder: export.prepare_export(
        folder, work_root=tmp_path / "work", sync_state=lambda *_args, **_kwargs: window.sync
    ))
    # qtbot closes the window and nobody would answer its question.
    qtbot.addWidget(
        window, before_close_func=lambda window: setattr(window, "_password_is_shown", False)
    )
    window.show()
    return window


def read(window, qtbot, app) -> None:
    window.source_edit.setText(str(app))
    window.check_button.click()
    qtbot.waitUntil(lambda: not window._busy, timeout=30000)


def test_from_the_folder_to_the_password(window, qtbot, app, tmp_path):
    before = old_app.snapshot(app)
    read(window, qtbot, app)
    assert window.pages.currentWidget() is window.confirm_page
    assert window.summary_label.text() == (
        "Học sinh: 1 (và 1 đã lưu trữ)\nLớp: 1\nKhoản thu: 2 (và 1 đã hủy)\nKhoản chi: 1\n"
        "Lần nhập hoặc sửa gần nhất: 10:15 ngày 20/12/2026"
    )
    assert window.unsynced_label.text().startswith("CẢNH BÁO")
    assert window.behind_label.text().startswith("Không kiểm được")
    assert list(tmp_path.glob("*.cmdata")) == []

    window.target_edit.setText(str(tmp_path / "missing"))
    window.create_button.click()
    qtbot.waitUntil(lambda: not window._busy, timeout=30000)
    assert "Không có thư mục này" in window.error_label.text()

    window.target_edit.setText(str(tmp_path))
    window.create_button.click()
    # Closed in the middle of the work, it would leave a file that nobody can open.
    assert window.close() is False
    qtbot.waitUntil(lambda: not window._busy, timeout=30000)
    assert window.pages.currentWidget() is window.done_page
    assert not window.error_label.isVisible()
    password = window.password_label.text()
    (file,) = tmp_path.glob("*.cmdata")
    assert str(file) in window.path_label.text()
    header = transfer_file.unpack(file, tmp_path / "moved.db")
    export.open_encrypted(tmp_path / "moved.db", transfer_file.derive_key(password, header.salt)).close()
    assert old_app.snapshot(app) == before
    assert [path for path in (tmp_path / "work").rglob("*") if path.is_file()] == []

    def answer(text):
        question = QApplication.activeModalWidget()
        next(button for button in question.buttons() if button.text() == text).click()

    QTimer.singleShot(0, lambda: answer("Chưa"))
    window.close_button.click()
    assert window.isVisible()
    QTimer.singleShot(0, lambda: answer("Đã ghi, đóng"))
    window.close_button.click()
    assert not window.isVisible()


def test_the_wrong_data_makes_no_file(window, qtbot, app, tmp_path):
    window.sync = SyncState(False, True)
    read(window, qtbot, app)
    assert window.unsynced_label.text() == export_old_data.UNSYNCED[False]
    assert window.behind_label.text().startswith("CẢNH BÁO")
    window.back_button.click()
    assert window.pages.currentWidget() is window.start_page
    assert list(tmp_path.glob("*.cmdata")) == []
    assert [path for path in (tmp_path / "work").rglob("*") if path.is_file()] == []


def test_problems_are_shown_without_personal_data(window, qtbot, app):
    window.check_button.click()
    assert window.error_label.text() == "Hãy chọn thư mục của app cũ."
    connection = export.open_encrypted(app / "runtime" / "Database" / "center.db", old_app.KEY)
    connection.execute("UPDATE incomes SET amount = 'Nguyen Van Mau' WHERE id = 1")
    connection.close()
    read(window, qtbot, app)
    assert window.pages.currentWidget() is window.start_page
    assert "1 chỗ" in window.error_label.text()
    assert "- incomes (amount), số 1" in window.report_edit.toPlainText()
    assert "Nguyen" not in window.report_edit.toPlainText()


def test_an_unknown_error_shows_only_its_kind(window, qtbot, monkeypatch):
    def fail(_folder):
        raise KeyError("Nguyen Van Mau")

    monkeypatch.setattr(export_old_data, "prepare_export", fail)
    read(window, qtbot, "x")
    assert window.error_label.text().endswith("KeyError")


def test_an_open_app_is_refused(window, qtbot, app):
    lock = QLockFile(str(app / "runtime" / old_installation.INSTANCE_LOCK))
    assert lock.tryLock(0)
    read(window, qtbot, app)
    assert "đang mở" in window.error_label.text()
    lock.unlock()
    read(window, qtbot, app)
    assert window.pages.currentWidget() is window.confirm_page


def test_the_tool_starts_without_a_release_folder():
    # The EXE stands alone: these modules look for files beside it, or are not needed.
    code = (
        "import sys; sys.path[:0] = ['src', '.']; import export_old_data; "
        "print([name for name in ('centermanager.core.version', 'centermanager.app', 'git',"
        " 'centermanager_server') if name in sys.modules])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=old_app.ROOT, capture_output=True, text=True, check=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )
    assert result.stdout.strip() == "[]"
