"""Copy the attached files of old computers to the server, and check them.

``load`` moves the rows, this command the files they name. It goes through the rows
of the target database and looks for each file in one or more copied ``runtime``
folders, because documents of students and teachers were never synchronized between
the computers. The sources are only read.

A file is stored where ``resolve_stored_path`` makes the server look for it. Reports
and messages name records by kind and id only, never a person, a file or a path.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import stat
import sys
import time
import unicodedata
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Optional

from sqlalchemy import select

from centermanager.core.paths import get_paths
from centermanager.core.stored_files import (
    MIN_FREE_BYTES,
    UNFINISHED_PREFIX,
    is_upload_path,
    path_below_folder,
    resolve_stored_path,
    store_stream,
    stream_sha256,
)
from centermanager.models import Attachment, Document, EmployeeDocument, Student, TeacherDocument
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager_migrate.load import (
    MigrationLoadError,
    _server_head,
    _target_engine,
    _target_url,
    _verify_target_schema,
    prepare_load_report_directory,
)
from centermanager_migrate.preflight import MigrationArgumentParser, validate_report_directory

# The folder the server reads, inside CM_SERVER_FILES_DIR.
TARGET_FOLDER = "Attachment"
LEFTOVER_SECONDS = 24 * 3600

# What a run finds out about one record.
PRESENT = "PRESENT"
TO_COPY = "TO_COPY"
COPIED = "COPIED"
MISSING = "MISSING"  # in no source and not on the server
WRONG_SHA = "WRONG_SHA"  # a voucher whose content is not what was saved
CONFLICT = "CONFLICT"  # different contents for one record; a person has to choose
LINK_OUTSIDE = "LINK_OUTSIDE"  # a link in a source leads out of it
INVALID_PATH = "INVALID_PATH"  # the path of the record leads out of the target
NAME_TOO_LONG = "NAME_TOO_LONG"  # the disk of the server cannot hold this name
UNREADABLE = "UNREADABLE"
NOT_COPIED = "NOT_COPIED"  # writing failed, or the source changed meanwhile
STATES = (
    PRESENT, TO_COPY, COPIED, MISSING, WRONG_SHA, CONFLICT, LINK_OUTSIDE, INVALID_PATH,
    NAME_TOO_LONG, UNREADABLE, NOT_COPIED,
)
_NO_SPACE = (errno.ENOSPC, errno.EDQUOT)


class MigrationFilesError(MigrationLoadError):
    """Safe-to-display error; never includes a path or a file name."""


# --- Records ----------------------------------------------------------------


@dataclass(frozen=True)
class FileRecord:
    """A row of the target database that names a file."""

    kind: str
    id: int
    stored: str
    sha256: Optional[str] = None
    # A removed voucher: the app no longer shows it, but its file is kept (D-009).
    hidden: bool = False


def file_records(connection) -> list[FileRecord]:
    """Every row with a file, also of archived people, who can be restored."""
    records = [
        FileRecord(
            f"{row.entity_type.lower()}_voucher", row.id, row.stored_path,
            row.sha256.lower(), row.deleted_at is not None,
        )
        for row in connection.execute(select(
            FinanceAttachment.id, FinanceAttachment.entity_type, FinanceAttachment.stored_path,
            FinanceAttachment.sha256, FinanceAttachment.deleted_at,
        ))
    ]
    for kind, key, path in (
        ("student_document", Document.id, Document.file_path),
        ("student_photo", Student.id, Student.profile_image_path),
        ("teacher_document", TeacherDocument.id, TeacherDocument.file_path),
        ("employee_document", EmployeeDocument.id, EmployeeDocument.relative_path),
        # No screen has ever filled this table, but ``load`` copies its rows.
        ("attachment", Attachment.id, Attachment.relative_path),
    ):
        records.extend(
            FileRecord(kind, row.id, row.path)
            for row in connection.execute(select(key.label("id"), path.label("path")))
            # A student without a photo has no path; a document always needs one.
            if row.path or (row.path is not None and kind != "student_photo")
        )
    return sorted(records, key=lambda record: (record.kind, record.id))


# --- Reading ----------------------------------------------------------------


def _open_untouched(path: Path) -> BinaryIO:
    """Open for reading and, where the system allows it, keep the access time too."""
    def opener(name, flags):
        try:
            return os.open(name, flags | getattr(os, "O_NOATIME", 0))
        except PermissionError:  # only the owner of a file may ask for it
            return os.open(name, flags)
    return open(path, "rb", opener=opener)


@dataclass(frozen=True)
class _Version:
    """One content found for a record."""

    where: str
    path: Path
    sha256: str
    size: int
    modified: float


class _Reader:
    """Hashes each file once, although several rows can name it."""

    def __init__(self) -> None:
        self._versions: dict[Path, _Version] = {}

    def read(self, where: str, path: Path) -> _Version:
        if path not in self._versions:
            with _open_untouched(path) as stream:
                digest = stream_sha256(stream)
                status = os.fstat(stream.fileno())
            self._versions[path] = _Version(
                where, path, digest, status.st_size, status.st_mtime
            )
        return self._versions[path]


class _CheckedStream:
    """A source file that fails at its end if it is not what was hashed before.

    ``store_stream`` gives a file its name only after reading it to the end, so a
    file that changed, or a disk that reads differently, never gets that far.
    """

    def __init__(self, stream: BinaryIO, expected: str) -> None:
        self._stream, self._expected, self._digest = stream, expected, hashlib.sha256()

    def read(self, size: int) -> bytes:
        block = self._stream.read(size)
        self._digest.update(block)
        if not block and self._digest.hexdigest() != self._expected:
            raise OSError(errno.EIO, "The source changed while it was copied.")
        return block


def _files_below(folder: Path) -> Iterator[Path]:
    """Every file and link; links to folders are not followed."""
    def fail(error: OSError) -> None:
        raise error
    for parent, _folders, names in os.walk(folder, onerror=fail):
        for name in names:
            yield Path(parent, name)


def _is_attachment_folder(name: str) -> bool:
    # What the server's rule removes from the front of a stored path.
    return not path_below_folder(name).parts


def _spelling(name: str) -> str:
    """Equal for names that differ in case or in how Unicode composes an accent."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).lower())


