# -*- coding: utf-8 -*-
"""The window that takes the data out of the old app, for the move to the server.

Built as one EXE by ``build_release.py --export-tool``. All the work is done by
``centermanager_migrate.export``; nothing here writes a log or a report by itself.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

# In a checkout; the EXE has the modules inside.
_SOURCE = Path(__file__).resolve().parent / "src"
if _SOURCE.is_dir() and str(_SOURCE) not in sys.path:
    sys.path.insert(0, str(_SOURCE))

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from centermanager.ui.application_icon import build_application_icon
from centermanager.ui.design_system.desktop import set_role, use_app_style
from centermanager.ui.background import run_in_background
from centermanager_migrate.export import (
    DataNotClean,
    ExportError,
    PreparedExport,
    WrittenExport,
    prepare_export,
)

TITLE = "CenterManager - Lấy dữ liệu từ app cũ"
UNSYNCED = {
    True: "CẢNH BÁO: dữ liệu trên máy này khác bản đã đồng bộ gần nhất, có thể còn thay đổi "
          "chưa đưa lên GitHub. Hãy mở app cũ, đồng bộ xong rồi làm lại.",
    False: "Máy này không còn thay đổi nào chưa đồng bộ.",
    None: "Không kiểm được máy này còn thay đổi chưa đồng bộ hay không.",
}
BEHIND = {
    True: "CẢNH BÁO: dữ liệu trên máy này không phải bản mới nhất trên GitHub. Hãy mở app cũ "
          "khi có mạng để nhận bản mới, hoặc dùng máy khác.",
    False: "Máy này có đúng bản mới nhất trên GitHub.",
    None: "Không kiểm được máy này có bản mới nhất trên GitHub hay không (cần có mạng).",
}
UNEXPECTED = "Có lỗi ngoài dự kiến. App cũ không bị thay đổi. Hãy báo Developer mã lỗi: "


def _label(text: str = "", role: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return set_role(label, role) if role else label


def _heading(text: str) -> QLabel:
    return _label(text, "sectionTitle")


class ExportWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._prepared: Optional[PreparedExport] = None
        self._busy = False
        self._password_is_shown = False
        self.setWindowTitle(TITLE)
        self.setWindowIcon(build_application_icon())
        self.setMinimumSize(640, 460)

        self.pages = QStackedWidget()
        self.start_page = self._build_start_page()
        self.confirm_page = self._build_confirm_page()
        self.done_page = self._build_done_page()
        for page in (self.start_page, self.confirm_page, self.done_page):
            self.pages.addWidget(page)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress_label = _label()
        self.error_label = _label(role="error")
        self.report_edit = QPlainTextEdit()
        self.report_edit.setReadOnly(True)
        self.report_edit.setAccessibleName("Báo cáo")

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.addWidget(self.pages)
        layout.addWidget(self.error_label)
        layout.addWidget(self.report_edit)
        layout.addWidget(self.progress_label)
        layout.addWidget(self.progress)
        self._show_error("")
        self._set_busy("")

    # ----- Pages -----

    def _folder_row(self, name: str, text: str) -> tuple[QHBoxLayout, QLineEdit]:
        edit = QLineEdit(text)
        edit.setAccessibleName(name)
        button = QPushButton("Chọn…")

        def choose() -> None:
            folder = QFileDialog.getExistingDirectory(self, name, edit.text())
            if folder:
                edit.setText(folder)

        button.clicked.connect(choose)
        row = QHBoxLayout()
        row.addWidget(edit)
        row.addWidget(button)
        return row, edit

    def _build_start_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(_heading("Bước 1. Chọn thư mục của app cũ"))
        layout.addWidget(_label(
            "Làm trên máy có dữ liệu mới nhất, bằng đúng tài khoản Windows vẫn dùng app. "
            "Đóng app CenterManager cũ ở mọi máy trước khi làm.\n\n"
            "Công cụ chỉ đọc thư mục này, không sửa gì trong đó."
        ))
        row, self.source_edit = self._folder_row("Thư mục của app cũ", "")
        self.source_edit.setPlaceholderText("Thư mục có file CenterManager.exe")
        layout.addLayout(row)
        self.check_button = QPushButton("Đọc dữ liệu")
        set_role(self.check_button, "primary")
        self.check_button.clicked.connect(self.check)
        layout.addWidget(self.check_button, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addStretch()
        return page

    def _build_confirm_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(_heading("Bước 2. Đây có phải dữ liệu mới nhất không?"))
        layout.addWidget(_label("So các số sau với app cũ:"))
        self.summary_label = _label(role="strong")
        self.unsynced_label, self.behind_label = _label(), _label()
        for label in (self.summary_label, self.unsynced_label, self.behind_label):
            layout.addWidget(label)
        layout.addWidget(_label("Lưu file vào (có thể chọn thẳng USB):"))
        desktop = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
        row, self.target_edit = self._folder_row("Nơi lưu file", desktop)
        layout.addLayout(row)
        self.back_button = QPushButton("Không đúng, chọn lại")
        self.back_button.clicked.connect(self.start_again)
        self.create_button = QPushButton("Đúng, tạo file")
        set_role(self.create_button, "primary")
        self.create_button.clicked.connect(self.create_file)
        buttons = QHBoxLayout()
        buttons.addWidget(self.back_button)
        buttons.addStretch()
        buttons.addWidget(self.create_button)
        layout.addLayout(buttons)
        layout.addStretch()
        return page

    def _build_done_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(_heading("Bước 3. Ghi lại mật khẩu"))
        layout.addWidget(_label(
            "Ghi mật khẩu này ra giấy ngay bây giờ. Nó chỉ hiện một lần, không được lưu ở đâu, "
            "và server sẽ hỏi khi nhập dữ liệu. Mất mật khẩu thì tạo lại file khác."
        ))
        self.password_label = _label()
        self.password_label.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 24px; font-weight: bold;"
        )
        self.password_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.password_label)
        self.path_label = _label()
        layout.addWidget(self.path_label)
        layout.addWidget(_label(
            "Chép file này bằng USB sang máy chủ. Không để mật khẩu chung với USB, và không gửi "
            "mật khẩu cùng file qua mạng. Từ bây giờ đừng nhập thêm vào app cũ: những gì nhập "
            "sau lúc này không có trong file."
        ))
        self.close_button = QPushButton("Đóng")
        self.close_button.clicked.connect(self.close)
        layout.addWidget(self.close_button, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addStretch()
        return page

    # ----- State -----

    def _set_busy(self, text: str) -> None:
        self._busy = bool(text)
        self.progress_label.setText(text)
        self.progress_label.setVisible(self._busy)
        self.progress.setVisible(self._busy)
        self.pages.setEnabled(not self._busy)

    def _show_error(self, text: str, report: str = "") -> None:
        self.error_label.setText(text)
        self.error_label.setVisible(bool(text))
        self.report_edit.setPlainText(report)
        self.report_edit.setVisible(bool(report))

    def _failed(self, error: Exception) -> None:
        self._set_busy("")
        if isinstance(error, DataNotClean):
            self._show_error(str(error), error.report)
        elif isinstance(error, ExportError):
            self._show_error(str(error))
        else:
            # The text of an unknown error can hold a path or a value.
            self._show_error(UNEXPECTED + type(error).__name__)

    def _discard(self) -> None:
        if self._prepared is not None:
            self._prepared.discard()
            self._prepared = None

    # ----- Steps -----

    def check(self) -> None:
        folder = self.source_edit.text().strip().strip('"')
        if not folder:
            self._show_error("Hãy chọn thư mục của app cũ.")
            return
        self._show_error("")
        self._set_busy("Đang chép và kiểm tra dữ liệu, có thể mất vài phút…")
        run_in_background(self, lambda: prepare_export(Path(folder)), self._confirm, self._failed)

    def _confirm(self, prepared: PreparedExport) -> None:
        self._set_busy("")
        self._show_error("")
        self._prepared = prepared
        lines = [
            f"{item.label}: {item.current}"
            + (f" (và {item.others} {item.others_label})" if item.others else "")
            for item in prepared.summary.counts
        ]
        newest = prepared.summary.newest
        lines.append(
            "Lần nhập hoặc sửa gần nhất: "
            + (f"{newest:%H:%M ngày %d/%m/%Y}" if newest else "không có")
        )
        self.summary_label.setText("\n".join(lines))
        for label, texts, state in (
            (self.unsynced_label, UNSYNCED, prepared.sync.unsynced),
            (self.behind_label, BEHIND, prepared.sync.behind),
        ):
            label.setText(texts[state])
            set_role(label, {True: "error", False: "done", None: "attention"}[state])
        self.pages.setCurrentWidget(self.confirm_page)

    def start_again(self) -> None:
        self._discard()
        self._show_error("")
        self.pages.setCurrentWidget(self.start_page)

    def create_file(self) -> None:
        folder = self.target_edit.text().strip().strip('"')
        if not folder:
            self._show_error("Hãy chọn nơi lưu file.")
            return
        prepared = self._prepared
        self._show_error("")
        self._set_busy("Đang mã hóa, ghi file rồi đọc lại để kiểm tra…")
        run_in_background(self, lambda: prepared.write(Path(folder)), self._show_password, self._failed)

    def _show_password(self, written: WrittenExport) -> None:
        self._set_busy("")
        self._show_error("")
        self._discard()
        self.password_label.setText(written.password)
        self._password_is_shown = True
        self.path_label.setText(f"File: {written.path}")
        self.pages.setCurrentWidget(self.done_page)

    def _password_is_written_down(self) -> bool:
        question = QMessageBox(
            QMessageBox.Icon.Question, TITLE,
            "Bạn đã ghi lại mật khẩu chưa? Đóng rồi thì không xem lại được.", parent=self,
        )
        stay = question.addButton("Chưa", QMessageBox.ButtonRole.RejectRole)
        close = question.addButton("Đã ghi, đóng", QMessageBox.ButtonRole.AcceptRole)
        question.setDefaultButton(stay)
        question.setEscapeButton(stay)
        question.exec()
        return question.clickedButton() is close

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._busy:
            # Ending now would leave the encrypted copy in the temporary folder.
            self._show_error("Đang làm dở, hãy chờ xong rồi đóng.")
            event.ignore()
            return
        if self._password_is_shown and not self._password_is_written_down():
            event.ignore()
            return
        self._discard()
        event.accept()


def main() -> int:
    application = QApplication(sys.argv)
    use_app_style(application)
    window = ExportWindow()
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(main())
