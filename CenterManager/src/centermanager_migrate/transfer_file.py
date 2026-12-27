"""The encrypted file that carries the data of the old app to the server (AD-12).

Layout: one line that names the format, one line of JSON, then a SQLCipher database
whose key is derived from the transfer password. The JSON says how long the database is
and what its hash is, so a file that was copied badly is told from a wrong password. It
holds nothing about the center.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

SUFFIX = ".cmdata"
_MAGIC = b"CenterManager transfer 1\n"
_HEADER_LIMIT = 4096
_BLOCK = 1024 * 1024
_DAMAGED = "File chuyển dữ liệu bị hỏng hoặc chép chưa hết. Hãy chép lại từ bản gốc."

# As the key of the backups: none of these look alike. 20 of 32 make 100 bits.
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_PASSWORD_LENGTH = 20


class TransferFileError(ValueError):
    """The file cannot be used; safe to display."""


@dataclass(frozen=True)
class TransferHeader:
    size: int
    sha256: str
    salt: bytes
    revision: str
    created_at: str


def new_password() -> str:
    password = "".join(secrets.choice(_ALPHABET) for _ in range(_PASSWORD_LENGTH))
    return "-".join(re.findall("....", password))


def new_salt() -> bytes:
    return secrets.token_bytes(16)


def derive_key(password: str, salt: bytes) -> bytes:
    """The database key; spaces, hyphens and lower case in the password do not matter."""
    typed = re.sub(r"[\s-]", "", password).upper()
    return hashlib.scrypt(typed.encode("utf-8"), salt=salt, n=2**15, r=8, p=1, maxmem=2**26, dklen=32)


def _blocks(stream: BinaryIO) -> Iterator[bytes]:
    return iter(lambda: stream.read(_BLOCK), b"")


def pack(database: Path, target: Path, *, salt: bytes, revision: str, created_at: str) -> None:
    """Write the file; it gets its name only when it is complete on the disk."""
    digest = hashlib.sha256()
    with open(database, "rb") as source:
        for block in _blocks(source):
            digest.update(block)
    header = {
        "bytes": database.stat().st_size, "sha256": digest.hexdigest(),
        "salt": base64.b64encode(salt).decode("ascii"),
        "revision": revision, "created_at": created_at,
    }
    partial = target.with_name(f"{target.name}.partial")
    try:
        with open(database, "rb") as source, open(partial, "wb") as output:
            output.write(_MAGIC + json.dumps(header).encode("ascii") + b"\n")
            for block in _blocks(source):
                output.write(block)
            output.flush()
            os.fsync(output.fileno())
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def _read_header(stream: BinaryIO) -> TransferHeader:
    if stream.read(len(_MAGIC)) != _MAGIC:
        raise TransferFileError("Đây không phải file chuyển dữ liệu của CenterManager.")
    try:
        header = json.loads(stream.readline(_HEADER_LIMIT))
        return TransferHeader(
            size=int(header["bytes"]), sha256=str(header["sha256"]),
            salt=base64.b64decode(header["salt"], validate=True),
            revision=str(header["revision"]), created_at=str(header["created_at"]),
        )
    except (KeyError, TypeError, ValueError):
        raise TransferFileError(_DAMAGED) from None


def read_header(source: Path) -> TransferHeader:
    with open(source, "rb") as stream:
        return _read_header(stream)


def unpack(source: Path, database: Path) -> TransferHeader:
    """Take the still encrypted database out, if it is complete and unchanged."""
    digest, size = hashlib.sha256(), 0
    with open(source, "rb") as stream:
        header = _read_header(stream)
        try:
            with open(database, "wb") as output:
                for block in _blocks(stream):
                    digest.update(block)
                    size += len(block)
                    output.write(block)
            if (size, digest.hexdigest()) != (header.size, header.sha256):
                raise TransferFileError(_DAMAGED)
        except BaseException:
            database.unlink(missing_ok=True)
            raise
    return header
