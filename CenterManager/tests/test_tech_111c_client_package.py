"""TECH-111c: what the package for client computers holds, and when it can be released."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
from pathlib import Path

import pytest

from centermanager.core import application_identity, version

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "installer" / "centermanager-online.iss"
SHA = "a" * 40
PACKED = ["run", "PySide6/Qt6Core.dll", "certifi/cacert.pem", "centermanager/remote_app.py",
          "centermanager/ui/assets/logo-antechkids.png", "centermanager\\ui\\assets\\logo-mark.png",
          "centermanager/ui/assets/app-icon.ico"]


def _script(name: str):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"tech_111c_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = _script("verify_server_release.py")
release = _script("ci/check_release_version.py")


@pytest.fixture
def package(tmp_path):
    (tmp_path / "CenterManager.exe").write_bytes(b"MZ")
    (tmp_path / "README.txt").write_text("x", encoding="utf-8")
    (tmp_path / "RELEASE_MANIFEST.json").write_text(json.dumps({
        "application": "CenterManager", "version": "1.0.0",
        "edition": version.SERVER_EDITION, "source_commit": SHA,
    }), encoding="utf-8")
    return tmp_path


def _verify(package: Path, packed=PACKED):
    return verify.verify_server_package(package, SHA, names=lambda _exe: list(packed))


@pytest.mark.parametrize("picture", [name for name in PACKED if "assets" in name])
def test_a_package_without_the_logo_is_not_released(package, picture) -> None:
    with pytest.raises(RuntimeError, match="logo is missing"):
        _verify(package, [name for name in PACKED if name != picture])


def test_the_build_packs_the_pictures_of_the_interface() -> None:
    sys.path.insert(0, str(ROOT))
    import build_release

    packed = {item.rpartition(os.pathsep) for item in build_release._pictures()[1::2]}
    assert {target for _source, _sep, target in packed} == {"centermanager/ui/assets"}
    assert {name.replace("\\", "/").rpartition("/")[2] for name in PACKED if "assets" in name} <= {
        Path(source).name for source, _sep, _target in packed
    }


def test_a_server_package_is_accepted(package) -> None:
    assert _verify(package)["edition"] == "server"


@pytest.mark.parametrize("name", (
    "git/cmd/git.exe", "AdminTools/GitProvisioningAdmin.exe", "alembic.ini",
    "migrations/env.py", "runtime/Config/config.json", "runtime/Database/center.db",
    "database_key.dpapi", ".env",
))
def test_any_other_file_stops_the_release(package, name) -> None:
    path = package / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    with pytest.raises(RuntimeError, match="Unexpected or missing"):
        _verify(package)


def test_a_missing_file_stops_the_release(package) -> None:
    (package / "README.txt").unlink()
    with pytest.raises(RuntimeError, match="Unexpected or missing"):
        _verify(package)


@pytest.mark.parametrize("name", (
    "alembic.ini", "migrations/versions/0001.py", "migrations\\env.py", "git/__init__.py",
    "git.exe", "config.json", "runtime/Config/config.json", "data/center.db", "key.dpapi",
))
def test_forbidden_content_of_the_executable_stops_the_release(package, name) -> None:
    with pytest.raises(RuntimeError, match="Forbidden inside"):
        _verify(package, [*PACKED, name])


def test_an_executable_that_cannot_be_read_is_not_called_clean(package) -> None:
    with pytest.raises(RuntimeError, match="could not be read"):
        _verify(package, [])


@pytest.mark.parametrize("changed", ({"edition": None}, {"source_commit": "b" * 40}))
def test_a_wrong_manifest_stops_the_release(package, changed) -> None:
    path = package / "RELEASE_MANIFEST.json"
    manifest = {**json.loads(path.read_text(encoding="utf-8")), **changed}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RuntimeError):
        _verify(package)


@pytest.mark.parametrize("own, tags, released", (
    ("1.0.0-rc1", [], None),
    ("1.0.0-rc2", ["v1.0.0-rc1", "vacation", "other"], None),
    ("1.0.0", ["v1.0.0-rc2", "v0.9.0"], None),
    ("1.0.10", ["v1.0.9"], None),
    ("1.0.0", ["v1.0.0", "v0.9.0"], "v1.0.0"),
))
def test_a_new_version_can_be_released(own, tags, released) -> None:
    release.check(own, tags, released)


@pytest.mark.parametrize("own, tags, released", (
    ("1.0.0", ["v1.0.0"], None),
    ("1.0.0-rc1", ["v1.0.0"], None),
    ("1.0.9", ["v1.0.10"], None),
    ("1.0.0", ["v1.0.1"], "v1.0.1"),
    ("1.0.0", ["v1.0.0", "v1.1.0"], "v1.0.0"),
    ("one", [], None),
))
def test_an_old_or_repeated_version_is_refused(own, tags, released) -> None:
    with pytest.raises(ValueError):
        release.check(own, tags, released)


def test_the_installer_and_the_app_agree_on_names() -> None:
    source = INSTALLER.read_text(encoding="utf-8-sig")
    assert f"AppMutex={application_identity.SERVER_EDITION_MUTEX}\n" in source
    ids = re.findall(r'AppUserModelID: "([^"]+)"', source)
    assert ids == [application_identity.WINDOWS_SERVER_APP_USER_MODEL_ID] * 2
    app_id = re.search(r"^AppId=\{(\{[0-9A-F-]{36}\})$", source, re.MULTILINE).group(1)
    checked = (ROOT / "scripts" / "ci" / "check_client_installer.py").read_text(encoding="utf-8")
    assert f"{app_id}_is1" in checked


def test_the_installer_script_is_read_as_utf_8() -> None:
    assert INSTALLER.read_bytes().startswith(b"\xef\xbb\xbf")


def test_the_release_builds_no_server_address_into_the_app() -> None:
    from centermanager.core.config import _DEFAULT_CONFIG

    assert _DEFAULT_CONFIG["backend"] == {"server_url": ""}
