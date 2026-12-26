#!/usr/bin/env python3
"""Refuse a release whose VERSION is not newer than every earlier one.

    python scripts/ci/check_release_version.py [TAG_BEING_RELEASED]

Reads the tags of this clone. The server blocks outdated apps by comparing versions
(CM_SERVER_MIN_CLIENT_VERSION), so two releases must never share a version.
Prints the version.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from centermanager.core.semver import semantic_version  # noqa: E402


def check(version: str, tags: list[str], released_tag: str | None = None) -> None:
    """Raise ValueError unless ``version`` can be released."""
    own = semantic_version(version)
    if released_tag is not None and released_tag != f"v{version}":
        raise ValueError(f"The tag {released_tag} does not match VERSION {version}.")
    for tag in tags:
        if tag == released_tag or not tag.startswith("v"):
            continue
        try:
            earlier = semantic_version(tag[1:])
        except ValueError:
            continue  # not a tag of a release
        if earlier >= own:
            raise ValueError(f"VERSION {version} is not newer than the release {tag}. Raise VERSION.")


def main(arguments: list[str]) -> int:
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    tags = subprocess.run(
        ["git", "tag", "--list"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout.split()
    try:
        check(version, tags, arguments[0] if arguments else None)
    except ValueError as error:
        print(f"RELEASE BLOCKED: {error}", file=sys.stderr)
        return 1
    print(version)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
