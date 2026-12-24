"""Refuse an edit made on data that somebody has changed since (D-017, AD-08).

The desktop names the rows its form shows and their ``updated_at``. Every session
of the server compares them when it is about to write, in the same transaction and
while holding the rows, so of two edits made on one version only the first is saved.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime

from sqlalchemy import event, func, inspect as sa_inspect, select
from sqlalchemy.orm import Session, SessionTransaction, sessionmaker
from sqlalchemy.orm.attributes import flag_modified

from centermanager.database.base import Base

# Written by signing in. No form edits them, so they do not make a form outdated.
_SIGN_IN_COLUMNS = frozenset({"last_login", "login_attempts", "locked_until", "password_hash"})


class _EditCheck:
    """The versions one RPC call is based on, all of one table."""

    def __init__(self, table: str, versions: Mapping[int, datetime]) -> None:
        self._table = Base.metadata.tables[table]
        self._versions = dict(versions)
        # Rows compared and still locked, or added, by each open transaction.
        self._held: dict[SessionTransaction, set[int]] = {}
        self._editing: set[SessionTransaction] = set()
        self._compared = False
        # The edit is committed. What the call still writes, such as the timeline,
        # must not be refused: the user would read that nothing was saved.
        self._saved = False

    def before_flush(self, session: Session) -> None:
        if self._saved:
            return
        session.connection()  # begins the transaction if nothing has been read yet
        transaction = session.get_transaction()
        touched = {row.id for row in (*session.dirty, *session.deleted) if self._is_edited(row)}
        if touched or any(self._is_edited(row) for row in session.new):
            self._editing.add(transaction)
        held = self._held.setdefault(transaction, set())
        # A touched row the form did not show was added since, so it is refused as well.
        self._compare(session, (self._versions.keys() | touched) - held, lock=True)
        held |= self._versions.keys() | touched

    def after_flush(self, session: Session) -> None:
        held = self._held.setdefault(session.get_transaction(), set())
        held.update(row.id for row in session.new if self._is_edited(row))

    def after_commit(self, session: Session) -> None:
        self._saved = self._saved or session.get_transaction() in self._editing

    def refuse_outdated(self, session_factory: sessionmaker) -> None:
        """Compare for a call that has written nothing."""
        if not self._saved:
            with session_factory() as session:
                self._compare(session, self._versions.keys(), lock=False)

    @property
    def compared(self) -> bool:
        return self._compared

    def _is_edited(self, row: object) -> bool:
        return sa_inspect(row).mapper.local_table is self._table

    def _compare(self, session: Session, ids, *, lock: bool) -> None:
        self._compared = True
        if not ids:
            return
        columns = self._table.c
        # In id order, so two calls on the same rows cannot wait for each other.
        query = select(columns.id, columns.updated_at).where(
            columns.id.in_(sorted(ids))
        ).order_by(columns.id)
        if lock:
            # The lock an UPDATE takes: new rows may still refer to this one.
            query = query.with_for_update(key_share=True)
        stored = {row.id: row.updated_at for row in session.execute(query)}
        if any(id_ not in stored or stored[id_] != self._versions.get(id_) for id_ in ids):
            from centermanager.services.exceptions import ConcurrentModificationError

            raise ConcurrentModificationError()


_check: ContextVar[_EditCheck | None] = ContextVar("centermanager_server_edit_check", default=None)


@contextmanager
def edit_based_on(
    session_factory: sessionmaker,
    table: str | None,
    versions: Mapping[int, datetime] | None,
    *,
    is_rule_error: Callable[[Exception], bool],
) -> Iterator[None]:
    """Check the edit made inside the block; without versions nothing is checked.

    A business rule may refuse an old form because of what somebody else has changed
    (``is_rule_error``). The user is then told of the change, not of the rule.
    """
    if table is None or versions is None:
        yield
        return
    check = _EditCheck(table, versions)
    token = _check.set(check)
    try:
        yield
    except Exception as exc:
        if is_rule_error(exc):
            check.refuse_outdated(session_factory)
        raise
    finally:
        _check.reset(token)
    if not check.compared:
        # The service found nothing to change; the form is outdated all the same.
        check.refuse_outdated(session_factory)


def _set_edit_times(session: Session) -> None:
    """Make ``updated_at`` change exactly when something a form edits has changed."""
    from centermanager.models.role import Role
    from centermanager.models.user import User

    for row in session.dirty:
        if isinstance(row, Role):
            # Permissions are rows of another table, so the role itself is not updated.
            if sa_inspect(row).attrs.permissions.history.has_changes():
                row.updated_at = func.current_timestamp()
        elif isinstance(row, User):
            changed = {
                attribute.key for attribute in sa_inspect(row).attrs
                if attribute.history.has_changes()
            }
            if changed and changed <= _SIGN_IN_COLUMNS:
                # Store the value it has, or the column's onupdate would replace it.
                row.updated_at = row.updated_at
                flag_modified(row, "updated_at")


def _before_flush(session: Session, _flush_context, _instances) -> None:
    _set_edit_times(session)
    if check := _check.get():
        check.before_flush(session)


def _after_flush(session: Session, _flush_context) -> None:
    if check := _check.get():
        check.after_flush(session)


def _after_commit(session: Session) -> None:
    if check := _check.get():
        check.after_commit(session)


def watch_edits(session_factory: sessionmaker) -> None:
    """Check the writes of every session of this factory."""
    event.listen(session_factory, "before_flush", _before_flush)
    event.listen(session_factory, "after_flush", _after_flush)
    event.listen(session_factory, "after_commit", _after_commit)


__all__ = ["edit_based_on", "watch_edits"]