class _Source:
    """One copied ``runtime`` folder."""

    def __init__(self, number: int, folder: Path) -> None:
        self.name = f"source {number}"
        self.used: set[Path] = set()
        self._listings: dict[Path, dict[str, list[str]]] = {}
        try:
            self.roots = [
                root
                for parent in (folder, *self._folders(folder, "repository"))
                for root in sorted(parent.iterdir())
                if _is_attachment_folder(root.name) and root.is_dir()
            ]
        except OSError:
            raise MigrationFilesError(f"The folder of {self.name} cannot be read.") from None
        if not self.roots:
            raise MigrationFilesError(
                f"The folder of {self.name} has no Attachment folder; "
                "give the runtime folder that contains it."
            )
        if any(not root.resolve().is_relative_to(folder) for root in self.roots):
            raise MigrationFilesError(f"The Attachment folder of {self.name} is a link to outside.")

    @staticmethod
    def _folders(parent: Path, name: str) -> list[Path]:
        return [item for item in parent.iterdir() if item.name.lower() == name and item.is_dir()]

    def find(self, stored: str) -> list[Path]:
        """The files a stored path can mean; ValueError if a link leads outside.

        A name that is exactly right, as the server would find it, goes before one
        that is only spelled differently.
        """
        found = []
        for root in self.roots:
            exact = resolve_stored_path(root, stored)
            if exact.is_file():
                found.append(exact)
                continue
            for path in self._spelled_differently(root, path_below_folder(stored).parts):
                resolve_stored_path(root, f"{TARGET_FOLDER}/{path.relative_to(root).as_posix()}")
                found.append(path)
        self.used.update(path.resolve() for path in found)
        return found

    def _spelled_differently(self, folder: Path, parts: Sequence[str]) -> Iterator[Path]:
        if folder not in self._listings:
            listing: dict[str, list[str]] = {}
            for name in sorted(os.listdir(folder)):
                listing.setdefault(_spelling(name), []).append(name)
            self._listings[folder] = listing
        for name in self._listings[folder].get(_spelling(parts[0]), ()):
            path = folder / name
            if len(parts) > 1 and path.is_dir():
                yield from self._spelled_differently(path, parts[1:])
            elif len(parts) == 1 and path.is_file():
                yield path

    def without_record(self) -> dict[str, int]:
        try:
            sizes = [
                path.lstat().st_size
                for root in self.roots for path in _files_below(root)
                if path.resolve() not in self.used
            ]
        except OSError:
            raise MigrationFilesError(f"The folder of {self.name} cannot be read.") from None
        return {"files": len(sizes), "bytes": sum(sizes)}


