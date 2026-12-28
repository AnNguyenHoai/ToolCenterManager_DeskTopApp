#!/usr/bin/env python3
"""Check on Windows the program that takes the data out of the old app (TECH-114).

    python scripts/ci/check_export_tool.py EXPORT_TOOL PICTURES TRANSFER_FILES

Uses the real executable on invented installations whose database is encrypted and whose
key is protected by Windows for this user, as the old app leaves them: one at the newest
revision and an older one. Their folders must not change by a byte, the file must hold
the same data, and neither a file, a log nor a command line may show the password, the
key or a person. The password in the pictures opens invented data. Both files and their
passwords go to TRANSFER_FILES, for the import into a real server (tests_deploy).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from check_remote_exe import wait_for
from pywinauto import Desktop

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
import old_app  # noqa: E402

from centermanager.database.migration import get_head_revision, upgrade_encrypted_copy_to_head  # noqa: E402
from centermanager_migrate import transfer_file  # noqa: E402
from centermanager_migrate.old_installation import INSTANCE_LOCK  # noqa: E402

TITLE = "CenterManager - Lấy dữ liệu từ app cũ"
WORK = Path(tempfile.gettempdir()) / "CenterManager-files"
desktop = Desktop(backend="uia")


class Tool:
    def __init__(self, executable: Path, pictures: Path) -> None:
        self._executable, self._pictures = executable, pictures
        self.start()

    def start(self) -> None:
        # Another folder, and no Python or Git to find.
        system = os.environ["SystemRoot"]
        self.process = subprocess.Popen(
            [str(self._executable)], cwd=tempfile.gettempdir(),
            env={**os.environ, "PATH": rf"{system}\System32;{system}"},
        )
        self.window = wait_for(
            "the tool opens", lambda: desktop.windows(title=TITLE, control_type="Window")
        )[0]

    def texts(self) -> str:
        return "\n".join(
            item.window_text() for item in self.window.descendants(control_type="Text")
        )

    def enter(self, field: str, value: Path) -> None:
        wait_for(f"the field {field!r} is there", lambda: next(
            item for item in self.window.descendants(control_type="Edit")
            if item.window_text() == field or item.element_info.name == field
        )).iface_value.SetValue(str(value))

    def press(self, title: str) -> None:
        wait_for(f"the button {title!r} can be used", lambda: next(
            item for item in self.window.descendants(control_type="Button")
            if item.window_text() == title and item.is_enabled()
        )).invoke()

    def read(self, folder: Path) -> None:
        self.enter("Thư mục của app cũ", folder)
        self.press("Đọc dữ liệu")

    def shows(self, text: str) -> str:
        wait_for(f"it says {text!r}", lambda: text in self.texts())
        return self.texts()

    def picture(self, name: str) -> None:
        self.window.set_focus()
        self.window.capture_as_image().save(self._pictures / f"export-{name}.png")

    def kill(self) -> None:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.process.pid)], check=False)
        wait_for("the tool is gone", lambda: self.process.poll() is not None)


def command_lines() -> str:
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process | ForEach-Object { $_.CommandLine }"],
        capture_output=True, text=True, errors="replace", check=True,
    ).stdout


def assert_nothing_readable(folders: list[Path], since: float, secrets: list[str]) -> int:
    """Search everything written below ``folders`` since the check began."""
    needles = [text.encode(kind) for text in secrets for kind in ("utf-8", "utf-16-le")]
    needles.append(old_app.KEY)
    searched = 0
    for folder in folders:
        for path in folder.rglob("*"):
            try:
                if not path.is_file() or path.stat().st_mtime < since:
                    continue
                content = path.read_bytes()
            except OSError:
                continue  # a file of Windows that is in use or already gone
            searched += 1
            assert not any(needle in content for needle in needles), f"readable data in {path}"
    return searched


def kept_copies() -> list[Path]:
    return [path for path in WORK.rglob("*") if path.is_file()]


def assert_unchanged(folder: Path, before: dict[str, tuple]) -> None:
    after = old_app.snapshot(folder)
    changed = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
    assert not changed, f"{folder.name} was changed: {sorted(changed)}"


def main(executable: Path, pictures: Path, transfer_files: Path) -> None:
    pictures.mkdir(parents=True, exist_ok=True)
    transfer_files.mkdir(parents=True)
    assert not kept_copies(), "not a clean computer"
    with tempfile.TemporaryDirectory(dir=Path.home(), prefix="Trung tâm ") as name:
        _check(executable, pictures, transfer_files, Path(name))


def _check(executable: Path, pictures: Path, transfer_files: Path, root: Path) -> None:
    from PySide6.QtCore import QLockFile

    newest = old_app.make(root / "App mới nhất", windows=True)
    older = old_app.make(root / "App cũ hơn", old_app.OLDER, windows=True)
    before = {folder: old_app.snapshot(folder) for folder in (newest, older)}
    usb = root / "USB"
    usb.mkdir()
    started = datetime.now(timezone.utc)
    since = time.time() - 2
    searched = [Path(tempfile.gettempdir()), Path(os.environ["APPDATA"]),
                Path(os.environ["LOCALAPPDATA"]), executable.parent, usb]
    passwords: list[str] = []

    tool = Tool(executable, pictures)
    try:
        lock = QLockFile(str(newest / "runtime" / INSTANCE_LOCK))
        assert lock.tryLock(0)
        tool.read(newest)
        tool.shows("App CenterManager cũ đang mở")
        lock.unlock()
        # The lock file of this script came and went, which is the new time of its folder.
        before[newest]["runtime"] = old_app.snapshot(newest)["runtime"]
        assert_unchanged(newest, before[newest])
        assert not kept_copies()
        print("OK: an open app is refused", flush=True)

        tool.read(newest)
        tool.shows("Bước 2.")
        assert kept_copies(), "nothing to look into"
        for path in kept_copies():  # its lock file cannot be read while it runs
            assert path.suffix == ".lock" or b"SQLite format 3" not in path.read_bytes(), path
        tool.kill()
        assert kept_copies(), "the killed tool should leave its encrypted copy"
        assert_nothing_readable(searched, since, [*old_app.SECRETS, old_app.KEY.hex()])
        assert_unchanged(newest, before[newest])
        print("OK: a killed tool leaves nothing readable", flush=True)

        for number, folder in enumerate((newest, older)):
            tool.start()
            tool.picture(f"{number}-start")
            tool.read(folder)
            shown = tool.shows("Bước 2.")
            if folder is newest:
                for line in ("Học sinh: 1 (và 1 đã lưu trữ)", "Lớp: 1", "Khoản thu: 2 (và 1 đã hủy)",
                             "Khoản chi: 1", "10:15 ngày 20/12/2026"):
                    assert line in shown, shown
            assert shown.count("Không kiểm được") == 2, shown  # these have no Git repository
            tool.picture(f"{number}-confirm")
            tool.enter("Nơi lưu file", usb)
            tool.press("Đúng, tạo file")
            shown = tool.shows("Bước 3.")
            tool.picture(f"{number}-password")
            passwords.append(next(line for line in shown.splitlines() if line.count("-") == 4 and len(line) == 24))
            plain = [text for password in passwords for text in (password, password.replace("-", ""))]
            running = command_lines()
            assert executable.name in running, "the list of processes is incomplete"
            assert not any(text in running for text in (*plain, *old_app.SECRETS, old_app.KEY.hex()))
            tool.press("Đóng")
            # The question is a window of its own or a child, whatever Windows makes of it.
            wait_for("it asks whether the password is written down", lambda: next(
                button for window in desktop.windows(title=TITLE)
                for button in window.descendants(control_type="Button")
                if button.window_text() == "Đã ghi, đóng"
            )).invoke()
            wait_for("the tool ends", lambda: tool.process.poll() is not None)
            assert tool.process.returncode == 0, tool.process.returncode
            assert not kept_copies(), kept_copies()
            assert_unchanged(folder, before[folder])
            print(f"OK: {folder.name} is exported and not changed by a byte", flush=True)

        count = assert_nothing_readable(searched, since, [*plain, *old_app.SECRETS, old_app.KEY.hex()])
        assert count >= 2, "the search did not reach the files"
        print(f"OK: no password, key or person in {count} files that were written meanwhile", flush=True)

        files = sorted(usb.iterdir())
        assert [path.suffix for path in files] == [transfer_file.SUFFIX] * 2, files
        head = get_head_revision(root / "x.db")
        for number, (file, password) in enumerate(zip(files, passwords)):
            shutil.copy(file, transfer_files / f"{number}{transfer_file.SUFFIX}")
            (transfer_files / f"{number}.txt").write_text(password, encoding="utf-8")
        for file, password, folder in zip(files, passwords, (newest, older)):
            moved = root / f"{file.stem}.db"
            header = transfer_file.unpack(file, moved)
            assert header.revision == head
            # Now that it was compared, upgrade the source as the old app would do it.
            source = folder / "runtime" / "Database" / "center.db"
            upgrade_encrypted_copy_to_head(source, old_app.KEY)
            key = transfer_file.derive_key(password, header.salt)
            found = old_app.contents(moved, key, upgraded_since=started)
            expected = old_app.contents(source, old_app.KEY, upgraded_since=started)
            assert expected["students"] and expected["incomes"]
            assert found == expected, [name for name in expected if found.get(name) != expected[name]]
        print("OK: both files open with their password and hold all rows", flush=True)
    except BaseException:
        from PIL import ImageGrab

        print(tool.texts() if tool.process.poll() is None else "The tool has ended.", flush=True)
        ImageGrab.grab().save(pictures / "export-failure.png")
        raise
    finally:
        if tool.process.poll() is None:
            tool.kill()


if __name__ == "__main__":
    # Its output is redirected, and the default encoding there has no Vietnamese letters.
    sys.stdout.reconfigure(encoding="utf-8")
    main(*(Path(argument).resolve() for argument in sys.argv[1:4]))
