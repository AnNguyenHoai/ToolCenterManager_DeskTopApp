# -*- coding: utf-8 -*-
"""
SQLAlchemy declarative base for CenterManager.
"""
from sqlalchemy.orm import ColumnProperty, DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all ORM models."""
    pass


# mapped_column(..., info=CREDENTIAL): the column never leaves the process that
# reads the database, because centermanager.wire skips it.
CREDENTIAL = {"credential": True}


def is_credential(prop: ColumnProperty) -> bool:
    """Whether a mapped attribute is stored in a column marked CREDENTIAL."""
    return any(column.info.get("credential", False) for column in prop.columns)