# --- Judging each record ----------------------------------------------------


@dataclass
class _Finding:
    record: FileRecord
    state: str
    target: Optional[Path] = None
    source: Optional[_Version] = None  # what to copy
    versions: list[_Version] = field(default_factory=list)

    def as_problem(self) -> dict[str, Any]:
        problem = {"kind": self.record.kind, "id": self.record.id, "problem": self.state}
        if self.state == CONFLICT:
            # Without names, but enough to see which computer has the newer file.
            contents = list(dict.fromkeys(item.sha256 for item in self.versions))
            problem["versions"] = [
                {
                    "found_in": item.where,
                    "content": contents.index(item.sha256) + 1,
                    "bytes": item.size,
                    "modified": datetime.fromtimestamp(item.modified, timezone.utc)
                    .isoformat(timespec="seconds"),
                }
                for item in self.versions
            ]
        return problem


def _judge(
    record: FileRecord, root: Path, sources: Sequence[_Source], reader: _Reader
) -> _Finding:
    try:
        target = resolve_stored_path(root, record.stored)
    except ValueError:
        return _Finding(record, INVALID_PATH)
    except (OSError, RuntimeError):  # RuntimeError: a loop of links
        return _Finding(record, UNREADABLE)
    versions: list[_Version] = []
    try:
        there = target.is_file()
        if there:
            versions.append(reader.read("server", target))
    except OSError as exc:
        too_long = exc.errno == errno.ENAMETOOLONG
        return _Finding(record, NAME_TOO_LONG if too_long else UNREADABLE)
    trouble = None
    for source in sources:
        try:
            versions.extend(reader.read(source.name, path) for path in source.find(record.stored))
        except ValueError:
            trouble = trouble or LINK_OUTSIDE
        except (OSError, RuntimeError):
            trouble = trouble or UNREADABLE
    if record.sha256 is not None:
        # The database says which content is right, so wrong ones do not matter then.
        right = [item for item in versions if item.sha256 == record.sha256]
        wrong, versions = len(right) < len(versions), right
        trouble = None if right else WRONG_SHA if wrong else trouble
        there = bool(right) and right[0].where == "server"
    if trouble is not None:
        state = trouble
    elif not versions:
        state = MISSING
    elif len({item.sha256 for item in versions}) > 1:
        state = CONFLICT
    else:
        state = PRESENT if there else TO_COPY
    return _Finding(
        record, state, target, versions[0] if state == TO_COPY else None, versions
    )


def check_files(connection, files_dir: Path) -> list[_Finding]:
    """For each record the app shows, whether the server can read its file."""
    root, reader = files_dir / TARGET_FOLDER, _Reader()
    return [
        _judge(record, root, (), reader)
        for record in file_records(connection) if not record.hidden
    ]


# --- Copying ----------------------------------------------------------------


def _copy(findings: Sequence[_Finding], report: dict[str, Any]) -> None:
    """Copy each file once; findings of one path share its outcome."""
    by_target: dict[Path, list[_Finding]] = {}
    for finding in findings:
        by_target.setdefault(finding.target, []).append(finding)
    for target, same in by_target.items():
        version = same[0].source
        try:
            with _open_untouched(version.path) as stream:
                store_stream(_CheckedStream(stream, version.sha256), target)
        except OSError as exc:
            if exc.errno in _NO_SPACE:
                raise MigrationFilesError(
                    "The disk of the target is full. The files copied so far are complete; "
                    "free some space and run the command again."
                ) from None
            state = NOT_COPIED
        else:
            state = COPIED
            report["copied"]["files"] += 1
            report["copied"]["bytes"] += version.size
        for finding in same:
            finding.state = state


