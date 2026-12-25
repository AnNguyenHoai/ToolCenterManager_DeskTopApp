"""The credential store of one operating system account, shared by its processes."""

from __future__ import annotations

import json
import os
from pathlib import Path

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class CredentialFile(KeyringBackend):
    """``keyring`` loads it by name from ``PYTHON_KEYRING_BACKEND``."""

    priority = 1

    @property
    def _path(self) -> Path:
        return Path(os.environ["TEST_CREDENTIAL_FILE"])

    def _read(self) -> dict[str, str]:
        return json.loads(self._path.read_text())

    def get_password(self, service, username):
        return self._read().get(f"{service}/{username}")

    def set_password(self, service, username, password) -> None:
        self._path.write_text(json.dumps({**self._read(), f"{service}/{username}": password}))

    def delete_password(self, service, username) -> None:
        values = self._read()
        if values.pop(f"{service}/{username}", None) is None:
            raise PasswordDeleteError(username)
        self._path.write_text(json.dumps(values))
