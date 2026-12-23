"""CLI entry point: ``python -m centermanager_migrate <command>``.

Exit codes:

====  ==========================  ==============================  ===========================
Code  preflight                   load                            reconcile
====  ==========================  ==============================  ===========================
0     source is clean             loaded and reconciled           both sides match
1     could not run               nothing was loaded              could not run
2     blocking issues in source   LOADED, but reconciliation      mismatches found; do not
                                  found mismatches; do not use    use the target
                                  the target
3     (not used)                  LOADED, but a report could not  both sides match, but the
                                  be written; see stderr for      report could not be written
                                  whether reconciliation ran
4     (not used)                  LOADED, but reconciliation did  (not used)
                                  not complete; target unverified
====  ==========================  ==============================  ===========================

Invalid command-line arguments exit 1, not argparse's usual 2.
"""
from __future__ import annotations

import sys

from .preflight import main as preflight_main


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "load":
        from .load import load_main
        raise SystemExit(load_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "reconcile":
        from .reconcile import reconcile_main
        raise SystemExit(reconcile_main(sys.argv[2:]))
    raise SystemExit(preflight_main())