# --- Files of the target without a record -----------------------------------


@dataclass
class _Leftovers:
    """Files on the server that no row names."""

    unfinished: list[int] = field(default_factory=list)  # sizes
    uploads: list[int] = field(default_factory=list)
    others: list[int] = field(default_factory=list)
    removable: list[Path] = field(default_factory=list)


def _is_old_file(path: Path) -> bool:
    status = path.lstat()
    return stat.S_ISREG(status.st_mode) and status.st_mtime < time.time() - LEFTOVER_SECONDS


def _leftovers(root: Path, records: Sequence[FileRecord]) -> _Leftovers:
    """``records`` must have been read before: a row that is newer has a young file."""
    known = set()
    for record in records:
        try:
            known.add(resolve_stored_path(root, record.stored).resolve())
        except (OSError, RuntimeError, ValueError):
            pass
    found = _Leftovers()
    folder = root.resolve()
    if not folder.is_dir():
        return found
    try:
        for path in _files_below(folder):
            if path in known:
                continue
            uploaded = is_upload_path(f"{TARGET_FOLDER}/{path.relative_to(folder).as_posix()}")
            unfinished = path.name.startswith(UNFINISHED_PREFIX)
            group = (
                found.unfinished if unfinished else found.uploads if uploaded else found.others
            )
            try:
                group.append(path.lstat().st_size)
                # Nothing outside Uploads/ is ever removed: vouchers and old files stay.
                if uploaded and _is_old_file(path):
                    found.removable.append(path)
            except FileNotFoundError:
                pass  # the server finished or deleted it meanwhile
    except OSError:
        raise MigrationFilesError("The target folder cannot be read completely.") from None
    return found


def _belong_together(findings: Sequence[_Finding]) -> bool:
    """Whether the database really is the one whose uploads are in this folder.

    With the wrong database every upload would look like a leftover.
    """
    uploads = [item for item in findings if is_upload_path(item.record.stored)]
    return bool(uploads) and all(item.state == PRESENT for item in uploads)


def _remove(paths: Sequence[Path]) -> int:
    removed = 0
    for path in paths:
        try:
            # Asked again: a repeated upload may have just written this file.
            if _is_old_file(path):
                path.unlink()
                removed += 1
        except OSError:
            pass
    return removed


# --- Orchestration ----------------------------------------------------------


def _is_inside(path: Path, folder: Path) -> bool:
    return path == folder or path.is_relative_to(folder)


def _checked_folders(
    sources: Sequence[Path], files_dir: Path, report_dir: Path, *, check: bool
) -> tuple[list[Path], Path]:
    """The folders as real paths, once it is certain that none is inside another."""
    target = Path(files_dir).expanduser().resolve()
    if not target.is_dir():
        raise MigrationFilesError("The target is not a folder; give the one of CM_SERVER_FILES_DIR.")
    named = {"the target": target}
    for number, source in enumerate(sources, 1):
        folder = Path(source).expanduser().resolve()
        if not folder.is_dir():
            raise MigrationFilesError(f"The folder of source {number} does not exist.")
        named[f"source {number}"] = folder
    report = validate_report_directory(report_dir)
    runtime = get_paths().runtime_root.resolve()
    for name, folder in named.items():
        if _is_inside(folder, runtime):
            raise MigrationFilesError(f"The folder of {name} is the runtime of this application.")
        if _is_inside(report, folder):
            raise MigrationFilesError(f"The report directory is inside {name}.")
        for other, second in named.items():
            if name != other and _is_inside(folder, second):
                raise MigrationFilesError(f"The folder of {name} is the same as, or inside, {other}.")
    if not check and hasattr(os, "geteuid"):
        # New files can be read by their owner only.
        root = target / TARGET_FOLDER
        if (root if root.is_dir() else target).stat().st_uid != os.geteuid():
            raise MigrationFilesError(
                "The target belongs to another user, so the server could not read the new "
                "files. Run the command as the user who owns the target folder."
            )
    return [folder for name, folder in named.items() if name != "the target"], target


