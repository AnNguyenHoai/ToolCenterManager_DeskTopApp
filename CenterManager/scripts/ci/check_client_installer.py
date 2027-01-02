#!/usr/bin/env python3
"""Check on Windows the installer for client computers, as a person would use it.

    python scripts/ci/check_client_installer.py INSTALLER PACKAGE_FOLDER OLD_PACKAGE PICTURES

PACKAGE_FOLDER is the server package inside INSTALLER; OLD_PACKAGE is the unpacked
package of the older app, which stays open during the whole check. Installs on a
computer without settings, enters the address, signs in, starts again, installs a newer
version over it and uninstalls. The runtime folder of the older app must not change.
Windows are drawn into PICTURES. Needs Inno Setup in CM_ISCC for the newer version.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import winreg
from http.server import ThreadingHTTPServer
from pathlib import Path

from check_remote_exe import PASSWORD, USERNAME, StandInServer, wait_for
from pywinauto import Desktop

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

NAME = "CenterManager Online"
NEWER = "99.0.0"
LOGIN, ADDRESS, MAIN = "AnTechKids - Đăng nhập", "AnTechKids - Máy chủ", "AnTechKids - Management App"
APP = Path(os.environ["LOCALAPPDATA"]) / "Programs" / NAME
CONFIG = APP / "runtime" / "Config" / "config.json"
UNINSTALL_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    r"\{2ADBEEF8-4A77-4FC9-B6DA-7C9F93104138}_is1"
)
SILENT = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
desktop = Desktop(backend="uia")


def shortcuts() -> list[Path]:
    from ctypes import create_unicode_buffer, windll

    found = []
    for folder in (0x10, 0x02):  # the desktop and the Start menu programs of this user
        path = create_unicode_buffer(260)
        assert windll.shell32.SHGetFolderPathW(None, folder, None, 0, path) == 0
        found.append(Path(path.value) / f"{NAME}.lnk")
    return found


def is_registered() -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY))
    except FileNotFoundError:
        return False
    return True


def snapshot(folder: Path) -> dict[str, tuple]:
    """Name, size, time and content of everything below ``folder``."""
    files: dict[str, tuple] = {}
    for path in sorted(folder.rglob("*")):
        state = path.stat()
        content = None
        if path.is_file():
            try:
                content = hashlib.sha256(path.read_bytes()).hexdigest()
            except PermissionError:
                content = "locked by the older app"
        files[path.relative_to(folder).as_posix()] = (
            state.st_size, state.st_mtime_ns if path.is_file() else None, content
        )
    return files


def serve() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), StandInServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}"


class Windows:
    """The windows of the app, without those that were open before."""

    def __init__(self, pictures: Path) -> None:
        self.older: set[int] = set()
        self._pictures = pictures
        self._number = 0

    def open_now(self, title: str) -> list:
        return [
            window for window in desktop.windows(title=title, control_type="Window")
            if window.handle not in self.older
        ]

    def wait(self, title: str):
        return wait_for(f"the window {title!r} opens", lambda: self.open_now(title))[0]

    def picture(self, window, name: str) -> None:
        self._number += 1
        window.set_focus()
        window.capture_as_image().save(self._pictures / f"{self._number:02}-{name}.png")


def button_names(window) -> set[str]:
    return {item.window_text() for item in window.descendants(control_type="Button")}


def press(window, title: str) -> None:
    button = wait_for(
        f"the button {title!r} can be used",
        lambda: next(
            item for item in window.descendants(control_type="Button")
            if item.window_text() == title and item.is_enabled()
        ),
    )
    button.invoke()


def texts(window) -> str:
    return "\n".join(item.window_text() for item in window.descendants(control_type="Text"))


def start_app() -> subprocess.Popen:
    # A computer of the staff has no Git. The working folder is not that of the app.
    system = os.environ["SystemRoot"]
    return subprocess.Popen(
        [str(APP / "CenterManager.exe")], cwd=tempfile.gettempdir(),
        env={**os.environ, "PATH": rf"{system}\System32;{system}"},
    )


def wait_for_exit(app: subprocess.Popen) -> None:
    wait_for("the app ends", lambda: app.poll() is not None)
    assert app.returncode == 0, f"exit code {app.returncode}"


def run_setup(program: Path, *options: str) -> int:
    return subprocess.run([str(program), *SILENT, *options], timeout=300).returncode


def app_has_ended() -> bool:
    """Windows opens a program file for writing only when nobody runs it."""
    with (APP / "CenterManager.exe").open("r+b"):
        return True


def install_by_hand(installer: Path, windows: Windows) -> None:
    """Install with the wizard and close the app that it opens at the end."""
    setup = subprocess.Popen([str(installer)])
    # The version follows the name.
    wizard = wait_for("the installer opens", lambda: next(
        window for window in desktop.windows(control_type="Window")
        if window.window_text().startswith(f"Cài đặt {NAME}")
    ))
    windows.picture(wizard, "installer-start")
    press(wizard, "Cài đặt")
    wait_for("the installer has finished", lambda: "Xong" in button_names(wizard))
    windows.picture(wizard, "installer-end")
    installed = {path.name for path in APP.iterdir()}
    assert installed == {
        "CenterManager.exe", "README.txt", "RELEASE_MANIFEST.json",
        "unins000.dat", "unins000.exe",
    }, installed
    press(wizard, "Xong")
    wait_for("the installer ends", lambda: setup.poll() is not None)
    assert setup.returncode == 0
    press(windows.wait(ADDRESS), "Hủy")
    wait_for("the app ends without an address", app_has_ended)


def newer_installer(package: Path, folder: Path) -> Path:
    """The same app under a higher version, as the next release would be."""
    import build_release

    copy = folder / "package"
    shutil.copytree(package, copy)
    manifest = json.loads((copy / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
    manifest["version"] = NEWER
    (copy / "RELEASE_MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
    return build_release.compile_installer(copy, NEWER, folder)


def installed_version() -> str:
    return json.loads((APP / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))["version"]


def close_login(login, app: subprocess.Popen) -> None:
    login.close()
    wait_for_exit(app)


def main(installer: Path, package: Path, old: Path, pictures: Path) -> None:
    pictures.mkdir(parents=True, exist_ok=True)
    windows = Windows(pictures)
    address = serve()
    assert not APP.exists() and not is_registered(), "not a clean computer"

    # The older app is open and stays open.
    old_config = old / "runtime" / "Config" / "config.json"
    old_config.write_text(
        json.dumps({"backend": {"mode": "remote", "server_url": serve()}}), encoding="utf-8"
    )
    (old / "runtime" / "Database" / "center.db").write_bytes(b"stands for the real data")
    old_app = subprocess.Popen([str(old / "CenterManager.exe")], cwd=old)
    app = None
    try:
        old_login = windows.wait(LOGIN)
        windows.older.add(old_login.handle)
        before = snapshot(old / "runtime")
        assert before["Database/center.db"][0] > 0

        assert run_setup(installer, f"/DIR={old}") != 0
        assert not is_registered() and not list(old.glob("unins*"))
        print("OK: the installer refuses the folder of the older app", flush=True)

        install_by_hand(installer, windows)
        assert is_registered() and all(path.exists() for path in shortcuts()), shortcuts()
        version = installed_version()
        print(f"OK: version {version} is installed without settings, Git or data", flush=True)

        app = start_app()
        dialog = windows.wait(ADDRESS)
        edit = dialog.descendants(control_type="Edit")[0]
        edit.iface_value.SetValue("no-such-server.invalid")
        press(dialog, "Kiểm tra kết nối")
        wait_for("an unknown address is named", lambda: "Không tìm thấy địa chỉ" in texts(dialog))
        windows.picture(dialog, "address-unknown")
        # It takes the place of the other button once the server has been found.
        assert "Tiếp tục" not in button_names(dialog)
        edit.iface_value.SetValue(address)
        press(dialog, "Kiểm tra kết nối")
        wait_for("the server is found", lambda: "Đã kết nối được máy chủ" in texts(dialog))
        windows.picture(dialog, "address-found")
        press(dialog, "Tiếp tục")
        login = windows.wait(LOGIN)
        windows.picture(login, "sign-in")
        assert f"Máy chủ: {address.removeprefix('http://')}" in texts(login), texts(login)
        username, password = login.descendants(control_type="Edit")[:2]
        username.iface_value.SetValue(USERNAME)
        password.iface_value.SetValue(PASSWORD)
        press(login, "Đăng nhập")
        window = windows.wait(MAIN)
        windows.picture(window, "main-window")

        assert run_setup(installer) != 0
        assert run_setup(APP / "unins000.exe") != 0
        assert app.poll() is None and (APP / "CenterManager.exe").exists() and is_registered()
        print("OK: nothing is replaced or removed while the app is open", flush=True)
        window.close()
        wait_for_exit(app)
        saved = json.loads(CONFIG.read_text(encoding="utf-8"))
        assert saved["backend"] == {"mode": "remote", "server_url": address}, saved
        assert not list(APP.rglob("*.db")), "the app created a local database"

        app = start_app()
        login = windows.wait(LOGIN)
        assert not windows.open_now(ADDRESS)
        close_login(login, app)
        print("OK: the second start does not ask for the address", flush=True)

        settings = CONFIG.read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            assert run_setup(newer_installer(package, Path(folder))) == 0
        assert installed_version() == NEWER != version
        assert CONFIG.read_bytes() == settings
        app = start_app()
        login = windows.wait(LOGIN)
        assert not windows.open_now(ADDRESS)
        close_login(login, app)
        print("OK: a newer version keeps the address", flush=True)

        assert run_setup(APP / "unins000.exe") == 0
        # The uninstaller goes on in a copy of itself.
        wait_for("the folder of the app is gone", lambda: not APP.exists())
        wait_for("the app is not registered any more", lambda: not is_registered())
        assert not any(path.exists() for path in shortcuts()), shortcuts()

        assert old_app.poll() is None, "the older app was closed"
        after = snapshot(old / "runtime")
        changed = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
        assert not changed, f"the runtime folder of the older app changed: {changed}"
        print("OK: the older app is still open and its runtime folder is unchanged", flush=True)
        old_login.close()
        wait_for("the older app ends", lambda: old_app.poll() is not None)
    except BaseException:
        for shown in desktop.windows():
            print("Open window:", repr(shown.window_text()), flush=True)
            if NAME in shown.window_text() or shown.window_text() in {LOGIN, ADDRESS}:
                for item in shown.descendants():
                    print("   ", item.element_info.control_type, repr(item.window_text()))
        from PIL import ImageGrab

        ImageGrab.grab().save(pictures / "99-failure.png")
        raise
    finally:
        for process in (app, old_app):
            if process is not None and process.poll() is None:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], check=False)


if __name__ == "__main__":
    # Its output is redirected, and the default encoding there has no Vietnamese letters.
    sys.stdout.reconfigure(encoding="utf-8")
    main(*(Path(argument).resolve() for argument in sys.argv[1:5]))
