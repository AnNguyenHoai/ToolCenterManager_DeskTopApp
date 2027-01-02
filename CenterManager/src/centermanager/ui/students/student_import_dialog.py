# -*- coding: utf-8 -*-
"""
StudentImportDialog - dialog for importing students.

In server mode the rows are read here and sent in the background (TECH-110c). The dialog
then stays open until the server has answered, so that the user learns what was saved.
"""
import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFileDialog, QTextEdit, QProgressBar, QMessageBox
)

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.client import WriteOutcomeUnknown
from centermanager.services.student_import_service import (
    StudentImportPreview, StudentImportResult, StudentImportRow, StudentImportService,
)
from centermanager.ui.edit_access import server_mode
from centermanager.ui.file_transfer import FileTransfer, error_text

logger = logging.getLogger(__name__)

# An import holds up to 1000 rows; a message box that lists them all leaves the screen.
SHOWN_IN_QUESTION = 10
UNKNOWN_IMPORT_TEXT = (
    "Chưa chắc đã lưu: mất kết nối khi đang chờ máy chủ trả lời. "
    "Hãy xem danh sách học sinh trước khi nhập lại file này."
)


def _some(items: list[int]) -> str:
    text = ", ".join(str(item) for item in items[:SHOWN_IN_QUESTION])
    return text + ("…" if len(items) > SHOWN_IN_QUESTION else "")


