# -*- coding: utf-8 -*-
"""Regression: a failed advisory base capture must not block student reports.

Incident 2026-11-15: ``shutil.copytree`` failed with WinError 3 on a deep
attachment while preserving the base capture. ``begin()`` left the journal in
PREPARING, so every later report raised ``RecoveryRequired`` ("The student
report could not be generated.") until the application was restarted.

Synthetic local files only: no production database, Git remote or lease.
"""
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from centermanager.platform.write_recovery import (
    RecoveryRequired,
    WriteRecoveryJournal,
    _capture_hashes,
    _extended_path,
    _hash,
)

OID = "a" * 40


def _journal(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    (runtime / "Database").mkdir(parents=True)
    paths = SimpleNamespace(runtime_root=runtime, database_dir=runtime / "Database")
    journal = WriteRecoveryJournal(paths)
    monkeypatch.setattr(journal, "_git", lambda *args: OID)
    monkeypatch.setattr(journal, "_repository_id", lambda: "synthetic-git-identity")
    monkeypatch.setattr(journal, "prune_captures", lambda *args: 0)
    return journal


def _fail_preserve(*args):
    raise shutil.Error([("source.pdf", "capture.pdf",
                         "[WinError 3] The system cannot find the path specified")])


def test_failed_advisory_base_capture_does_not_strand_preparing(tmp_path, monkeypatch):
    journal = _journal(tmp_path, monkeypatch)
    monkeypatch.setattr(journal, "preserve", _fail_preserve)

    # The caller still receives the original failure and logs it loudly.
    with pytest.raises(shutil.Error):
        journal.begin("edit-1", OID, {}, advisory=True)

    document = journal.inspect()
    assert document["status"] == "OPEN"
    assert document["session_id"] == "edit-1"
    assert document["base_capture"] == "UNAVAILABLE"
    assert "last_capture" not in document
    # The exact call that raised RecoveryRequired in the incident.
    assert journal.begin_report_artifact_update() is None


def test_failed_strict_base_capture_still_fails_closed(tmp_path, monkeypatch):
    journal = _journal(tmp_path, monkeypatch)
    monkeypatch.setattr(journal, "assert_replaceable", lambda **kwargs: None)
    monkeypatch.setattr(journal, "preserve", _fail_preserve)

    with pytest.raises(shutil.Error):
        journal.begin("edit-1", OID, {})

    assert journal.inspect()["status"] == "PREPARING"
    with pytest.raises(RecoveryRequired):
        journal.begin_report_artifact_update()


def test_successful_advisory_begin_is_unchanged(tmp_path, monkeypatch):
    journal = _journal(tmp_path, monkeypatch)
    monkeypatch.setattr(journal, "preserve", lambda *args: "synthetic-capture")

    journal.begin("edit-1", OID, {}, advisory=True)

    document = journal.inspect()
    assert document["status"] == "OPEN"
    assert "base_capture" not in document


def test_failed_capture_then_unreadable_journal_reports_original_error(tmp_path, monkeypatch):
    journal = _journal(tmp_path, monkeypatch)

    def fail_and_corrupt(*args):
        journal.journal.write_bytes(b"{corrupt")
        _fail_preserve()

    monkeypatch.setattr(journal, "preserve", fail_and_corrupt)

    with pytest.raises(shutil.Error):
        journal.begin("edit-1", OID, {}, advisory=True)


@pytest.mark.skipif(os.name == "nt", reason="POSIX has no MAX_PATH prefix")
def test_extended_path_is_identity_off_windows(tmp_path):
    assert _extended_path(tmp_path / "a" / "b.pdf") == tmp_path / "a" / "b.pdf"


@pytest.mark.skipif(os.name != "nt", reason="Windows MAX_PATH behaviour")
def test_extended_path_prefixes_windows_paths():
    assert str(_extended_path(Path(r"C:\runtime\a.pdf"))) == "\\\\?\\C:\\runtime\\a.pdf"
    assert str(_extended_path(Path(r"\\server\share\a.pdf"))) == "\\\\?\\UNC\\server\\share\\a.pdf"
    assert str(_extended_path(Path("\\\\?\\C:\\runtime\\a.pdf"))) == "\\\\?\\C:\\runtime\\a.pdf"


@pytest.mark.skipif(os.name != "nt", reason="Windows MAX_PATH behaviour")
def test_capture_tree_longer_than_max_path_is_copied_and_hashed(tmp_path):
    """Workspace path fits MAX_PATH; the mirrored capture path does not."""
    source = tmp_path / "ws"
    name = "Bai 01 - Lam quen thiet bi dien co ban va an toan dien.pdf"
    folder = source
    # Grow the workspace path to just under the limit.
    while len(str(folder / ("d" * 40) / name)) < 250:
        folder = folder / ("d" * 40)
    folder.mkdir(parents=True)
    (folder / name).write_bytes(b"%PDF-long")
    assert len(str(folder / name)) < 260

    capture = tmp_path / "runtime.write-recovery" / "captures" / ("c" * 32) / "legacy-attachments"
    capture.parent.mkdir(parents=True)
    relative = (folder / name).relative_to(source)
    assert len(str(capture / relative)) > 260

    shutil.copytree(source, _extended_path(capture))

    copied = _capture_hashes("legacy-attachments", _extended_path(capture))
    assert copied == _capture_hashes("legacy-attachments", source)
    assert _hash(_extended_path(capture / relative)) == _hash(folder / name)
    shutil.rmtree(_extended_path(capture.parent))
    assert not capture.parent.exists()
