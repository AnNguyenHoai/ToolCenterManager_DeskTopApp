"""The trial kit for server mode never touches the data of the local application."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

TRIAL = Path(__file__).resolve().parents[1] / "trial"


@pytest.fixture
def kit():
    spec = importlib.util.spec_from_file_location("trial_kit", TRIAL / "trial.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def trial(kit, tmp_path, monkeypatch):
    """The kit in an empty clone; it must not start any program."""
    def refuse(*args, **_kwargs):
        raise AssertionError(f"Unexpected program: {args}")
    monkeypatch.setattr(kit.subprocess, "run", refuse)
    monkeypatch.setattr(kit.venv, "create", refuse)
    return kit.Trial(tmp_path)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _files(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in root.rglob("*") if path.is_file()
    }


@pytest.mark.parametrize(("name", "text"), [
    ("runtime/Database/center.db", "local data"),
    ("runtime/repository/center.db", "local data"),
    ("runtime/Config/config.json", '{"backend": {"mode": "local", "server_url": ""}}'),
    ("runtime/Config/config.json",
     '{"backend": {"mode": "remote", "server_url": "https://center.example"}}'),
    ("runtime/Config/config.json", "not JSON"),
])
@pytest.mark.parametrize("step", ["server", "app"])
def test_refuses_a_clone_in_use_and_changes_nothing(kit, trial, step, name, text) -> None:
    _write(trial.root / name, text)
    before = _files(trial.root)
    with pytest.raises(kit.TrialError):
        getattr(trial, step)()
    assert _files(trial.root) == before


def test_remove_keeps_a_configuration_that_is_not_its_own(trial) -> None:
    text = '{"backend": {"mode": "local", "server_url": ""}}'
    _write(trial.config_file, text)
    trial.remove()
    assert trial.config_file.read_text(encoding="utf-8") == text


def test_remove_deletes_its_own_configuration_and_secrets(kit, trial, monkeypatch) -> None:
    _write(trial.config_file, json.dumps(kit.CONFIG))
    trial.create_secrets()
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(trial, "compose", lambda *arguments: calls.append(arguments))
    trial.remove()
    assert calls == [("down", "--volumes", "--rmi", "local")]
    assert _files(trial.root) == {}


def test_secrets_are_new_in_every_clone_and_stay_out_of_git(kit, tmp_path) -> None:
    trials = [kit.Trial(tmp_path / name) for name in ("one", "two")]
    for trial in trials:
        trial.create_secrets()
    values = [
        dict(line.split("=", 1) for line in trial.environment_file.read_text().splitlines())
        for trial in trials
    ]
    for name in ("TRIAL_DATABASE_PASSWORD", "TRIAL_JWT_SECRET", "TRIAL_USER_PASSWORD"):
        assert values[0][name] != values[1][name]
    kept = trials[0].environment_file.read_text()
    trials[0].create_secrets()
    assert trials[0].environment_file.read_text() == kept
    assert trials[0].private.relative_to(trials[0].folder).as_posix() == ".local"
    assert ".local/" in (TRIAL / ".gitignore").read_text().splitlines()