class StudentImportDialog(AppDialog):
    """Dialog for importing students from Excel."""

    def __init__(
        self,
        import_service: StudentImportService,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._service = import_service
        self.setWindowTitle("Import Students")
        self.setMinimumSize(500, 400)
        self.setModal(True)

        self._file_path: Optional[Path] = None
        self._did_import = False
        # Whether the last import may have been saved without an answer (server mode).
        self.outcome_unknown = False
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        file_layout = QHBoxLayout()
        self.file_label = QLabel("No file selected")
        self.file_label.setStyleSheet("color: #666;")
        self.browse_btn = QPushButton("Browse...")
        self.browse_btn.clicked.connect(self._browse)
        file_layout.addWidget(self.file_label)
        file_layout.addWidget(self.browse_btn)
        layout.addLayout(file_layout)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        self.transfer = FileTransfer(self, title="Import Students")
        self.transfer.busy_changed.connect(self._set_busy)
        layout.addWidget(self.transfer)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setPlaceholderText("Import log will appear here...")
        layout.addWidget(self.log_text)

        btn_layout = QHBoxLayout()
        self.import_btn = QPushButton("Import")
        self.import_btn.setEnabled(False)
        self.import_btn.clicked.connect(self._import)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self._close)
        btn_layout.addStretch()
        btn_layout.addWidget(self.import_btn)
        btn_layout.addWidget(self.close_btn)
        layout.addLayout(btn_layout)

    def _close(self) -> None:
        if self._did_import:
            self.accept()
        else:
            self.reject()

    def _browse(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Excel File",
            "",
            "Excel Files (*.xlsx)"
        )
        if file_path:
            self._file_path = Path(file_path)
            self.file_label.setText(self._file_path.name)
            self.import_btn.setEnabled(True)
            self.log_text.clear()
            self.log_text.append(f"Selected: {self._file_path}")
            self.transfer.clear()

    def _set_busy(self, busy: bool) -> None:
        for button in (self.browse_btn, self.import_btn, self.close_btn):
            button.setEnabled(not busy)

    def reject(self) -> None:
        """Esc and the X come here as well."""
        if self.transfer.busy:
            return
        if server_mode() and self._did_import:
            self.accept()
            return
        super().reject()

    def _import(self) -> None:
        if server_mode():
            self._check_file(self._file_path)
            return
        if not self._file_path or not self._file_path.exists():
            QMessageBox.warning(self, "Error", "File does not exist.")
            return

        try:
            total, validation_errors = self._service.preview_from_excel(self._file_path)
            if validation_errors:
                QMessageBox.warning(self, "Invalid import file",
                    "\n".join(validation_errors[:15]))
                return
            answer = QMessageBox.question(
                self, "Confirm Student import",
                f"{total} students will be imported. Existing Student codes will be skipped; "
                "no Enrollment or tuition data will be created. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        except Exception as exc:
            logger.exception("Student import preview failed")
            QMessageBox.critical(self, "Invalid import file", str(exc))
            return

        self.import_btn.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)

        try:
            success, errors, error_list = self._service.import_from_excel(self._file_path)
            self.log_text.clear()
            self._did_import = self._did_import or success > 0
            self.log_text.append(f"Import completed: {success} succeeded, {errors} failed.")
            if error_list:
                self.log_text.append("\n--- Errors ---")
                for err in error_list:
                    self.log_text.append(f"• {err}")
            else:
                self.log_text.append("All records imported successfully.")
            QMessageBox.information(
                self,
                "Import Summary",
                f"Imported {success} students.\n{errors} errors."
            )
        except Exception as e:
            logger.exception("Import failed")
            QMessageBox.critical(self, "Error", f"Import failed: {str(e)}")
        finally:
            self.progress.setVisible(False)
            self.import_btn.setEnabled(True)

    # --- Server mode ----------------------------------------------------------------

    def _check_file(self, path: Path) -> None:
        def check() -> tuple[list[StudentImportRow], list[str], Optional[StudentImportPreview]]:
            rows, errors = self._service.read_file(path)
            return rows, errors, None if errors else self._service.preview(rows)

        def done(answer) -> None:
            rows, errors, preview = answer
            self.log_text.clear()
            if errors:
                self.transfer.show_problem(
                    "Chưa nhập học sinh nào. Hãy sửa các lỗi dưới đây trong file rồi bấm Import lại."
                )
                self._log(errors)
            elif preview.already_there == len(rows):
                self.transfer.show_note("Mọi mã học sinh trong file đều đã có, không có gì để nhập.")
            elif self._confirm(rows, preview):
                self._send(rows)

        def failed(error: Exception) -> None:
            self.transfer.show_problem(error_text(error, "Chưa nhập học sinh nào"))

        self.transfer.run("Đang kiểm tra file…", check, done, failed)

    def _confirm(self, rows: list[StudentImportRow], preview: StudentImportPreview) -> bool:
        lines = [
            f"Sẽ nhập {len(rows) - preview.already_there} học sinh. "
            "Không tạo ghi danh hay học phí."
        ]
        if preview.already_there:
            lines.append(
                f"Bỏ qua {preview.already_there} dòng vì mã học sinh đã có trong danh sách."
            )
        if preview.same_person:
            lines.append(
                f"{len(preview.same_person)} dòng trùng cả họ tên và ngày sinh với học sinh đã có "
                f"(dòng {_some(preview.same_person)}). Các dòng này vẫn được nhập thành học sinh mới."
            )
        lines.append("Tiếp tục?")
        answer = QMessageBox.question(
            self, "Xác nhận nhập học sinh", "\n\n".join(lines),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _send(self, rows: list[StudentImportRow]) -> None:
        def done(result: StudentImportResult) -> None:
            self.outcome_unknown = False
            self.import_btn.setEnabled(False)  # the same file is done
            self._did_import = self._did_import or result.created > 0
            self.transfer.show_note(f"Đã nhập {result.created} học sinh.")
            if result.skipped:
                self.log_text.append(f"Bỏ qua {len(result.skipped)} mã đã có:")
                self._log(result.skipped)

        def failed(error: Exception) -> None:
            if isinstance(error, WriteOutcomeUnknown):
                # A second try would create the students without a code again.
                self.outcome_unknown = self._did_import = True
                self.import_btn.setEnabled(False)
                self.transfer.show_problem(UNKNOWN_IMPORT_TEXT)
            else:
                self.transfer.show_problem(error_text(error, "Chưa nhập học sinh nào"))

        self.transfer.run(
            f"Đang nhập {len(rows)} dòng…", lambda: self._service.import_rows(rows), done, failed,
        )

    def _log(self, lines: list[str]) -> None:
        for line in lines:
            self.log_text.append(f"• {line}")
