"""What a form that was opened just now states for an edit (``based_on``, D-017)."""

from __future__ import annotations

from sqlalchemy import select

from centermanager.database.base import Base
from centermanager_server.rpc.registry import EDITED_TABLES


# Which rows the first argument of an edit names, if it is not the row itself.
_OWNERS = {"attendances": "session_id", "session_notes": "session_id"}


def current_versions(session_factory, name: str, args: tuple = ()) -> dict:
    """The part of the request body, empty for a method that edits no form.

    The rows that the first argument names. Without one, all rows of the table: which
    of them the call edits does not matter, as long as nobody changes one before it.
    """
    if name not in EDITED_TABLES:
        return {}
    table = Base.metadata.tables[EDITED_TABLES[name]]
    query = select(table.c.id, table.c.updated_at)
    if args and isinstance(args[0], int):
        query = query.where(table.c[_OWNERS.get(table.name, "id")] == args[0])
    with session_factory() as db:
        rows = db.execute(query).all()
    return {"based_on": [
        {"type": table.name, "id": row.id, "updated_at": row.updated_at.isoformat()}
        for row in rows
    ]}
