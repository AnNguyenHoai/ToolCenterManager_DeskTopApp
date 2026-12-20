"""Print domain-focused non-UI pytest files for TECH-102c PostgreSQL CI."""
from __future__ import annotations

import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from list_non_ui_tests import list_non_ui_tests

DOMAIN_FILE_PATTERN = re.compile(
    r"financ|tuition|enroll|attend|income|expense|settle|wallet|outstanding|"
    r"session_service|class_service|student_service|billable|discount|employee|"
    r"teacher|permission|auth|repositor|architecture",
    re.IGNORECASE,
)


def list_domain_tests(tests_dir: Path = Path("tests")) -> list[str]:
    """Reuse the canonical non-UI filter, then apply the approved domain scope."""
    return [
        path for path in list_non_ui_tests(tests_dir)
        if DOMAIN_FILE_PATTERN.search(Path(path).name)
    ]


def main() -> int:
    for path in list_domain_tests():
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
