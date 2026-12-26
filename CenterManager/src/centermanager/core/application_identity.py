# -*- coding: utf-8 -*-
"""Canonical visible product identity for the desktop application.

Internal package/runtime identifiers intentionally remain ``centermanager`` / ``CenterManager``
so existing runtime folders, locks, migrations, and synchronization paths are not renamed.
"""

APPLICATION_DISPLAY_NAME = "AnTechKids - Management App"
APPLICATION_PRODUCT_NAME = "AnTechKids Management App"
APPLICATION_ORGANIZATION = "AnTechKids"
APPLICATION_INTERNAL_NAME = "CenterManager"

WINDOWS_APP_USER_MODEL_ID = "AnTechKids.CenterManager"
# Both packages can run side by side, so the taskbar keeps them apart.
WINDOWS_SERVER_APP_USER_MODEL_ID = "AnTechKids.CenterManager.Online"

# Held while the server package runs; "AppMutex" of installer/centermanager-online.iss.
SERVER_EDITION_MUTEX = "AnTechKids.CenterManager.Online.Running"

# Every release, also a release candidate, which GitHub leaves out of "latest".
DOWNLOAD_PAGE = "https://github.com/AnNguyenHoai/ToolCenterManager_DeskTopApp/releases"

_mutex_handle = None


def configure_windows_app_identity() -> bool:
    """Set stable Windows taskbar/shell identity before QApplication is created."""
    import sys

    if sys.platform != "win32":
        return False
    from centermanager.core.version import is_server_edition

    app_id = WINDOWS_SERVER_APP_USER_MODEL_ID if is_server_edition() else WINDOWS_APP_USER_MODEL_ID
    try:
        import ctypes

        setter = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        setter.argtypes = [ctypes.c_wchar_p]
        setter.restype = ctypes.c_long
        hresult = setter(app_id)
        return hresult >= 0
    except Exception:
        return False


def announce_running_to_installer() -> None:
    """Let the installer ask to close the app before it replaces or removes files.

    Windows releases the mutex when the process ends, however it ends.
    """
    import sys

    global _mutex_handle
    if sys.platform != "win32" or _mutex_handle is not None:
        return
    import ctypes

    create = ctypes.windll.kernel32.CreateMutexW
    create.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    create.restype = ctypes.c_void_p
    _mutex_handle = create(None, False, SERVER_EDITION_MUTEX)
