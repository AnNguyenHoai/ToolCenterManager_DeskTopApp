"""Server-only persistence of the center's settings."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from centermanager.database.base import Base


class CenterSettings(Base):
    """The one row describing the center; absent until it is first saved."""

    __tablename__ = "center_settings"
    __table_args__ = (CheckConstraint("id = 1", name="ck_center_settings_single_row"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    center_name: Mapped[str] = mapped_column(String(200), nullable=False)
    address: Mapped[str] = mapped_column(String(500), nullable=False)
    phone: Mapped[str] = mapped_column(String(50), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    academic_year: Mapped[str] = mapped_column(String(9), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