def _read_records(target_url_env: str) -> list[FileRecord]:
    from centermanager_migrate.reconcile import _target_snapshot  # it builds on this module

    url, expected_head = _target_url(target_url_env), _server_head()
    engine = _target_engine(url)
    try:
        with _target_snapshot(engine) as connection:
            _verify_target_schema(connection, expected_head)
            return file_records(connection)
    except MigrationLoadError:
        raise
    except Exception as exc:
        # Driver errors can include the URL or row values.
        raise MigrationFilesError(
            f"The target database could not be read ({type(exc).__name__})."
        ) from None
    finally:
        engine.dispose()


def migrate_files(
    sources: Sequence[Path],
    files_dir: Path,
    report_dir: Path,
    *,
    target_url_env: str = "CM_MIGRATE_TARGET_URL",
    check: bool = False,
    remove_leftovers: bool = False,
) -> dict[str, Any]:
    """Copy what is missing on the server and describe the result."""
    folders, target = _checked_folders(sources, files_dir, report_dir, check=check)
    opened = [_Source(number, folder) for number, folder in enumerate(folders, 1)]
    records = _read_records(target_url_env)
    root = target / TARGET_FOLDER

    reader = _Reader()
    findings = [_judge(record, root, opened, reader) for record in records]
    to_copy = [item for item in findings if item.state == TO_COPY]
    needed = sum({item.target: item.source.size for item in to_copy}.values())
    free = shutil.disk_usage(target).free
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "schema": "centermanager-migration-files/v1",
        "mode": "CHECK" if check else "COPY",
        "copied": {"files": 0, "bytes": 0},
        "space": {
            "to_copy_bytes": needed, "free_bytes": free, "reserve_bytes": MIN_FREE_BYTES,
            "enough": not needed or free >= needed + MIN_FREE_BYTES,
        },
        "sources_without_record": {item.name: item.without_record() for item in opened},
    }
    if to_copy and not check and report["space"]["enough"]:
        print(f"Copying files for {len(to_copy)} record(s), {needed} bytes ...", flush=True)
        root.mkdir(exist_ok=True)
        _copy(to_copy, report)

    leftovers = _leftovers(root, records)
    report["target_without_record"] = {
        name: {"files": len(sizes), "bytes": sum(sizes)}
        for name, sizes in (
            ("unfinished", leftovers.unfinished),
            ("uploads", leftovers.uploads),
            ("others", leftovers.others),
        )
    }
    report["leftovers"] = {"removable": len(leftovers.removable), "removed": 0, "refused": False}
    print(f"Leftover files that can be removed: {len(leftovers.removable)}", flush=True)
    if remove_leftovers and not check and leftovers.removable:
        if _belong_together(findings):
            report["leftovers"]["removed"] = _remove(leftovers.removable)
        else:
            report["leftovers"]["refused"] = True

    counts = {kind: Counter() for kind in sorted({record.kind for record in records})}
    for item in findings:
        counts[item.record.kind][item.state] += 1
        counts[item.record.kind]["records"] += 1
    report["records"] = {
        kind: {name: count[name] for name in ("records", *STATES)}
        for kind, count in counts.items()
    }
    problems = [
        item for item in findings if item.state not in (PRESENT, COPIED, TO_COPY)
    ]
    report["problems"] = [item.as_problem() for item in problems if not item.record.hidden]
    report["removed_voucher_problems"] = [
        item.as_problem() for item in problems if item.record.hidden
    ]
    if not report["space"]["enough"]:
        report["status"] = "NOT_ENOUGH_SPACE"
    elif report["problems"]:
        report["status"] = "INCOMPLETE"
    elif any(item.state == TO_COPY for item in findings):
        report["status"] = "READY_TO_COPY"
    else:
        report["status"] = "COMPLETE"
    return report


