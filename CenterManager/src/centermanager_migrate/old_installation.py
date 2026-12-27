"""What can be learned about the folder of the old app without changing a byte in it."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from centermanager.core.git_url_safety import validate_repository_url
from centermanager.core.secret_store import unprotect_secret
from centermanager_migrate.load import _sha256

INSTANCE_LOCK = ".centermanager.instance.lock"
_HTTP_SECONDS = 20
_HTTP_LIMIT = 8 * 1024 * 1024
_RECEIPT_CONTEXT = b"CenterManager:independent-cached-main:v1\\0"
# A session in one of these states has not brought its data to GitHub.
_UNFINISHED = {"PREPARING", "OPEN", "PUBLISHING", "POST_PUBLISH_PENDING"}


@dataclass(frozen=True)
class OldInstallation:
    runtime: Path

    @property
    def database(self) -> Path:
        return self.runtime / "Database" / "center.db"

    @property
    def key_bundle(self) -> Path:
        return self.runtime / "Config" / "database_key.dpapi"

    @property
    def repository(self) -> Path:
        return self.runtime / "repository"

    def holds(self, path: Path) -> bool:
        """Whether a path lies in the folder of the app or in its runtime folder."""
        path = path.resolve()
        app = self.runtime.parent
        return path.is_relative_to(self.runtime) or (
            (app / "CenterManager.exe").is_file() and path.is_relative_to(app)
        )


def find_installation(folder: Path) -> Optional[OldInstallation]:
    """Accepts the folder of CenterManager.exe and the runtime folder in it."""
    folder = Path(folder).expanduser().resolve()
    for runtime in (folder / "runtime", folder):
        installation = OldInstallation(runtime)
        if installation.database.is_file():
            return installation
    return None


def is_running(installation: OldInstallation) -> bool:
    """Whether the app is open: it keeps a lock file (QLockFile) while it runs."""
    lock = installation.runtime / INSTANCE_LOCK
    if os.name == "nt":
        # The running app lets nobody else open its file for writing. One that is left
        # over from a crash opens; opening it changes nothing.
        try:
            with open(lock, "r+b"):
                return False
        except FileNotFoundError:
            return False
        except OSError:
            return True
    try:
        os.kill(int(lock.read_text(encoding="utf-8").splitlines()[0]), 0)
    except (OSError, ValueError, IndexError):
        return False
    return True


# --- Is this the newest data? -----------------------------------------------


@dataclass(frozen=True)
class SyncState:
    """None means that it could not be found out."""

    unsynced: Optional[bool]
    behind: Optional[bool]


def _json(path: Path) -> dict[str, Any]:
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return content if isinstance(content, dict) else {}


def _accepted_hash(installation: OldInstallation, key: bytes) -> Optional[str]:
    """The database that the app last compared with GitHub.

    The receipt is that of ``offline_main_receipt.py``. Importing it would load the
    whole app, which needs a release folder around the program.
    """
    runtime = installation.runtime
    receipt = _json(runtime.with_name(runtime.name + ".accepted-main") / "read-cache.json")
    payload = receipt.get("payload")
    if not isinstance(payload, dict):
        return None
    signed = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    mac = hmac.new(key, _RECEIPT_CONTEXT + signed, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(str(receipt.get("mac", "")).encode(), mac.encode()):
        return None
    return payload.get("runtime_db_sha256")


def _has_unsynced_changes(
    installation: OldInstallation, key: bytes, database_sha256: str, pending_log: bool
) -> Optional[bool]:
    if pending_log:  # the app was ended while it worked
        return True
    if database_sha256 == _accepted_hash(installation, key):
        return False
    runtime = installation.runtime
    journal = _json(runtime.with_name(runtime.name + ".write-recovery") / "journal.json")
    status = journal.get("status")
    if status in _UNFINISHED or journal.get("mutation_authority_lost"):
        return True
    published = journal.get("published_runtime_sha256") if status in {"CLEAN", "PUBLISHED"} else None
    repository_database = installation.repository / "database" / "center.db"
    repository_hash = _sha256(repository_database) if repository_database.is_file() else None
    if database_sha256 in {published, repository_hash}:
        return False
    return None if repository_hash is None else True


def _local_commit(repository: Path) -> Optional[str]:
    """What HEAD names, read from the files, because Git may write even for a query."""
    git = repository / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: "):
            name = head.removeprefix("ref: ")
            if (git / name).is_file():
                head = (git / name).read_text(encoding="utf-8").strip()
            else:
                packed = (git / "packed-refs").read_text(encoding="utf-8")
                head = next(
                    line.split()[0] for line in packed.splitlines() if line.endswith(f" {name}")
                )
    except (OSError, ValueError, StopIteration):
        return None
    return head if re.fullmatch("[0-9a-f]{40}", head) else None


def _remote_commit(installation: OldInstallation) -> Optional[str]:
    """Ask GitHub as ``git ls-remote`` does. The token goes to this address only."""
    section = _json(installation.runtime / "Config" / "config.json").get("git")
    try:
        url = validate_repository_url(section["repository_url"])
        branch = str(section.get("branch") or "main")
        login = f"{section['username']}:{unprotect_secret(section['token_secret'])}"
        request = urllib.request.Request(
            f"{url.rstrip('/')}/info/refs?service=git-upload-pack",
            headers={"User-Agent": "git/2 (CenterManager)"},
        )
        # Not repeated to another address when the answer is a redirection.
        request.add_unredirected_header(
            "Authorization", "Basic " + base64.b64encode(login.encode("utf-8")).decode("ascii")
        )
        with urllib.request.urlopen(request, timeout=_HTTP_SECONDS) as answer:
            content = answer.read(_HTTP_LIMIT)
    except Exception:  # noqa: BLE001 - whatever it was, it could not be found out
        return None
    found = re.search(rb"([0-9a-f]{40}) refs/heads/" + re.escape(branch.encode()) + rb"[\n\0]", content)
    return found.group(1).decode("ascii") if found else None


def read_sync_state(
    installation: OldInstallation, key: bytes, *, database_sha256: str, pending_log: bool,
    remote_commit: Callable[[OldInstallation], Optional[str]] = _remote_commit,
) -> SyncState:
    local = _local_commit(installation.repository)
    remote = remote_commit(installation) if local else None
    return SyncState(
        unsynced=_has_unsynced_changes(installation, key, database_sha256, pending_log),
        behind=None if remote is None else remote != local,
    )
