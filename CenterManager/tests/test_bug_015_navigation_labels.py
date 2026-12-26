"""BUG-015: the sidebar shows "Roles & Permissions", not "Roles_Permissions"."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence

from centermanager.ui.workspace_navigation import WorkspaceNavigation


def test_an_ampersand_in_a_label_is_shown(qtbot) -> None:
    labels = ["Users", "Roles & Permissions", "Backup & Recovery"]
    navigation = WorkspaceNavigation("Admin Workspace", [
        {"id": str(number), "label": label} for number, label in enumerate(labels)
    ])
    qtbot.addWidget(navigation)
    for button, label in zip(navigation._buttons, labels, strict=True):
        assert button.shortcut() == QKeySequence()
        # What Qt draws: a doubled "&" is one "&", a single one is left out.
        shown = button.text().replace("&&", "\0").replace("&", "").replace("\0", "&")
        assert shown == button.accessibleName() == label
    selected = []
    navigation.page_selected.connect(selected.append)
    qtbot.mouseClick(navigation._buttons[1], Qt.MouseButton.LeftButton)
    assert selected == ["1"]
