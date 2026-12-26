# -*- coding: utf-8 -*-
"""Release versions and their order, for the app, the server and the release workflow."""

import re

SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)


def semantic_version(value: str) -> tuple[int, int, int, int, tuple]:
    """A key that sorts versions; a release candidate comes before its release."""
    match = SEMVER_RE.fullmatch(value.strip())
    if match is None:
        raise ValueError("Invalid semantic version")
    major, minor, patch = (int(match.group(i)) for i in (1, 2, 3))
    prerelease = match.group(4)
    if prerelease is None:
        return major, minor, patch, 1, ()
    parts = []
    for part in prerelease.split("."):
        if part.isdigit():
            parts.append((0, int(part)))
        else:
            parts.append((1, part))
    return major, minor, patch, 0, tuple(parts)
