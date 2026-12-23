"""CLI entry point for source preflight and atomic PostgreSQL load."""
from __future__ import annotations

import sys

from .preflight import main as preflight_main


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "load":
        from .load import load_main
        raise SystemExit(load_main(sys.argv[2:]))
    raise SystemExit(preflight_main())
