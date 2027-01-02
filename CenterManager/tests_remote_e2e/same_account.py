"""One of several windows on the same operating system account, in a process of its own.

Usage: same_account.py SERVER_URL USERNAME PASSWORD STUDENT_ID

Prints ``READY`` and waits for ``work`` or ``close``. ``work`` writes a note and prints
who the server takes this window for, as one JSON object.
"""

from __future__ import annotations

import json
import sys

from desktop_app import DesktopApp

server_url, username, password, student_id = sys.argv[1:5]
REFRESH = "/api/v1/auth/refresh"


def use(app: DesktopApp) -> None:
    tokens = set()
    while True:
        print("READY", flush=True)
        if sys.stdin.readline().strip() != "work":
            break
        backend = app.window._backend
        with app.calls_of_the_test():
            app.window._student_note_service.create_note(
                int(student_id), "General", f"Written by {username}"
            )
            user = backend.fetch_user()
        tokens.add(app.refresh_token)
        print(json.dumps({
            "user": user.username,
            "permissions": sorted(item.name for item in user.role.permissions),
            "renewals": app.transport.sent.count(REFRESH),
        }), flush=True)
    assert not [token for token in tokens if token in app.log]


app = DesktopApp(server_url)
app.run(username, password, use)
assert app.boxes == []