def write_files_report(report: dict[str, Any], report_dir: Path) -> tuple[Path, Path]:
    target = validate_report_directory(report_dir)
    json_path, markdown_path = target / "files-report.json", target / "files-report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    space, leftovers = report["space"], report["leftovers"]
    states = [
        name for name in STATES if any(count[name] for count in report["records"].values())
    ]
    lines = [
        "# Attached files",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Mode: {report['mode']}",
        f"- Status: **{report['status']}**",
        f"- Copied: {report['copied']['files']} file(s), {report['copied']['bytes']} bytes",
        f"- To copy at the start: {space['to_copy_bytes']} bytes; free: {space['free_bytes']} "
        f"bytes, of which {space['reserve_bytes']} stay free",
        "",
        "## Records",
        "",
        "| " + " | ".join(("Kind", "Records", *states)) + " |",
        "|---|" + "---:|" * (len(states) + 1),
        *(
            "| " + " | ".join((kind, *(str(count[name]) for name in ("records", *states)))) + " |"
            for kind, count in report["records"].items()
        ),
        "",
        "## Files without a record",
        "",
        *(
            f"- {name}: {item['files']} file(s), {item['bytes']} bytes"
            for name, item in (
                *report["sources_without_record"].items(),
                *((f"server, {key}", item) for key, item in report["target_without_record"].items()),
            )
        ),
        f"- Leftovers that can be removed: {leftovers['removable']}; "
        f"removed: {leftovers['removed']}" + ("; REFUSED" if leftovers["refused"] else ""),
    ]
    for title, key in (
        ("Problems", "problems"),
        ("Vouchers removed in the app (no effect on the status)", "removed_voucher_problems"),
    ):
        lines.extend(["", f"## {title}", ""])
        lines.extend(
            f"- `{json.dumps(item, ensure_ascii=False)}`" for item in report[key]
        )
        if not report[key]:
            lines.append("None.")
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, markdown_path


def _exit_code(report: dict[str, Any], *, written: bool) -> int:
    if report["status"] == "NOT_ENOUGH_SPACE":
        print("Not enough free space on the target; nothing was copied.", file=sys.stderr)
        return 1
    if report["leftovers"]["refused"]:
        print(
            "No leftover was removed: the uploads in the database are not all in this folder, "
            "so the two may not belong together.",
            file=sys.stderr,
        )
        return 2
    if report["status"] != "COMPLETE":
        return 2
    return 0 if written else 3


def files_main(argv: list[str] | None = None) -> int:
    parser = MigrationArgumentParser(prog="python -m centermanager_migrate files")
    parser.add_argument(
        "--source", action="extend", nargs="+", type=Path, default=[], metavar="RUNTIME",
        help="copied runtime folder of a computer; several can be given",
    )
    parser.add_argument(
        "--files-dir", required=True, type=Path, help="the folder of CM_SERVER_FILES_DIR"
    )
    parser.add_argument("--target-url-env", default="CM_MIGRATE_TARGET_URL")
    parser.add_argument("--check", action="store_true", help="only report; write no file")
    parser.add_argument(
        "--remove-leftovers", action="store_true",
        help="also delete files under Uploads/ that no record names and that are older than 24 hours",
    )
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args(argv)
    if not (args.source or args.check or args.remove_leftovers):
        parser.error("--source is required unless --check or --remove-leftovers is given")
    try:
        # The folders are judged first: preparing the report writes to its folder.
        _checked_folders(args.source, args.files_dir, args.report, check=args.check)
        try:
            report_dir = prepare_load_report_directory(args.report)
        except Exception:
            raise MigrationFilesError("Report directory is invalid or not writable.") from None
        report = migrate_files(
            args.source, args.files_dir, report_dir, target_url_env=args.target_url_env,
            check=args.check, remove_leftovers=args.remove_leftovers,
        )
    except KeyboardInterrupt:
        print("Interrupted. Every copied file is complete; run the command again.", file=sys.stderr)
        return 1
    except Exception as exc:
        message = (
            str(exc) if isinstance(exc, MigrationLoadError)
            else f"The files could not be processed ({type(exc).__name__})."
        )
        print(message, file=sys.stderr)
        return 1
    try:
        paths = write_files_report(report, report_dir)
    except Exception:
        paths = None
        print("Writing the report failed.", file=sys.stderr)
    print(
        f"Files {report['status']}: {report['copied']['files']} copied, "
        f"{len(report['problems'])} problem(s), {report['leftovers']['removed']} leftover(s) removed"
    )
    for path in paths or ():
        print(f"Report: {path}")
    return _exit_code(report, written=paths is not None)
