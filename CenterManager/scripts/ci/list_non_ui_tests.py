"""Print the deterministic list of pytest files that do not require Qt/UI."""
from __future__ import annotations

from pathlib import Path
import sys

EXCLUDED_MARKERS = ("PySide6", "centermanager.ui", "qtbot", "qapp")
DEFAULT_TESTS_DIR = Path("tests")


def list_non_ui_tests(tests_dir: Path = DEFAULT_TESTS_DIR) -> list[str]:
    """Return sorted test-file paths, excluding files containing UI markers."""
    candidates = Path(tests_dir).glob("test_*.py")
    selected: list[str] = []
    for path in candidates:
        source = path.read_text(encoding="utf-8", errors="replace")
        if not any(marker in source for marker in EXCLUDED_MARKERS):
            selected.append(path.as_posix())
    return sorted(selected)


def main() -> int:
    for path in list_non_ui_tests():
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
