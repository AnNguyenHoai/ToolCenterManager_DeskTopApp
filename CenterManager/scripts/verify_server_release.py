"""Check what is in a server package before it is published.

    python scripts/verify_server_release.py PACKAGE_FOLDER SOURCE_SHA

The package is for client computers and the repository is public, so it may hold only
the files named here: no Git, key, setting, data or migration, and no server address.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PICTURES = {f"centermanager/ui/assets/{name}" for name in (
    "logo-antechkids.png", "logo-mark.png", "app-icon.ico",
)}
FILES = {"CenterManager.exe", "README.txt", "RELEASE_MANIFEST.json"}
_FORBIDDEN_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".dpapi", ".pem", ".env")
_FORBIDDEN_NAMES = {"alembic.ini", "config.json", "git.exe"}


def forbidden_content(names: list[str]) -> list[str]:
    """What must not be packed inside the executable, whose files unpack at each start."""
    found = []
    for name in names:
        path = name.replace("\\", "/").lower()
        if (
            path.startswith(("migrations/", "runtime/", "git/"))
            or path.rsplit("/", 1)[-1] in _FORBIDDEN_NAMES
            # certifi brings the public certificates that HTTPS needs.
            or (path.endswith(_FORBIDDEN_SUFFIXES) and path != "certifi/cacert.pem")
        ):
            found.append(name)
    return found


def verify_export_tool(executable: Path, revisions: list[str], *, names=None) -> None:
    """The tool of TECH-114 brings every migration, and no data, key or setting."""
    packed = {name.replace("\\", "/") for name in (names or packed_names)(executable)}
    missing = {f"migrations/versions/{name}" for name in revisions} - packed
    _require_pictures(packed)
    if missing or not {"alembic.ini", "migrations/env.py"} <= packed:
        raise RuntimeError(f"Migrations are missing from the export tool: {sorted(missing)[:10]}")
    forbidden = [
        name for name in forbidden_content(sorted(packed))
        if name != "alembic.ini" and not name.startswith("migrations/")
    ]
    forbidden += [
        name for name in packed
        if name.startswith("migrations/") and name.lower().endswith(_FORBIDDEN_SUFFIXES)
    ]
    if forbidden:
        raise RuntimeError(f"Forbidden inside the export tool: {forbidden[:10]}")


def _require_pictures(packed) -> None:
    missing = PICTURES - {name.replace("\\", "/") for name in packed}
    if missing:
        raise RuntimeError(f"The logo is missing from the executable: {sorted(missing)}")


def packed_names(executable: Path) -> list[str]:
    """The files and, as ``name.py``, the modules of a one-file executable."""
    from PyInstaller.archive.readers import CArchiveReader

    archive = CArchiveReader(str(executable))
    names = list(archive.toc)
    for name in archive.toc:
        if name.lower().endswith(".pyz"):
            names.extend(
                module.replace(".", "/") + ".py"
                for module in archive.open_embedded_archive(name).toc
            )
    return names


def verify_server_package(root: Path, source_commit: str, *, names=packed_names) -> dict:
    root = Path(root)
    if not re.fullmatch(r"[0-9a-fA-F]{40}", source_commit):
        raise ValueError("The source commit must be a full 40-character SHA")
    files = {path.relative_to(root).as_posix() for path in root.rglob("*")}
    if files != FILES:
        raise RuntimeError(f"Unexpected or missing in the package: {sorted(files ^ FILES)}")
    manifest = json.loads((root / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
    if manifest.get("source_commit", "").lower() != source_commit.lower():
        raise RuntimeError("Source commit mismatch")
    if manifest.get("edition") != "server":
        raise RuntimeError("Not a server package: the app would work on local data")
    packed = names(root / "CenterManager.exe")
    if not any(name.endswith("centermanager/remote_app.py") for name in packed):
        raise RuntimeError("The content of the executable could not be read")
    _require_pictures(packed)
    forbidden = forbidden_content(packed)
    if forbidden:
        raise RuntimeError(f"Forbidden inside the executable: {forbidden[:10]}")
    return manifest


if __name__ == "__main__":
    verify_server_package(Path(sys.argv[1]), sys.argv[2])
    print("The server package holds only what it should.")
