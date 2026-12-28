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

``files`` copies the attached files afterwards:

====  =====================================================================
0     every record has its file on the server
1     could not run, was interrupted, or has too little space; what was
      copied is complete, and the command can be run again
2     records without a (right) file, see the report; with ``--check`` also
      when files are still to be copied
3     like 0, but the report could not be written
====  =====================================================================

``import`` does all of it with a transfer file, for ``cm.sh import``; its exit codes are in
``import_data``.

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
    if len(sys.argv) > 1 and sys.argv[1] == "files":
        from .files import files_main
        raise SystemExit(files_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "import":
        from .import_data import import_main
        raise SystemExit(import_main(sys.argv[2:]))
    raise SystemExit(preflight_main())
